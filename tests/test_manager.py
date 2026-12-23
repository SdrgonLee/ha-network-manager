import asyncio
import gzip
import hashlib
from ipaddress import ip_address
import json
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch
from urllib.parse import quote

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request
from multidict import CIMultiDict
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "network_manager" / "app"))

from policy import Device, load_devices, supervisor_owner
from proxy import proxy_connection
from reverse_proxy import ProxySession
from server import BROWSER_UID, OWNER, NetworkManager, Session, build_app, ingress_only


OWNER_ID = "a" * 32
ADMIN_HEADERS = CIMultiDict({
    "X-Remote-User-Id": OWNER_ID,
    "X-Remote-User-Groups": "system-admin",
})


class ConfigTests(unittest.TestCase):
    def test_manifest_and_empty_defaults(self):
        config = yaml.safe_load((ROOT / "network_manager" / "config.yaml").read_text(encoding="utf-8"))
        dockerfile = (ROOT / "network_manager" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn(f'io.hass.version="{config["version"]}"', dockerfile)
        self.assertEqual(config["image"], "ghcr.io/sdrgonlee/ha-network-manager")
        self.assertEqual(config["arch"], ["amd64"])
        self.assertTrue(config["ingress"] and config["panel_admin"] and config["apparmor"])
        self.assertEqual(config["ports"], {})
        for key in ("host_network", "full_access", "docker_api", "hassio_api", "auth_api", "homeassistant_api"):
            self.assertFalse(config[key], key)
        self.assertFalse(config.get("privileged"))
        self.assertEqual(load_devices(config["options"]), ())

    def test_device_defaults_and_custom_https_path(self):
        first, second = load_devices({"ha_host_ips": ["192.168.90.10"], "devices": [
            {"name": "HTTP", "url": "http://192.168.90.20"},
            {"name": "HTTPS", "url": "https://[fd12::20]:8443/admin/?lang=ko", "verify_ssl": False},
        ]})
        self.assertEqual((first.port, first.icon, first.verify_ssl), (80, "mdi:lan", True))
        self.assertEqual((second.url, second.port, second.verify_ssl),
                         ("https://[fd12::20]:8443/admin/?lang=ko", 8443, False))

    def test_unsafe_destinations_and_missing_host_exclusions(self):
        for url in (
            "http://127.0.0.1", "http://169.254.169.254", "https://example.com",
            "http://192.168.90.10:1234", "http://172.30.32.2", "http://[fd0c:ac1e:2100::2]",
            "http://8.8.8.8", "http://[::ffff:192.168.90.20]",
            "http://user:pass@192.168.90.20", "http://192.168.90.20:0",
            "ftp://192.168.90.20", "http://0300.0250.0132.0024",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                load_devices({"ha_host_ips": ["192.168.90.10"], "devices": [{"name": "Device", "url": url}]})
        with self.assertRaises(ValueError):
            load_devices({"devices": [{"name": "Device", "url": "http://192.168.90.20"}]})

    def test_browser_mode_allows_device_popups(self):
        policy = json.loads((ROOT / "network_manager" / "app" / "chromium-policy.json").read_text(encoding="utf-8"))
        self.assertEqual(policy["DefaultPopupsSetting"], 1)
        self.assertEqual(policy["DefaultNotificationsSetting"], 2)

    def test_proxy_certificate_fingerprint_config(self):
        options = {"ha_host_ips": ["192.168.90.10"], "devices": [{
            "name": "Device", "url": "https://192.168.90.20", "mode": "proxy", "proxy_cert_sha256": "aB" * 32,
        }]}
        device, = load_devices(options)
        self.assertEqual(device.proxy_cert_sha256, b"\xab" * 32)
        options["devices"][0]["verify_ssl"] = False
        with self.assertRaises(ValueError):
            load_devices(options)


class IngressTests(unittest.IsolatedAsyncioTestCase):
    async def test_peer_identity_cannot_be_forged(self):
        self.assertIsNone(supervisor_owner(("127.0.0.1", 1234), ADMIN_HEADERS))
        self.assertIsNone(supervisor_owner(("172.30.32.2", 1234), CIMultiDict()))
        headers = ADMIN_HEADERS.copy()
        headers["X-Remote-User-Groups"] = "system-users"
        self.assertIsNone(supervisor_owner(("172.30.32.2", 1234), headers))
        headers.add("X-Remote-User-Groups", "system-admin")
        self.assertIsNone(supervisor_owner(("172.30.32.2", 1234), headers))
        self.assertEqual(supervisor_owner(("172.30.32.2", 1234), ADMIN_HEADERS), OWNER_ID)

    async def test_mutations_require_same_origin_request_header(self):
        transport = Mock()
        transport.get_extra_info.return_value = ("172.30.32.2", 1234)
        request = make_mocked_request("POST", "/api/session", transport=transport, headers=ADMIN_HEADERS)
        with self.assertRaises(web.HTTPForbidden):
            await ingress_only(request, None)

    async def test_real_direct_http_and_websocket_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            assets = Path(directory)
            for name in ("vendor", "core"):
                (assets / name).mkdir()
            app = build_app((), novnc_dir=assets, mdi_dir=assets)
            async with TestClient(TestServer(app)) as client:
                response = await client.get("/api/devices", headers=ADMIN_HEADERS)
                self.assertEqual(response.status, 403)
                with self.assertRaisesRegex(Exception, "403"):
                    await client.ws_connect("/api/session/any/screen", headers=ADMIN_HEADERS)

    async def test_different_admin_cannot_access_session(self):
        manager = NetworkManager((), False)
        manager.session = Mock(owner=OWNER_ID, token="secret-token")
        for path in ("", "/screen", "/activity"):
            request = make_mocked_request("GET", "/api/session/secret-token" + path)
            request.match_info["token"] = "secret-token"
            request[OWNER] = "b" * 32
            with self.assertRaises(web.HTTPNotFound):
                manager.owned_session(request)
            request[OWNER] = OWNER_ID
            self.assertIs(manager.owned_session(request), manager.session)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_start_accepts_optional_browser_languages(self):
        device = Mock(mode="browser")
        for body, languages, pixel_ratio in (
            ({"device": 0}, "", 1),
            ({"device": 0, "languages": "ko-KR", "pixel_ratio": 3}, "", 1),
            ({"device": 0, "languages": ["ko-KR", None, "en,ko", "en-US\n", "fr-CA"], "pixel_ratio": 2}, "ko-KR,fr-CA", 2),
        ):
            with self.subTest(body=body):
                manager = NetworkManager((device,), False)
                manager.monitor = AsyncMock()
                request = MagicMock(json=AsyncMock(return_value=body))
                request.__getitem__.return_value = OWNER_ID
                with patch("server.Session") as create_session:
                    session = create_session.return_value
                    session.start = AsyncMock()
                    session.token = "local-test-token"
                    session.device_id = 0
                    session.mode = "browser"
                    session.pixel_ratio = pixel_ratio
                    response = await manager.start(request)
                    self.assertEqual(response.status, 201)
                    create_session.assert_called_once_with(OWNER_ID, device, 0, languages, pixel_ratio)
                    await session.monitor

    async def test_proxy_socket_mode_is_set_before_ownership_transfer(self):
        device = Mock(url="http://192.168.90.20", verify_ssl=True)
        operations = Mock()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            x11_dir = root / "x11"
            with (
                patch("server.X11_SOCKET_DIR", x11_dir),
                patch("server.tempfile.mkdtemp", return_value=directory),
                patch("server.os.chown", operations.chown, create=True),
                patch.object(Path, "chmod", autospec=True, side_effect=operations.chmod),
                patch.object(Path, "is_socket", return_value=True),
                patch.object(asyncio, "start_unix_server", new_callable=AsyncMock, create=True),
                patch.object(asyncio, "create_subprocess_exec", return_value=Mock(returncode=None)) as launch,
            ):
                await Session(OWNER_ID, device, 0, "ko-KR,fr-CA", 2).start()
            self.assertEqual(launch.call_args.args[-4:], (device.url, "true", "ko-KR,fr-CA", "2"))
            proxy_socket = root / "proxy.sock"
            self.assertEqual(operations.mock_calls, [
                call.chmod(x11_dir, 0o1777),
                call.chown(root, BROWSER_UID, BROWSER_UID),
                call.chmod(proxy_socket, 0o600),
                call.chown(proxy_socket, BROWSER_UID, BROWSER_UID),
            ])


class ReverseProxyTests(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(shutil.which("openssl"), "openssl is required for the disposable TLS certificate")
    async def test_proxy_tls_verification_and_response_decompression(self):
        server = web.Application()
        async def compressed(_request):
            return web.Response(body=gzip.compress(b"fixture"), headers={"Content-Encoding": "gzip"})
        server.router.add_get("/", compressed)
        with tempfile.TemporaryDirectory() as directory:
            cert, key = (str(Path(directory) / name) for name in ("cert.pem", "key.pem"))
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=fixture", "-out", cert, "-keyout", key,
            ], check=True, capture_output=True)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(Path(cert).read_text(encoding="ascii"))).digest()
            target = TestServer(server, scheme="https")
            await target.start_server(ssl=context)
            try:
                for verify_ssl, pin, accepted in (
                    (True, None, False), (True, fingerprint, True), (True, b"\0" * 32, False), (False, None, True),
                ):
                    with self.subTest(verify_ssl=verify_ssl, pinned=bool(pin), accepted=accepted):
                        device = Device("Mock TLS", str(target.make_url("/")), ip_address("127.0.0.1"), target.port,
                                        "mdi:lan", verify_ssl, "proxy", pin)
                        session = ProxySession(OWNER_ID, device, 0)
                        await session.start()
                        request = Mock(headers=CIMultiDict())
                        stream = MagicMock()
                        stream.__aiter__.return_value = []
                        request.content.iter_chunked.return_value = stream
                        try:
                            if not accepted:
                                with self.assertRaises(web.HTTPBadGateway) as failure:
                                    await session.request(request)
                                self.assertEqual(failure.exception.headers["X-HANM-Error"], "device-certificate")
                            else:
                                self.assertEqual((await session.request(request)).body, b"fixture")
                        finally:
                            await session.stop()
            finally:
                await target.close()

    async def test_relay_scopes_identity_cookies_and_redirects(self):
        requests = []
        finish_stream = asyncio.Event()
        redirect_stream = False

        async def fixture(request):
            requests.append((request.path, dict(request.headers)))
            if request.path == "/login":
                self.assertEqual(dict(await request.post()), {"username": "fixture"})
                response = web.HTTPSeeOther("/inside")
                response.set_cookie("device", "fixture", httponly=True)
                return response
            if request.path == "/outside":
                return web.HTTPFound("http://127.0.0.2/blocked")
            if request.path == "/socket-redirect":
                return web.HTTPFound("/socket")
            if request.path == "/socket":
                ws = web.WebSocketResponse()
                await ws.prepare(request)
                await ws.send_str((await ws.receive_str()) + ":" + request.cookies.get("device", ""))
                return ws
            if request.path == "/events":
                if redirect_stream:
                    return web.HTTPFound("http://127.0.0.2/blocked")
                stream = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
                await stream.prepare(request)
                await stream.write(b"event: status\ndata: ready\n\n")
                await asyncio.wait_for(finish_stream.wait(), timeout=3)
                await stream.write(b"data: finished\n\n")
                return stream
            if request.path == "/status-values":
                return web.Response(
                    text="status", headers={"respValuesArr": '{"zbStatus":"ok","uptime":"1m"}'},
                )
            if request.path == "/slow":
                await asyncio.sleep(0.2)
                return web.Response(text="slow")
            return web.Response(text=request.cookies.get("device", "entry"), content_type="text/html")

        target = web.Application()
        target.router.add_route("*", "/{page}", fixture)
        async with TestServer(target) as upstream:
            origin = str(upstream.make_url("/")).rstrip("/")
            address = ip_address("127.0.0.1")
            device = Device("Mock", origin + "/start", address, upstream.port, "mdi:lan", True, "proxy")
            legacy = Device("Legacy", origin + "/start", address, upstream.port, "mdi:lan", True)
            with tempfile.TemporaryDirectory() as directory:
                assets = Path(directory)
                for name in ("vendor", "core"):
                    (assets / name).mkdir()
                app = build_app((device, legacy), novnc_dir=assets, mdi_dir=assets)
                def trusted_fixture(_peer, headers):
                    peer = ("172.30.32.2", 1) if headers.get("X-Test-Ingress") == "1" else ("127.0.0.1", 1)
                    return supervisor_owner(peer, headers)
                async with TestClient(TestServer(app)) as client:
                    with patch("server.supervisor_owner", side_effect=trusted_fixture):
                        headers = dict(ADMIN_HEADERS) | {"X-Network-Manager": "1", "X-Test-Ingress": "1"}
                        user = headers | {"X-Remote-User-Groups": "system-users"}
                        self.assertEqual((await client.post("/api/session", json={"device": 0}, headers=user)).status, 403)
                        self.assertEqual((await client.post("/api/session", json={"device": 1, "mode": "proxy"}, headers=headers)).status, 400)
                        started = await client.post("/api/session", json={"device": 0}, headers=headers)
                        self.assertEqual(started.status, 201)
                        session = await started.json()
                        self.assertEqual((session["mode"], session["origin"]), ("proxy", origin))
                        token = session["token"]
                        relay = headers | {"X-HANM-Session": token}
                        other = relay | {"X-Remote-User-Id": "b" * 32}
                        self.assertEqual((await client.post("/api/relay", headers=other)).status, 404)
                        self.assertEqual((await client.post("/api/relay", headers={"X-HANM-Session": token})).status, 403)
                        font = assets / "fixture.ttf"
                        font.write_bytes(b"local-font")
                        with patch("server.FALLBACK_FONT", font):
                            response = await client.post("/api/relay", headers=relay | {"X-HANM-Resource": "local-font"})
                            self.assertEqual((response.status, await response.read()), (200, b"local-font"))
                            self.assertEqual(requests, [])
                        direct = await client.get("/proxy-frame/", headers=user)
                        self.assertEqual(direct.status, 403)
                        frame = await client.get("/proxy-frame/", headers=headers)
                        self.assertIn("sandbox allow-scripts allow-forms", frame.headers["Content-Security-Policy"])
                        self.assertNotIn("allow-same-origin", frame.headers["Content-Security-Policy"])
                        self.assertEqual((await client.get("/proxy-frame/api/relay", headers=headers)).status, 404)

                        entry = await client.post("/api/relay", headers=relay)
                        self.assertEqual((entry.content_type, await entry.text()), ("application/octet-stream", "entry"))
                        login = await client.post("/api/relay", data=b"username=fixture", headers=relay | {
                            "X-HANM-Path": "%2Flogin", "X-HANM-Method": "POST",
                            "X-HANM-Content-Type": "application/x-www-form-urlencoded", "Cookie": "ha=fixture",
                            "Authorization": "Bearer fixture",
                        })
                        self.assertEqual((login.headers["X-HANM-Status"], login.headers["X-HANM-Location"]), ("303", "/inside"))
                        self.assertNotIn("Set-Cookie", login.headers)
                        self.assertNotIn("Cookie", requests[-1][1])
                        self.assertNotIn("Authorization", requests[-1][1])
                        inside = await client.post("/api/relay", headers=relay | {"X-HANM-Path": "%2Finside"})
                        self.assertEqual(await inside.text(), "fixture")
                        burst = await asyncio.gather(*[
                            client.post("/api/relay", headers=relay | {"X-HANM-Path": "%2Fslow"})
                            for _ in range(12)
                        ])
                        self.assertEqual([response.status for response in burst], [200] * 12)
                        self.assertEqual([await response.text() for response in burst], ["slow"] * 12)
                        status_values = await client.post(
                            "/api/relay", headers=relay | {"X-HANM-Path": "%2Fstatus-values"},
                        )
                        self.assertEqual(
                            status_values.headers["X-HANM-respValuesArr"],
                            '{"zbStatus":"ok","uptime":"1m"}',
                        )
                        self.assertEqual(await status_values.text(), "status")
                        events = {"X-HANM-Resource": "event-stream", "X-HANM-Path": "%2Fevents"}
                        self.assertEqual((await client.post("/api/relay", headers=other | events)).status, 404)
                        self.assertEqual((await client.post("/api/relay", headers=user | events)).status, 403)
                        self.assertEqual((await client.post("/api/relay", headers=relay | events | {
                            "X-HANM-Path": "%2F%2F127.0.0.2%2Fevents",
                        })).status, 400)
                        async with client.post("/api/relay", headers=relay | events | {
                            "Cookie": "ha=fixture", "Authorization": "Bearer fixture", "X-HANM-Last-Event-Id": "a%20b",
                        }) as stream:
                            self.assertEqual((stream.status, stream.content_type), (200, "text/event-stream"))
                            chunk = b"event: status\ndata: ready\n\n"
                            self.assertEqual(await asyncio.wait_for(stream.content.readexactly(len(chunk)), 2), chunk)
                            self.assertEqual(requests[-1][0], "/events")
                            self.assertEqual(requests[-1][1].get("Cookie"), "device=fixture")
                            self.assertEqual(requests[-1][1].get("Last-Event-ID"), "a b")
                            self.assertNotIn("Authorization", requests[-1][1])
                            finish_stream.set()
                            self.assertEqual(await stream.read(), b"data: finished\n\n")
                        redirect_stream = True
                        self.assertEqual((await client.post("/api/relay", headers=relay | events)).status, 502)
                        self.assertEqual((await client.post("/api/relay", headers=relay | {"X-HANM-Path": "%2Foutside"})).status, 502)
                        for destination in ("//127.0.0.1/inside", "http://127.0.0.2/inside", "/\\127.0.0.2/inside"):
                            invalid = await client.post("/api/relay", headers=relay | {"X-HANM-Path": quote(destination, safe="")})
                            self.assertEqual(invalid.status, 400)
                        with self.assertRaisesRegex(Exception, "403"):
                            await client.ws_connect("/api/relay/socket", headers=user)
                        for path in ("%2Fsocket-redirect", "%2Fsocket"):
                            async with client.ws_connect("/api/relay/socket", headers=headers) as ws:
                                await ws.send_json({"token": token, "path": path, "protocols": []})
                                if path.endswith("redirect"):
                                    self.assertEqual((await ws.receive()).data, 1008)
                                    self.assertEqual(requests[-1][0], "/socket-redirect")
                                else:
                                    self.assertEqual(await ws.receive_json(), {"protocol": ""})
                                    await ws.send_str("echo")
                                    self.assertEqual(await ws.receive_str(), "echo:fixture")
                        self.assertEqual((await client.delete(f"/api/session/{token}", headers=headers)).status, 204)
                        new = await (await client.post("/api/session", json={"device": 0}, headers=headers)).json()
                        self.assertNotEqual(new["token"], token)
                        fresh = await client.post("/api/relay", headers=relay | {"X-HANM-Session": new["token"]})
                        self.assertEqual(await fresh.text(), "entry")


