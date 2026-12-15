"""Native Windows shell for the locally hosted Quantum-AI Defense Dashboard."""

from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import logging
import os
from pathlib import Path

import webview


APP_TITLE = "Quantum-AI Defense Dashboard"
STARTUP_TIMEOUT_SECONDS = 30
APP_DATA_DIR = Path(os.getenv("LOCALAPPDATA", Path.home())) / "QuantumAIDefenseDashboard"
APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    filename=APP_DATA_DIR / "desktop_launcher.log",
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)


def find_unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def server_command(port: int) -> list[str]:
    if getattr(sys, "frozen", False):
        server = Path(sys._MEIPASS) / "quantum_dashboard_server.exe"
        return [str(server), "--port", str(port)]
    return [sys.executable, str(Path(__file__).with_name("desktop_server.py")), "--port", str(port)]


def wait_until_ready(process: subprocess.Popen[bytes], url: str) -> bool:
    deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=1) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.2)
    return False


def main() -> None:
    port = find_unused_port()
    url = f"http://127.0.0.1:{port}"
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    command = server_command(port)
    logging.info("Starting dashboard server on port %s", port)
    server = subprocess.Popen(command, creationflags=creation_flags)

    if not wait_until_ready(server, url):
        logging.error("Dashboard server did not become ready; exit code=%s", server.poll())
        server.terminate()
        raise RuntimeError("The local dashboard server did not start. Check the application log.")

    try:
        logging.info("Opening native dashboard window")
        webview.create_window(APP_TITLE, url, width=1440, height=900, min_size=(1024, 700))
        webview.start(gui="edgechromium", private_mode=True)
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.exception("Desktop dashboard failed to start")
        raise
