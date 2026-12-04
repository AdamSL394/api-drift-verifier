"""Run the mock server under a small supervisor.

- Restarts uvicorn if it crashes, with exponential backoff (1s, 2s, 4s ... max 30s).
- Gives up after MAX_RESTARTS crashes in a row; the counter resets once the
  server has stayed up for STABLE_SECONDS.
- Refuses to start if the port is already taken (retrying would not help).
- Waits for /health before declaring the server ready.
- Ctrl+C / SIGTERM stop the server cleanly without a restart.

Usage:
    python -m mock_server.run            # documented behaviour
    DRIFT=1 python -m mock_server.run    # drifted behaviour
"""

import os
import signal
import socket
import subprocess
import sys
import time

import httpx

HOST = os.getenv("MOCK_HOST", "127.0.0.1")
PORT = int(os.getenv("MOCK_PORT", "8000"))
MAX_RESTARTS = 5
STABLE_SECONDS = 60
MAX_BACKOFF = 30

stopping = False


def wait_until_ready(base_url: str, attempts: int = 20, delay: float = 0.25) -> bool:
    """Poll /health until it answers 200 or attempts run out."""
    for _ in range(attempts):
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(delay)
    return False


def port_in_use(host: str, port: int) -> bool:
    """A busy port is a config problem, not a crash: fail fast instead of retrying."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex((host, port)) == 0


def start_server() -> subprocess.Popen:
    cmd = [
        sys.executable, "-m", "uvicorn", "mock_server.app:app",
        "--host", HOST, "--port", str(PORT),
        "--timeout-keep-alive", "5",
        "--timeout-graceful-shutdown", "5",
    ]
    return subprocess.Popen(cmd)


def main() -> int:
    global stopping
    base_url = f"http://{HOST}:{PORT}"
    proc = None

    def handle_stop(signum, _frame):
        global stopping
        stopping = True
        if proc and proc.poll() is None:
            proc.terminate()

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)

    if port_in_use(HOST, PORT):
        print(f"[supervisor] port {PORT} is already in use; set MOCK_PORT to another port", flush=True)
        return 2

    crashes = 0
    while not stopping:
        proc = start_server()
        started = time.monotonic()

        if wait_until_ready(base_url):
            print(f"[supervisor] ready at {base_url} (DRIFT={os.getenv('DRIFT', '0')})", flush=True)
        else:
            print("[supervisor] server did not become healthy in time", flush=True)

        code = proc.wait()
        if stopping:
            break

        if time.monotonic() - started >= STABLE_SECONDS:
            crashes = 0
        crashes += 1
        if crashes > MAX_RESTARTS:
            print(f"[supervisor] exited {code}; {MAX_RESTARTS} restarts used, giving up", flush=True)
            return 1

        backoff = min(2 ** (crashes - 1), MAX_BACKOFF)
        print(f"[supervisor] exited {code}; restart {crashes}/{MAX_RESTARTS} in {backoff}s", flush=True)
        time.sleep(backoff)

    print("[supervisor] stopped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
