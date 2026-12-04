"""Run the desktop and its loopback relay inside the browser namespace."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

DISPLAY_NUMBER = 99


def launch(name: str, command: list[str], *, stderr=subprocess.DEVNULL):
    try:
        return subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=stderr)
    except OSError as error:
        raise SystemExit(f"{name} launch failed (errno {error.errno}): {error.strerror}") from None


def main(directory: Path, url: str, verify_ssl: bool, languages: str, pixel_ratio: str) -> int:
    os.umask(0o077)
    profile = directory / "profile"
    if languages:
        preferences = profile / "Default" / "Preferences"
        preferences.parent.mkdir(parents=True)
        preferences.write_text(json.dumps({"intl": {"accept_languages": languages}}), encoding="utf-8")
    os.environ.update({
        "DISPLAY": f":{DISPLAY_NUMBER}",
        "XAUTHORITY": str(directory / "Xauthority"),
        "XDG_RUNTIME_DIR": str(directory),
    })
    authentication = launch(
        "xauth", ["/usr/bin/xauth", "add", os.environ["DISPLAY"], ".", secrets.token_hex(16)],
    )
    if authentication.wait():
        raise SystemExit(f"xauth exited with status {authentication.returncode}.")

    screen_socket = directory / "screen.sock"
    with tempfile.TemporaryFile() as display_log:
        display = launch("TigerVNC", [
            "/usr/bin/Xtigervnc", os.environ["DISPLAY"], "-auth", os.environ["XAUTHORITY"],
            "-geometry", "1280x800", "-depth", "24", "-nolisten", "tcp",
            "-rfbport", "-1", "-rfbunixpath", str(screen_socket),
            "-SecurityTypes", "None", "-AcceptCutText=0", "-SendCutText=0",
        ], stderr=display_log)
        for _ in range(100):
            if display.poll() is not None or screen_socket.is_socket():
                break
            time.sleep(0.05)
        status = display.poll()
        if status is not None or not screen_socket.is_socket():
            display_log.seek(0)
            detail = display_log.read(4096).decode(errors="replace").strip()
            message = (
                f"TigerVNC exited with status {status} before startup."
                if status is not None else "TigerVNC did not create the screen socket."
            )
            raise SystemExit(f"{message}\n{detail}" if detail else message)

    relay = launch("SOCKS relay", [
        "/usr/bin/socat", "TCP4-LISTEN:1080,bind=127.0.0.1,reuseaddr,fork,max-children=64",
        f"UNIX-CONNECT:{directory / 'proxy.sock'}",
    ])
    window_manager = launch("window manager", ["/usr/bin/matchbox-window-manager", "-use_titlebar", "no"])
    command = [
        "/usr/bin/chromium", "--disable-setuid-sandbox", "--disable-breakpad",
        "--disable-crash-reporter", "--disable-background-networking", "--disable-quic",
        "--disable-extensions", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        "--ozone-platform=x11", "--password-store=basic", "--kiosk",
        "--proxy-server=socks5://127.0.0.1:1080", "--proxy-bypass-list=<-loopback>",
        f"--user-data-dir={profile}", f"--force-device-scale-factor={pixel_ratio}",
    ]
    if not verify_ssl:
        command.append("--ignore-certificate-errors")
    browser = launch("Chromium", [*command, url])
    processes = {"TigerVNC": display, "SOCKS relay": relay, "window manager": window_manager, "Chromium": browser}
    while True:
        for name, process in processes.items():
            status = process.poll()
            if status is None:
                continue
            if process is browser and not status:
                return 0
            raise SystemExit(f"{name} exited with status {status}.")
        time.sleep(0.2)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2], sys.argv[3] == "true", sys.argv[4], sys.argv[5]))
