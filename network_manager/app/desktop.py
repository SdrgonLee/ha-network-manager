"""Run the desktop and its loopback relay inside the browser namespace."""

import os
from pathlib import Path
import secrets
import subprocess
import sys
import time


def main(directory: Path, url: str, verify_ssl: bool) -> int:
    os.umask(0o077)
    os.environ.update({
        "DISPLAY": ":99",
        "XAUTHORITY": str(directory / "Xauthority"),
        "XDG_RUNTIME_DIR": str(directory),
    })
    subprocess.run(
        ["/usr/bin/xauth", "add", ":99", ".", secrets.token_hex(16)], check=True,
    )
    display = subprocess.Popen([
        "/usr/bin/Xtigervnc", ":99", "-auth", os.environ["XAUTHORITY"],
        "-geometry", "1280x800", "-depth", "24", "-nolisten", "tcp",
        "-rfbport", "-1", "-rfbunixpath", str(directory / "screen.sock"),
        "-SecurityTypes", "None", "-AcceptCutText=0", "-SendCutText=0",
    ])
    for _ in range(100):
        if display.poll() is not None:
            return 1
        if (directory / "screen.sock").is_socket():
            break
        time.sleep(0.05)
    else:
        return 1

    relay = subprocess.Popen([
        "/usr/bin/socat", "TCP4-LISTEN:1080,bind=127.0.0.1,reuseaddr,fork,max-children=64",
        f"UNIX-CONNECT:{directory / 'proxy.sock'}",
    ])
    window_manager = subprocess.Popen(["/usr/bin/matchbox-window-manager", "-use_titlebar", "no"])
    command = [
        "/usr/bin/chromium", "--disable-setuid-sandbox", "--disable-breakpad",
        "--disable-crash-reporter", "--disable-background-networking", "--disable-quic",
        "--disable-extensions", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
        "--ozone-platform=x11", "--password-store=basic", "--kiosk",
        "--proxy-server=socks5://127.0.0.1:1080", "--proxy-bypass-list=<-loopback>",
        f"--user-data-dir={directory / 'profile'}",
    ]
    if not verify_ssl:
        command.append("--ignore-certificate-errors")
    browser = subprocess.Popen([*command, url])
    while all(process.poll() is None for process in (display, relay, window_manager, browser)):
        time.sleep(0.2)
    return 1 if browser.poll() is None else browser.returncode


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2], sys.argv[3] == "true"))
