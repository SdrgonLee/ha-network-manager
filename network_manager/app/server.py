"""Supervisor Ingress UI and lifecycle for one isolated remote browser."""

import asyncio
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import tempfile
import time
from urllib.parse import unquote

from aiohttp import ClientError, WSMsgType, web

from desktop import DISPLAY_NUMBER
from policy import load_devices, supervisor_owner
from proxy import proxy_connection
from reverse_proxy import ProxySession, _relative_path


APP_DIR = Path(__file__).resolve().parent
UI_DIR = APP_DIR / "ui"
FALLBACK_FONT = APP_DIR / "assets" / "noto-sans-kr.ttf"
MODULE_LEXER = (APP_DIR / "assets" / "es-module-lexer.cjs").read_text(encoding="utf-8")
NOVNC_DIR = Path("/usr/share/novnc")
MDI_DIR = Path("/opt/mdi")
X11_SOCKET_DIR = Path("/tmp/.X11-unix")
BROWSER_UID = 12000
IDLE_SECONDS = 600
SCREEN_LEASE = 120
LOGGER = logging.getLogger("network_manager")
OWNER = "network_manager.owner"
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; "
        "base-uri 'none'; form-action 'none'"
    ),
}
FRAME_POLICY = (
    "sandbox allow-scripts allow-forms; default-src 'none'; "
    "script-src 'unsafe-inline' 'unsafe-eval' blob:; style-src 'unsafe-inline' blob:; "
    "img-src data: blob:; font-src data: blob:; media-src data: blob:; "
    "connect-src 'none'; frame-src 'none'; frame-ancestors 'self'; "
    "base-uri 'none'; form-action 'none'; webrtc 'block'"
)


@web.middleware
async def ingress_only(request, handler):
    peer = request.transport.get_extra_info("peername") if request.transport else None
    owner = supervisor_owner(peer, request.headers)
    if not owner:
        raise web.HTTPForbidden()
    if request.method in {"POST", "DELETE"} and request.headers.get("X-Network-Manager") != "1":
        raise web.HTTPForbidden()
    request[OWNER] = owner
    return await handler(request)


async def security_headers(request, response):
    response.headers.update(HEADERS)
    if request.match_info.handler is proxy_frame and response.status == 200:
        response.headers["Content-Security-Policy"] = FRAME_POLICY
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), display-capture=()"


async def static_ui(request):
    return web.FileResponse(UI_DIR / request.match_info.get("filename", "index.html"))


async def proxy_frame(_request):
    script = (UI_DIR / "proxy-frame.js").read_text(encoding="utf-8")
    return web.Response(
        text='<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<script>function createModuleLexer() {{ const exports = {{}};\n{MODULE_LEXER}\nreturn exports; }}\n"
        f"{script}</script></head><body></body></html>",
        content_type="text/html",
    )


