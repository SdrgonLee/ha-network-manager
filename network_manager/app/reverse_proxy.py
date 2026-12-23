"""Authenticated-session HTTP relay for one registered device."""

import asyncio
import secrets
import time
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from aiohttp import (
    ClientConnectorCertificateError, ClientError, ClientSession, ClientTimeout, CookieJar,
    Fingerprint, ServerFingerprintMismatch, TCPConnector, TraceConfig, WSMsgType, web,
)


MAX_REQUEST_SIZE = 16 * 1024 * 1024
MAX_RESPONSE_SIZE = 16 * 1024 * 1024
MAX_CONCURRENT_REQUESTS = 8
REQUEST_QUEUE_TIMEOUT = 15
METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"}
PASSTHROUGH_HEADERS = {"Accept-Language", "User-Agent"}
DEVICE_METADATA_HEADERS = ("devRev_set", "devType_set")
DEVICE_VALUE_HEADER = "respValuesArr"
MAX_VALUE_HEADER_SIZE = 8190
ASCII_URL_SAFE = "/?:@&=+$,;~-._!()*'"


def _encoded(value):
    return quote(value, safe=ASCII_URL_SAFE)


def _relative_path(value):
    try:
        path = unquote(value, errors="strict")
        parsed = urlsplit(path)
    except (UnicodeError, ValueError):
        raise web.HTTPBadRequest() from None
    if (
        not path.startswith("/")
        or path.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or parsed.fragment
        or "\\" in path
        or any(ord(character) < 32 or ord(character) == 127 for character in path)
    ):
        raise web.HTTPBadRequest()
    return urlunsplit(("", "", parsed.path, parsed.query, ""))


async def _block_redirect(_session, _context, _parameters):
    raise ClientError("Automatic upstream redirects are disabled")


