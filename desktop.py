"""
Stock Ratings desktop launcher.

Starts the Streamlit server on a private port bound to localhost, then shows it
in a native macOS window (WKWebView) instead of a browser tab. The server is
shut down when the window closes.
"""

import atexit
import os
import socket
import subprocess
import sys
import time

import webview

HERE = os.path.dirname(os.path.abspath(__file__))
VENV_PYTHON = os.path.join(HERE, ".venv", "bin", "python")
LOG_PATH = os.path.join(HERE, "stockratings.log")

# Streamlit takes a few seconds to import on a cold start
STARTUP_TIMEOUT = 90


def find_free_port() -> int:
    """Ask the OS for an unused port so two copies never collide"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_server(port: int, process: subprocess.Popen, timeout: int = STARTUP_TIMEOUT) -> bool:
    """Poll until Streamlit accepts connections, or the process dies"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.25)
    return False


def start_server(port: int) -> subprocess.Popen:
    python = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
    log = open(LOG_PATH, "w")
    return subprocess.Popen(
        [
            python, "-m", "streamlit", "run", os.path.join(HERE, "app.py"),
            "--server.port", str(port),
            "--server.address", "127.0.0.1",
            "--server.headless", "true",
            "--server.fileWatcherType", "none",
            "--browser.gatherUsageStats", "false",
            "--client.toolbarMode", "minimal",
        ],
        cwd=HERE,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def set_mac_app_identity():
    """Make the menu bar say 'Stock Ratings' rather than 'Python'"""
    try:
        from AppKit import NSBundle
        bundle = NSBundle.mainBundle()
        info = bundle.localizedInfoDictionary() or bundle.infoDictionary()
        if info is not None:
            info["CFBundleName"] = "Stock Ratings"
    except Exception:
        pass


def main():
    set_mac_app_identity()
    port = find_free_port()
    server = start_server(port)

    def shutdown():
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()

    atexit.register(shutdown)

    if not wait_for_server(port, server):
        tail = ""
        try:
            with open(LOG_PATH) as f:
                tail = f.read()[-1500:]
        except OSError:
            pass
        webview.create_window(
            "Stock Ratings - startup failed",
            html=(
                "<body style='font-family:-apple-system;background:#0E1117;color:#eee;padding:2rem'>"
                "<h2 style='color:#D4AF37'>Stock Ratings could not start</h2>"
                f"<pre style='white-space:pre-wrap;color:#888;font-size:12px'>{tail}</pre></body>"
            ),
            width=900, height=600,
        )
        webview.start()
        shutdown()
        return 1

    webview.create_window(
        "Stock Ratings",
        f"http://127.0.0.1:{port}",
        width=1500,
        height=950,
        min_size=(1000, 700),
    )
    webview.start()  # blocks until the window is closed
    shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
