"""Run the FastAPI backend."""

import errno
import os
import socket
import sys
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import uvicorn

from backend.launch_app import backend_ready, wait_until_ready
from backend.server import _api_bind_host, app


def main() -> int:
    port = int(os.environ.get("PORT", 8000))
    host = _api_bind_host()
    probe_host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET

    # Reserve the port before Uvicorn runs application startup.
    with socket.socket(family) as listener:
        if os.name != "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((host, port))
        except OSError as error:
            if error.errno == errno.EADDRINUSE or getattr(error, "winerror", None) in (10013, 10048):
                if wait_until_ready(lambda: backend_ready(probe_host, port), 5):
                    print(f"Brain API already running on port {port}.")
                    return 0
            print(f"Brain API could not bind {host}:{port}: {error}", file=sys.stderr)
            return 1

        print(f"Starting the Brain Studio backend on port {listener.getsockname()[1]}", flush=True)
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=port))
        server.run(sockets=[listener])
        return 0 if server.started else 1


if __name__ == "__main__":
    raise SystemExit(main())
