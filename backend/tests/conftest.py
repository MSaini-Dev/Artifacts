"""Network isolation for unit tests; explicitly marked integration tests opt out."""

import atexit
import os
import secrets
import shutil
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
import ipaddress

import pytest


# Configure storage before pytest imports application modules.
_test_state = TemporaryDirectory(prefix="arya-tests-")
atexit.register(_test_state.cleanup)
_test_root = Path(_test_state.name)
os.environ["DB_PATH"] = str(_test_root / "API_Store.db")
os.environ["ARYA_MEMORY_VAULT_PATH"] = str(_test_root / "AryaMemory_Test")
os.environ["ARYA_SESSION_TOKEN"] = secrets.token_hex(24)
os.environ["ARYA_SCRIPT_OUTPUT_DIR"] = str(_test_root / "script_outputs")
os.environ["ARYA_UNDO_DIR"] = str(_test_root / "undo")
os.environ["GOOGLE_WORKSPACE_TOKEN_PATH"] = str(_test_root / "workspace-token.json")
registry = _test_root / "tools_registry.json"
shutil.copyfile(Path(__file__).resolve().parents[1] / "tools" / registry.name, registry)
os.environ["ARYA_TOOLS_REGISTRY_PATH"] = str(registry)

# Read provider credentials only from the invoking environment, even when
# integration tests are explicitly enabled.
import dotenv
dotenv.load_dotenv = lambda *args, **kwargs: False


def pytest_configure(config):
    if not config.option.basetemp:
        config.option.basetemp = str(_test_root / "pytest")


@pytest.fixture(autouse=True)
def block_network_for_unit_tests(request, monkeypatch):
    if request.node.get_closest_marker("integration"):
        return

    def is_loopback(address):
        host = address[0] if isinstance(address, tuple) and address else address
        if isinstance(host, str) and host.lower() == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except (ValueError, TypeError):
            return False

    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_create_connection = socket.create_connection

    def blocked_connect(sock, address):
        if is_loopback(address):
            return original_connect(sock, address)
        raise RuntimeError("External network access is disabled in unit tests; mark live tests integration")

    def blocked_connect_ex(sock, address):
        if is_loopback(address):
            return original_connect_ex(sock, address)
        raise RuntimeError("External network access is disabled in unit tests; mark live tests integration")

    def blocked_create_connection(address, *args, **kwargs):
        if is_loopback(address):
            return original_create_connection(address, *args, **kwargs)
        raise RuntimeError("External network access is disabled in unit tests; mark live tests integration")

    monkeypatch.setattr(socket.socket, "connect", blocked_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked_connect_ex)
    monkeypatch.setattr(socket, "create_connection", blocked_create_connection)