class SocksTests(unittest.IsolatedAsyncioTestCase):
    async def connect_through_proxy(self, proxy_port, host, target_port):
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write(b"\x05\x01\x00")
        await writer.drain()
        self.assertEqual(await reader.readexactly(2), b"\x05\x00")
        writer.write(b"\x05\x01\x00\x03" + bytes([len(host)]) + host + target_port.to_bytes(2, "big"))
        await writer.drain()
        return reader, writer, (await reader.readexactly(10))[1]

    async def test_only_the_exact_device_can_receive_streams(self):
        headers_received = []

        async def mock_http(reader, writer):
            headers_received.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 2\r\n\r\nOK")
            await writer.drain()
            writer.close()

        async with await asyncio.start_server(mock_http, "127.0.0.1", 0) as target:
            port = target.sockets[0].getsockname()[1]
            device = Device("Mock", "http://127.0.0.1", ip_address("127.0.0.1"), port, "mdi:lan", True)

            async def broker(reader, writer):
                await proxy_connection(reader, writer, device)

            async with await asyncio.start_server(broker, "127.0.0.1", 0) as proxy:
                proxy_port = proxy.sockets[0].getsockname()[1]
                for host, proxy_target, expected in (
                    (b"localhost", port, 2),
                    (b"127.0.0.2", port, 2),
                    (b"127.0.0.1", port ^ 1, 2),
                    (b"127.0.0.1", port, 0),
                ):
                    reader, writer, code = await self.connect_through_proxy(proxy_port, host, proxy_target)
                    self.assertEqual(code, expected)
                    if expected == 0:
                        writer.write(b"GET /fixture HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
                        await writer.drain()
                        self.assertTrue((await reader.read()).endswith(b"OK"))
                    writer.close()
                    await writer.wait_closed()
                self.assertEqual(headers_received, [b"GET /fixture HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"])

    @unittest.skipUnless(shutil.which("openssl"), "openssl is required for the disposable TLS certificate")
    async def test_socks_leaves_tls_verification_to_the_client(self):
        async def mock_https(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
            await writer.drain()
            writer.close()

        with tempfile.TemporaryDirectory() as directory:
            cert, key = (str(Path(directory) / name) for name in ("cert.pem", "key.pem"))
            subprocess.run([
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
                "-out", cert, "-keyout", key,
            ], check=True, capture_output=True)
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(cert, key)
            async with await asyncio.start_server(mock_https, "127.0.0.1", 0, ssl=server_context) as target:
                port = target.sockets[0].getsockname()[1]
                device = Device("Mock TLS", "https://127.0.0.1", ip_address("127.0.0.1"), port, "mdi:lan", True)

                async def broker(reader, writer):
                    await proxy_connection(reader, writer, device)

                async with await asyncio.start_server(broker, "127.0.0.1", 0) as proxy:
                    proxy_port = proxy.sockets[0].getsockname()[1]
                    _, writer, code = await self.connect_through_proxy(proxy_port, b"127.0.0.1", port)
                    self.assertEqual(code, 0)
                    with self.assertRaises(ssl.SSLCertVerificationError):
                        await writer.start_tls(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), server_hostname="localhost")
                    writer.close()

                    reader, writer, code = await self.connect_through_proxy(proxy_port, b"127.0.0.1", port)
                    self.assertEqual(code, 0)
                    trusted = ssl.create_default_context(cafile=cert)
                    await writer.start_tls(trusted, server_hostname="localhost")
                    writer.write(b"GET /fixture HTTP/1.1\r\nHost: localhost\r\n\r\n")
                    await writer.drain()
                    self.assertTrue((await reader.read()).endswith(b"OK"))
                    writer.close()
                    await writer.wait_closed()


if __name__ == "__main__":
    unittest.main()