class ProxySession:
    def __init__(self, owner, device, device_id):
        self.owner = owner
        self.device = device
        self.device_id = device_id
        self.mode = "proxy"
        self.pixel_ratio = 1
        self.token = secrets.token_urlsafe(32)
        self.activity = time.monotonic()
        self.expires = self.activity + 1800
        self.origin = urlsplit(device.url)
        self.origin_url = f"{self.origin.scheme}://{self.origin.netloc}"
        self.tls = Fingerprint(device.proxy_cert_sha256) if device.proxy_cert_sha256 else device.verify_ssl
        self.client = None
        self.monitor = None
        self.requests = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        self.sockets = set()
        self.event_streams = set()

    async def start(self):
        if (
            self.origin.scheme not in ("http", "https") or self.origin.hostname != str(self.device.address)
            or (self.origin.port or (443 if self.origin.scheme == "https" else 80)) != self.device.port
            or self.origin.username is not None or self.origin.password is not None
        ):
            raise RuntimeError("Invalid registered proxy origin")
        trace = TraceConfig()
        trace.on_request_redirect.append(_block_redirect)
        self.client = ClientSession(
            cookie_jar=CookieJar(unsafe=True),
            connector=TCPConnector(limit=8, use_dns_cache=False),
            timeout=ClientTimeout(total=40, connect=8, sock_read=30),
            trust_env=False,
            auto_decompress=True,
            trace_configs=[trace],
        )

    async def request(self, request):
        if not self.client or self.client.closed:
            raise web.HTTPGone()
        method = request.headers.get("X-HANM-Method", "GET").upper()
        if method not in METHODS:
            raise web.HTTPBadRequest()
        if len(request.headers.getall("X-HANM-Method", [])) > 1 or len(request.headers.getall("X-HANM-Path", [])) > 1:
            raise web.HTTPBadRequest()
        encoded_path = request.headers.get("X-HANM-Path")
        path = (
            _relative_path(encoded_path)
            if encoded_path is not None
            else urlunsplit(("", "", self.origin.path or "/", self.origin.query, ""))
        )
        if request.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise web.HTTPBadRequest()
        target = self.origin_url + path
        headers = {
            name: request.headers[name]
            for name in PASSTHROUGH_HEADERS
            if name in request.headers and len(request.headers[name]) <= 1024
        }
        for name in ("Accept", "Content-Type"):
            value = request.headers.get(f"X-HANM-{name}")
            if value and len(value) <= 1024:
                headers[name] = value
        headers["Origin"] = self.origin_url
        headers["Referer"] = self.origin_url + "/"

        try:
            async with asyncio.timeout(REQUEST_QUEUE_TIMEOUT):
                await self.requests.acquire()
        except TimeoutError:
            raise web.HTTPTooManyRequests() from None
        try:
            self.activity = time.monotonic()
            try:
                body = bytearray()
                async with asyncio.timeout(20):
                    async for chunk in request.content.iter_chunked(65536):
                        body.extend(chunk)
                        if len(body) > MAX_REQUEST_SIZE:
                            raise web.HTTPRequestEntityTooLarge(max_size=MAX_REQUEST_SIZE, actual_size=len(body))
                async with self.client.request(
                    method,
                    target,
                    data=bytes(body) if body else None,
                    headers=headers,
                    allow_redirects=False,
                    ssl=self.tls,
                    max_line_size=8190,
                    max_field_size=8190,
                ) as upstream:
                    chunks = []
                    size = 0
                    async for chunk in upstream.content.iter_chunked(65536):
                        size += len(chunk)
                        if size > MAX_RESPONSE_SIZE:
                            raise web.HTTPBadGateway()
                        chunks.append(chunk)

                    response_headers = {
                        "X-HANM-Status": str(upstream.status),
                        "X-HANM-Path": _encoded(path),
                    }
                    content_type = upstream.headers.get("Content-Type", "application/octet-stream")
                    if "\r" in content_type or "\n" in content_type:
                        content_type = "application/octet-stream"
                    response_headers["X-HANM-Content-Type"] = content_type
                    for name in DEVICE_METADATA_HEADERS:
                        value = upstream.headers.get(name, "")
                        if len(value) <= 8 and value.isascii() and value.isdecimal():
                            response_headers[f"X-HANM-{name}"] = value
                    value = upstream.headers.get(DEVICE_VALUE_HEADER, "")
                    if (
                        value and len(value) <= MAX_VALUE_HEADER_SIZE
                        and value.isascii() and value.isprintable()
                    ):
                        response_headers[f"X-HANM-{DEVICE_VALUE_HEADER}"] = value
                    location = upstream.headers.get("Location") if upstream.status in (301, 302, 303, 307, 308) else None
                    if location:
                        try:
                            resolved = urlsplit(urljoin(target, location))
                            redirect_port = resolved.port or (443 if resolved.scheme == "https" else 80)
                        except ValueError:
                            raise web.HTTPBadGateway() from None
                        if (
                            resolved.scheme != self.origin.scheme
                            or resolved.hostname != self.origin.hostname
                            or redirect_port != self.device.port
                            or resolved.username is not None
                            or resolved.password is not None
                        ):
                            raise web.HTTPBadGateway()
                        redirect_path = urlunsplit(("", "", resolved.path or "/", resolved.query, ""))
                        response_headers["X-HANM-Location"] = _encoded(redirect_path)
                    return web.Response(
                        body=b"".join(chunks),
                        headers=response_headers,
                        content_type="application/octet-stream",
                    )
            except (ClientConnectorCertificateError, ServerFingerprintMismatch):
                raise web.HTTPBadGateway(headers={"X-HANM-Error": "device-certificate"}) from None
            except (ClientError, asyncio.TimeoutError):
                raise web.HTTPBadGateway() from None
        finally:
            self.requests.release()

    async def websocket(self, ws, path, protocols, lease):
        target = self.origin_url + _relative_path(path)
        if len(self.sockets) >= 4 or not self.client or self.client.closed:
            raise web.HTTPServiceUnavailable()
        self.sockets.add(ws)
        try:
            async with asyncio.timeout(lease):
                async with self.client.ws_connect(
                    target, protocols=protocols, origin=self.origin_url, ssl=self.tls,
                    max_msg_size=1048576, heartbeat=30,
                ) as upstream:
                    await ws.send_json({"protocol": upstream.protocol or ""})

                    async def forward(source, destination):
                        async for packet in source:
                            if packet.type is WSMsgType.TEXT:
                                await destination.send_str(packet.data)
                            elif packet.type is WSMsgType.BINARY:
                                await destination.send_bytes(packet.data)
                            else:
                                break
                            if source is ws:
                                self.activity = time.monotonic()

                    outgoing = asyncio.create_task(forward(upstream, ws))
                    reverse = asyncio.create_task(forward(ws, upstream))
                    try:
                        await asyncio.wait((outgoing, reverse), return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        outgoing.cancel()
                        reverse.cancel()
                        await asyncio.gather(outgoing, reverse, return_exceptions=True)
        finally:
            self.sockets.discard(ws)

    async def event_stream(self, request, path, last_event_id, lease):
        if not self.client or self.client.closed:
            raise web.HTTPGone()
        if len(self.event_streams) >= 2:
            raise web.HTTPServiceUnavailable()
        task = asyncio.current_task()
        self.event_streams.add(task)
        response = None
        watcher = None
        try:
            async def watch_disconnect():
                while True:
                    await asyncio.sleep(0.5)
                    if request.transport is None or request.transport.is_closing():
                        task.cancel()
                        return

            watcher = asyncio.create_task(watch_disconnect())
            target = self.origin_url + path
            headers = {"Accept": "text/event-stream", "Origin": self.origin_url, "Referer": self.origin_url + "/"}
            if last_event_id is not None:
                headers["Last-Event-ID"] = last_event_id
            async with asyncio.timeout(lease):
                async with self.client.get(
                    target, headers=headers, allow_redirects=False, ssl=self.tls,
                    timeout=ClientTimeout(total=None, connect=8, sock_read=None),
                    max_line_size=8190, max_field_size=8190,
                ) as upstream:
                    if upstream.status == 204:
                        return web.Response(status=204)
                    if upstream.status != 200 or upstream.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
                        raise web.HTTPBadGateway()
                    response = web.StreamResponse(status=200, headers={
                        "Content-Type": "text/event-stream; charset=utf-8",
                        "Cache-Control": "no-cache",
                        "X-Accel-Buffering": "no",
                    })
                    await response.prepare(request)
                    async for chunk in upstream.content.iter_chunked(65536):
                        await response.write(chunk)
                    await response.write_eof()
                    return response
        except (ClientConnectorCertificateError, ServerFingerprintMismatch):
            if response and response.prepared:
                return response
            raise web.HTTPBadGateway(headers={"X-HANM-Error": "device-certificate"}) from None
        except (ClientError, asyncio.TimeoutError):
            if response and response.prepared:
                return response
            raise web.HTTPBadGateway() from None
        except (ConnectionError, OSError):
            if response and response.prepared:
                return response
            raise web.HTTPBadGateway() from None
        finally:
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            self.event_streams.discard(task)

    async def stop(self):
        if self.monitor and self.monitor is not asyncio.current_task():
            self.monitor.cancel()
        streams = tuple(task for task in self.event_streams if task is not asyncio.current_task())
        for task in streams:
            task.cancel()
        if self.client and not self.client.closed:
            await self.client.close()
        await asyncio.gather(*streams, return_exceptions=True)
        await asyncio.gather(*(ws.close(code=1001) for ws in tuple(self.sockets)), return_exceptions=True)