class Session:
    mode = "browser"

    def __init__(self, owner, device, device_id, languages="", pixel_ratio=1):
        self.owner = owner
        self.device = device
        self.device_id = device_id
        self.languages = languages
        self.pixel_ratio = pixel_ratio
        self.token = secrets.token_urlsafe(32)
        self.activity = time.monotonic()
        self.directory = Path(tempfile.mkdtemp(prefix="hanm-", dir="/tmp"))
        self.process = None
        self.proxy = None
        self.tunnels = set()
        self.screen = None
        self.monitor = None

    def accept_proxy(self, reader, writer):
        if not self.proxy or not self.proxy.is_serving() or len(self.tunnels) >= 64:
            writer.close()
            return
        task = asyncio.create_task(proxy_connection(reader, writer, self.device))
        self.tunnels.add(task)
        task.add_done_callback(self.tunnels.discard)

    async def start(self):
        X11_SOCKET_DIR.mkdir(exist_ok=True)
        X11_SOCKET_DIR.chmod(0o1777)
        os.chown(self.directory, BROWSER_UID, BROWSER_UID)
        proxy_path = self.directory / "proxy.sock"
        self.proxy = await asyncio.start_unix_server(self.accept_proxy, path=proxy_path)
        # The app lacks CAP_FOWNER, so set the mode while it still owns the socket.
        proxy_path.chmod(0o600)
        os.chown(proxy_path, BROWSER_UID, BROWSER_UID)
        self.process = await asyncio.create_subprocess_exec(
            "/usr/local/bin/browser-netns", "/usr/bin/tini", "--",
            "/usr/bin/python3", str(APP_DIR / "desktop.py"), str(self.directory),
            self.device.url, str(self.device.verify_ssl).lower(), self.languages, str(self.pixel_ratio),
            user=BROWSER_UID, group=BROWSER_UID, extra_groups=(),
            start_new_session=True, cwd=self.directory,
            env={
                "HOME": str(self.directory), "TMPDIR": str(self.directory),
                "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
            },
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
        )
        for _ in range(100):
            if self.process.returncode is not None:
                raise RuntimeError(f"launcher exited with status {self.process.returncode}")
            if (self.directory / "screen.sock").is_socket():
                self.activity = time.monotonic()
                return
            await asyncio.sleep(0.08)
        raise RuntimeError("screen socket was not ready after 8 seconds")

    async def stop(self):
        if self.monitor and self.monitor is not asyncio.current_task():
            self.monitor.cancel()
        if self.proxy:
            self.proxy.close()
        tunnels = list(self.tunnels)
        for task in tunnels:
            task.cancel()
        if self.process:
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    os.killpg(self.process.pid, signal.SIGKILL)
            await self.process.wait()
            # SIGKILL prevents Xvnc from removing its display lock and socket.
            (X11_SOCKET_DIR.parent / f".X{DISPLAY_NUMBER}-lock").unlink(missing_ok=True)
            (X11_SOCKET_DIR / f"X{DISPLAY_NUMBER}").unlink(missing_ok=True)
        await asyncio.gather(*tunnels, return_exceptions=True)
        if self.proxy:
            await self.proxy.wait_closed()
        if self.screen:
            with suppress(OSError, TimeoutError):
                await asyncio.wait_for(self.screen.close(code=1001), 1)
        shutil.rmtree(self.directory)


