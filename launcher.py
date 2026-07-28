"""
Entry point for the packaged Buffett Stock Ratings.app.

A frozen bundle has no separate Python to spawn, so the executable re-runs
itself with --server to host Streamlit, while the parent process owns the
native window. pywebview must hold the main thread on macOS, which is why the
server is a child process rather than a thread.
"""

import atexit
import multiprocessing
import os
import socket
import subprocess
import sys
import time

SERVER_FLAG = "--server"
STARTUP_TIMEOUT = 120


def resource_path(name: str) -> str:
    """Locate a file bundled alongside the executable"""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def log_path() -> str:
    directory = os.path.expanduser("~/Library/Logs")
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError:
        directory = os.path.expanduser("~")
    return os.path.join(directory, "BuffettStockRatings.log")


def find_free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_server(port: int):
    """Child process: serve the Streamlit app in-process"""
    from streamlit.web import bootstrap

    script = resource_path("app.py")
    os.chdir(os.path.dirname(script))

    flag_options = {
        "server.port": port,
        "server.address": "127.0.0.1",
        "server.headless": True,
        "server.fileWatcherType": "none",
        "browser.gatherUsageStats": False,
        "client.toolbarMode": "minimal",
        "global.developmentMode": False,
    }
    bootstrap.load_config_options(flag_options=flag_options)
    bootstrap.run(script, False, [], flag_options)


def wait_for_server(port: int, process, timeout: int = STARTUP_TIMEOUT) -> bool:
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


def set_mac_app_identity():
    """Make the menu bar say 'Buffett Stock Ratings' rather than 'Python'"""
    try:
        from AppKit import NSBundle
        bundle = NSBundle.mainBundle()
        info = bundle.localizedInfoDictionary() or bundle.infoDictionary()
        if info is not None:
            info["CFBundleName"] = "Buffett Stock Ratings"
    except Exception:
        pass


def main() -> int:
    import webview

    set_mac_app_identity()
    port = find_free_port()

    log = open(log_path(), "w")
    server = subprocess.Popen(
        [sys.executable, SERVER_FLAG, str(port)],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=dict(os.environ, STOCKRATINGS_CHILD="1"),
    )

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
            with open(log_path()) as f:
                tail = f.read()[-2000:]
        except OSError:
            pass
        webview.create_window(
            "Buffett Stock Ratings - startup failed",
            html=("<body style='font-family:-apple-system;background:#0E1117;color:#eee;padding:2rem'>"
                  "<h2 style='color:#D4AF37'>Buffett Stock Ratings could not start</h2>"
                  f"<pre style='white-space:pre-wrap;color:#888;font-size:12px'>{tail}</pre></body>"),
            width=900, height=600,
        )
        webview.start()
        shutdown()
        return 1

    webview.create_window(
        "Buffett Stock Ratings",
        f"http://127.0.0.1:{port}",
        width=1500,
        height=950,
        min_size=(1000, 700),
    )
    webview.start()  # blocks until the window closes
    shutdown()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) > 2 and sys.argv[1] == SERVER_FLAG:
        run_server(int(sys.argv[2]))
    else:
        sys.exit(main())
