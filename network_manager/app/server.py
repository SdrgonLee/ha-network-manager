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

from aiohttp import WSMsgType, web

from desktop import DISPLAY_NUMBER
from policy import load_devices, supervisor_owner
from proxy import proxy_connection


APP_DIR = Path(__file__).resolve().parent
UI_DIR = APP_DIR / "ui"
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
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'self'; "
        "base-uri 'none'; form-action 'none'"
    ),
}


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


async def security_headers(_request, response):
    response.headers.update(HEADERS)


async def static_ui(request):
    return web.FileResponse(UI_DIR / request.match_info.get("filename", "index.html"))


class Session:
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

    def owned_session(self, request):
        session = self.session
        if not session or session.owner != request[OWNER] or session.token != request.match_info["token"]:
            raise web.HTTPNotFound()
        return session

    async def device_list(self, _request):
        return web.json_response({
            "devices": [
                {"id": index, "name": device.name, "icon": device.icon, "verify_ssl": device.verify_ssl}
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
            session = Session(request[OWNER], self.devices[device_id], device_id, accept_languages, pixel_ratio)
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
        return web.json_response({"token": session.token, "device": device_id, "pixel_ratio": session.pixel_ratio}, status=201)

    async def monitor(self, session):
        while session.process.returncode is None and time.monotonic() - session.activity < IDLE_SECONDS:
            await asyncio.sleep(1)
        async with self.lock:
            if self.session is session:
                await self.stop_session()

    async def stop_session(self):
        session, self.session = self.session, None
        await session.stop()

    async def status(self, request):
        session = self.owned_session(request)
        return web.json_response({"device": session.device_id, "pixel_ratio": session.pixel_ratio})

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
        web.get("/{filename:app[.]js|style[.]css}", static_ui),
        web.get("/api/devices", manager.device_list),
        web.post("/api/session", manager.start),
        web.get("/api/session/{token}", manager.status),
        web.post("/api/session/{token}/activity", manager.activity),
        web.delete("/api/session/{token}", manager.end),
        web.get("/api/session/{token}/screen", manager.screen),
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