class NetworkManager:
    def __init__(self, devices, config_error):
        self.devices = devices
        self.config_error = config_error
        self.session = None
        self.lock = asyncio.Lock()

    def owned_session(self, request, token=None):
        session = self.session
        if token is None:
            token = request.match_info.get("token")
        if not session or session.owner != request[OWNER] or session.token != token:
            raise web.HTTPNotFound()
        if session.mode == "proxy" and time.monotonic() >= session.expires:
            raise web.HTTPNotFound()
        return session

    async def device_list(self, _request):
        return web.json_response({
            "devices": [
                {"id": index, "name": device.name, "icon": device.icon,
                 "verify_ssl": device.verify_ssl, "mode": device.mode}
                for index, device in enumerate(self.devices)
            ],
            "config_error": bool(self.config_error),
        })

    async def start(self, request):
        try:
            body = await request.json()
            device_id = body["device"]
            if type(device_id) is not int or not 0 <= device_id < len(self.devices):
                raise ValueError
            device = self.devices[device_id]
            mode = body.get("mode", device.mode)
            if mode not in ("browser", device.mode):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise web.HTTPBadRequest() from None

        languages = body.get("languages")
        accept_languages = ",".join(
            tag for tag in languages[:8]
            if isinstance(tag, str) and len(tag) <= 64
            and re.fullmatch(r"[a-zA-Z]{2,8}(?:-[a-zA-Z0-9]{1,8})*", tag)
        ) if isinstance(languages, list) else ""
        pixel_ratio = 2 if body.get("pixel_ratio") == 2 else 1

        async with self.lock:
            if self.session:
                raise web.HTTPConflict()
            session = (
                ProxySession(request[OWNER], device, device_id) if mode == "proxy"
                else Session(request[OWNER], device, device_id, accept_languages, pixel_ratio)
            )
            try:
                await session.start()
            except (OSError, RuntimeError) as error:
                detail = f"{error.strerror} (errno {error.errno})" if isinstance(error, OSError) else str(error)
                LOGGER.error("Unable to start isolated desktop: %s.", detail)
                await session.stop()
                raise web.HTTPServiceUnavailable() from None
            except asyncio.CancelledError:
                await session.stop()
                raise
            self.session = session
            session.monitor = asyncio.create_task(self.monitor(session))
        return web.json_response(self.session_info(session) | {"token": session.token}, status=201)

    async def monitor(self, session):
        while time.monotonic() - session.activity < IDLE_SECONDS:
            if session.mode == "browser" and session.process.returncode is not None:
                break
            if session.mode == "proxy" and time.monotonic() >= session.expires:
                break
            await asyncio.sleep(1)
        async with self.lock:
            if self.session is session:
                await self.stop_session()

    async def stop_session(self):
        session, self.session = self.session, None
        await session.stop()

    async def status(self, request):
        return web.json_response(self.session_info(self.owned_session(request)))

    def session_info(self, session):
        info = {"device": session.device_id, "mode": session.mode, "pixel_ratio": session.pixel_ratio}
        if session.mode == "proxy":
            info["origin"] = session.origin_url
        return info

    async def relay(self, request):
        session = self.owned_session(request, request.headers.get("X-HANM-Session"))
        if session.mode != "proxy":
            raise web.HTTPNotFound()
        if request.headers.get("X-HANM-Resource") == "local-font":
            return web.FileResponse(FALLBACK_FONT, headers={"X-HANM-Status": "200", "X-HANM-Content-Type": "font/ttf"})
        if request.headers.get("X-HANM-Resource") == "event-stream":
            if any(len(request.headers.getall(name, [])) > 1 for name in (
                "X-HANM-Resource", "X-HANM-Path", "X-HANM-Last-Event-Id",
            )):
                raise web.HTTPBadRequest()
            encoded_path = request.headers.get("X-HANM-Path", "")
            if len(encoded_path) > 4096:
                raise web.HTTPBadRequest()
            path = _relative_path(encoded_path)
            if path != "/events":
                raise web.HTTPBadRequest()
            encoded_last_event_id = request.headers.get("X-HANM-Last-Event-Id")
            last_event_id = None
            if encoded_last_event_id is not None:
                try:
                    last_event_id = unquote(encoded_last_event_id, errors="strict")
                    last_event_id.encode("latin-1")
                except (UnicodeError, ValueError):
                    raise web.HTTPBadRequest() from None
                if len(last_event_id) > 1024 or any(ord(character) < 32 or ord(character) == 127 for character in last_event_id):
                    raise web.HTTPBadRequest()
            return await session.event_stream(request, path, last_event_id, SCREEN_LEASE)
        return await session.request(request)

    async def relay_socket(self, request):
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=1048576, compress=False)
        await ws.prepare(request)
        try:
            async with asyncio.timeout(5):
                message = await ws.receive()
            if message.type is not WSMsgType.TEXT:
                raise ValueError
            data = json.loads(message.data)
            token, path, protocols = data["token"], data["path"], data["protocols"]
            if (
                not isinstance(token, str) or not isinstance(path, str) or len(path) > 4096
                or not isinstance(protocols, list) or len(protocols) > 8
                or not all(isinstance(value, str) and re.fullmatch(r"[!#$%&'*+.^_`|~0-9a-zA-Z-]{1,64}", value) for value in protocols)
            ):
                raise ValueError
            session = self.owned_session(request, token)
            if session.mode != "proxy":
                raise web.HTTPNotFound()
            await session.websocket(ws, path, protocols, SCREEN_LEASE)
        except (ClientError, OSError, ValueError, TypeError, KeyError, TimeoutError, web.HTTPException):
            await ws.close(code=1008)
        finally:
            if not ws.closed:
                await ws.close(code=1000)
        return ws

    async def activity(self, request):
        self.owned_session(request).activity = time.monotonic()
        return web.Response(status=204)

    async def end(self, request):
        async with self.lock:
            self.owned_session(request)
            await self.stop_session()
        return web.Response(status=204)

    async def screen(self, request):
        session = self.owned_session(request)
        if session.mode != "browser":
            raise web.HTTPNotFound()
        ws = web.WebSocketResponse(heartbeat=25, max_msg_size=65536, compress=False)
        if not ws.can_prepare(request).ok:
            raise web.HTTPBadRequest()
        if session.screen is not None:
            raise web.HTTPConflict()
        session.screen = ws
        writer = None
        outgoing = None
        try:
            reader, writer = await asyncio.open_unix_connection(session.directory / "screen.sock")
            if self.session is not session:
                raise web.HTTPNotFound()
            await ws.prepare(request)

            async def send_frames():
                try:
                    while frame := await reader.read(65536):
                        await ws.send_bytes(frame)
                finally:
                    if not ws.closed:
                        await ws.close()

            outgoing = asyncio.create_task(send_frames())
            async with asyncio.timeout(SCREEN_LEASE):
                async for message in ws:
                    if message.type is not WSMsgType.BINARY:
                        break
                    writer.write(message.data)
                    await writer.drain()
        except (OSError, TimeoutError):
            if not ws.prepared:
                raise web.HTTPServiceUnavailable() from None
        finally:
            if outgoing:
                outgoing.cancel()
                await asyncio.gather(outgoing, return_exceptions=True)
            if writer:
                writer.close()
                with suppress(OSError):
                    await writer.wait_closed()
            if ws.prepared:
                await ws.close()
            session.screen = None
        return ws

    async def shutdown(self, _app):
        async with self.lock:
            if self.session:
                await self.stop_session()


