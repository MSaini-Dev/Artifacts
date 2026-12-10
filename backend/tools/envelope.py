"""Universal tool response envelope and registry adapter."""

from __future__ import annotations

import functools
import json
from typing import Any, Callable, Dict

VALID_STATUS_CODES = frozenset({200, 207, 400, 401, 403, 404, 408, 409, 429, 500})


class ToolArgumentError(Exception):
    """Raised when a tool call fails argument validation before execution."""


def make_envelope(status_code: int, message: str, data: Any = None) -> Dict[str, Any]:
    """Construct a universal tool response envelope."""
    code = int(status_code)
    if code not in VALID_STATUS_CODES:
        code = 500
    return {
        "status_code": code,
        "message": str(message),
        "data": data,
    }


def is_valid_envelope(value: Any) -> bool:
    """Return True if value matches {status_code, message, data} with a valid status code."""
    if not isinstance(value, dict):
        return False
    if set(value.keys()) != {"status_code", "message", "data"}:
        return False
    code = value.get("status_code")
    if not isinstance(code, int) or isinstance(code, bool) or code not in VALID_STATUS_CODES:
        return False
    if not isinstance(value.get("message"), str):
        return False
    if code not in (200, 207) and value.get("data") is not None:
        return False
    return True


def wrap_tool_result(value: Any) -> Dict[str, Any]:
    """Normalize a raw tool return value into the universal envelope."""
    if is_valid_envelope(value):
        return value
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith("{"):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, dict):
                    return wrap_tool_result(parsed)
            except (json.JSONDecodeError, TypeError):
                pass
        if stripped.lower().startswith("error"):
            return make_envelope(500, stripped, None)
        return make_envelope(200, "ok", value)
    if isinstance(value, dict):
        if "status_code" in value and "message" in value:
            code = value.get("status_code")
            if isinstance(code, int) and code in VALID_STATUS_CODES:
                data = value.get("data") if code in (200, 207) else None
                return make_envelope(code, str(value.get("message", "")), data)
        if value.get("success") is False or value.get("error"):
            msg = str(value.get("error") or value.get("message") or "Tool failed")
            return make_envelope(500, msg, None)
    return make_envelope(200, "ok", value)


def wrap_tool_exception(exc: Exception) -> Dict[str, Any]:
    """Map an unhandled tool exception to an error envelope."""
    exc_name = exc.__class__.__name__
    if any(tok in exc_name for tok in ("RefreshError", "GoogleAuth", "GoogleReauthorization", "GoogleAuthentication")):
        return make_envelope(401, str(exc) or "Authentication expired or missing")
    if isinstance(exc, PermissionError):
        return make_envelope(403, str(exc) or "Permission denied")
    if isinstance(exc, (FileNotFoundError, KeyError)):
        return make_envelope(404, str(exc) or "Not found")
    if isinstance(exc, TimeoutError):
        return make_envelope(408, str(exc) or "Timeout")
    if isinstance(exc, ToolArgumentError):
        return make_envelope(400, str(exc) or "Bad arguments")
    return make_envelope(500, str(exc) or exc_name)


def envelope_adapter(func: Callable[..., Any]) -> Callable[..., Dict[str, Any]]:
    """Wrap a legacy or native tool function so it always returns a valid envelope."""

    @functools.wraps(func)
    def _wrapped(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        try:
            result = func(*args, **kwargs)
            return wrap_tool_result(result)
        except Exception as exc:
            return wrap_tool_exception(exc)

    return _wrapped
