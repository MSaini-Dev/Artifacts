"""Start the local Arya services and reuse instances that are already ready."""

import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = "127.0.0.1"
API_PORT = 8000
UI_PORT = 5173


def _http_body(host: str, port: int, path: str) -> bytes:
    connection = http.client.HTTPConnection(host, port, timeout=1)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.read(2_000_000) if response.status == 200 else b""
    except (OSError, http.client.HTTPException):
        return b""
    finally:
        connection.close()


def backend_ready(host: str = LOOPBACK, port: int = API_PORT) -> bool:
    try:
        spec = json.loads(_http_body(host, port, "/openapi.json"))
        return spec["info"]["title"] == "Brain Studio UI Server" and "/api/chat" in spec["paths"]
    except (ValueError, KeyError, TypeError):
        return False


def frontend_ready() -> bool:
    body = _http_body(LOOPBACK, UI_PORT, "/")
    return b"<title>Brain Studio</title>" in body and b"/@vite/client" in body and b"/src/main.tsx" in body


def _port_open(port: int) -> bool:
    try:
        with socket.create_connection((LOOPBACK, port), timeout=1):
            return True
    except OSError:
        return False


def wait_until_ready(
    probe: Callable[[], bool], seconds: float, process: subprocess.Popen | None = None
) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if probe():
            return True
        if time.monotonic() >= deadline or (process is not None and process.poll() is not None):
            return False
        time.sleep(0.25)


def _check_service(name: str, port: int, probe: Callable[[], bool]) -> bool:
    if probe():
        print(f"{name} already running on port {port}.")
        return True
    if _port_open(port):
        if wait_until_ready(probe, 5):
            print(f"{name} already running on port {port}.")
            return True
        raise RuntimeError(f"Port {port} is occupied and did not respond as {name}.")
    return False


def _start_service(
    name: str, argv: list[str], cwd: Path, env: dict[str, str], log: Path, probe: Callable[[], bool]
) -> None:
    print(f"Starting {name}. Log: {log}", flush=True)
    with log.open("wb") as output:
        process = subprocess.Popen(
            argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    if not wait_until_ready(probe, 60, process):
        raise RuntimeError(f"{name} did not become ready. See {log}.")


def _launch() -> None:
    api_running = _check_service("Brain API", API_PORT, backend_ready)
    ui_running = _check_service("Brain UI", UI_PORT, frontend_ready)
    frontend = ROOT / "frontend"
    vite = frontend / "node_modules" / "vite" / "bin" / "vite.js"
    node = shutil.which("node") if not ui_running else None
    if not ui_running and (not node or not vite.is_file()):
        raise RuntimeError("The web UI requires Node.js and frontend dependencies. Run setup.bat first.")

    env = os.environ.copy()
    env["PORT"] = str(API_PORT)
    env.setdefault("ARYA_MEMORY_VAULT_PATH", str(ROOT / "data" / "AryaMemory_Primary"))
    env.setdefault("MESH_PORT", "8765")
    env.setdefault("MESH_AGENT_PORT", str(API_PORT))
    env.setdefault("MESH_API_URL", "http://127.0.0.1:8766")
    if not (api_running and ui_running):
        logs = Path(tempfile.mkdtemp(prefix="arya-start-"))
        if not api_running:
            _start_service(
                "Brain API", [sys.executable, "-m", "backend.run_server"],
                ROOT, env, logs / "backend.log", backend_ready,
            )
        if not ui_running:
            _start_service(
                "Brain UI", [str(node), str(vite), "--host", LOOPBACK, "--port", str(UI_PORT), "--strictPort"],
                frontend, env, logs / "frontend.log", frontend_ready,
            )

    if not wait_until_ready(lambda: backend_ready(LOOPBACK, UI_PORT), 5):
        raise RuntimeError("Brain UI is running, but its API proxy could not reach Brain API.")
    if not wait_until_ready(lambda: bool(_http_body(LOOPBACK, UI_PORT, "/api/stats")), 5):
        raise RuntimeError("Brain API is reachable, but the dashboard database check failed. Check its log.")
    print(f"React UI:  http://{LOOPBACK}:{UI_PORT}/")
    print(f"Brain API: http://{LOOPBACK}:{API_PORT}/docs")


def main() -> int:
    try:
        _launch()
    except (OSError, RuntimeError) as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