def build_app(devices, config_error=False, *, novnc_dir=NOVNC_DIR, mdi_dir=MDI_DIR):
    manager = NetworkManager(devices, config_error)
    app = web.Application(middlewares=[ingress_only], client_max_size=4096)
    app.on_response_prepare.append(security_headers)
    app.on_shutdown.append(manager.shutdown)
    app.add_routes([
        web.get("/", static_ui),
        web.get("/{filename:app[.]js|style[.]css|proxy-viewer[.]js}", static_ui),
        web.get("/proxy-frame/", proxy_frame),
        web.get("/api/devices", manager.device_list),
        web.post("/api/session", manager.start),
        web.get("/api/session/{token}", manager.status),
        web.post("/api/session/{token}/activity", manager.activity),
        web.delete("/api/session/{token}", manager.end),
        web.get("/api/session/{token}/screen", manager.screen),
        web.post("/api/relay", manager.relay),
        web.get("/api/relay/socket", manager.relay_socket),
        web.static("/novnc/core", novnc_dir / "core"),
        web.static("/novnc/vendor", novnc_dir / "vendor"),
        web.static("/mdi", mdi_dir),
    ])
    return app


if __name__ == "__main__":
    label = Path("/proc/self/attr/current").read_text().split("\x00", 1)[0].strip()
    profile, _, mode = label.partition(" ")
    if not profile.endswith("_network_manager") or mode != "(enforce)":
        raise SystemExit("The enforced HA Network Manager AppArmor profile is required.")
    try:
        devices = load_devices(json.loads(Path("/data/options.json").read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        LOGGER.error("Device configuration rejected (%s).", str(error) if str(error).startswith(
            ("invalid device configuration at row ", "ha_host_ips is required")
        ) else "check App options")
        app = build_app((), config_error=True)
    else:
        app = build_app(devices)
    web.run_app(app, host="0.0.0.0", port=8099, access_log=None, shutdown_timeout=3)
