"""Tests for Phase 2: Universal tool response envelope, adapter, and execute_tool validation."""

import json

from backend.agent.tool_gateway import DEFAULT_TOOL_OUTPUT_CAP, RunContext, execute_tool
from backend.tools.envelope import (
    envelope_adapter,
    is_valid_envelope,
    make_envelope,
    ToolArgumentError,
    wrap_tool_result,
    wrap_tool_exception,
)


def test_envelope_adapter_wraps_legacy_and_exceptions():
    @envelope_adapter
    def legacy_str(x: str) -> str:
        return f"hello {x}"

    @envelope_adapter
    def legacy_err() -> str:
        raise FileNotFoundError("missing.txt")

    @envelope_adapter
    def native_partial() -> dict:
        return make_envelope(207, "partial", {"ok": ["a"], "failed": ["b"]})

    assert legacy_str("world") == {"status_code": 200, "message": "ok", "data": "hello world"}

    res2 = legacy_err()
    assert res2["status_code"] == 404
    assert res2["data"] is None
    assert "missing.txt" in res2["message"]

    res3 = native_partial()
    assert res3["status_code"] == 207
    assert res3["data"] == {"ok": ["a"], "failed": ["b"]}


def test_failure_shaped_returns_map_to_non_200():
    assert wrap_tool_result({"success": False, "error": "bad"})["status_code"] == 500
    assert wrap_tool_result({"error": "something broke"})["status_code"] == 500
    assert wrap_tool_result("Error: file not readable")["status_code"] == 500
    assert wrap_tool_result('{"success": false, "error": "nope"}')["status_code"] == 500


def test_auth_exception_maps_to_401():
    class RefreshError(Exception):
        pass

    @envelope_adapter
    def auth_fail():
        raise RefreshError("token expired")

    res = auth_fail()
    assert res["status_code"] == 401
    assert res["data"] is None


def test_unknown_value_and_type_errors_are_tool_errors():
    assert wrap_tool_exception(ValueError("runtime state broke"))["status_code"] == 500
    assert wrap_tool_exception(TypeError("internal bug"))["status_code"] == 500
    assert wrap_tool_exception(ToolArgumentError("required field is missing"))["status_code"] == 400


def test_is_valid_envelope_rejects_bad_shapes():
    assert is_valid_envelope({"status_code": 200, "message": "ok", "data": None})
    assert is_valid_envelope({"status_code": 207, "message": "partial", "data": {"ok": []}})
    assert not is_valid_envelope({"status_code": 404, "message": "nope", "data": {"x": 1}})
    assert not is_valid_envelope({"status_code": 999, "message": "bad", "data": None})
    assert not is_valid_envelope({"status_code": 200, "message": "ok"})
    assert wrap_tool_result({"status_code": 400, "message": "bad", "data": "ignored"}) == {
        "status_code": 400,
        "message": "bad",
        "data": None,
    }


def test_execute_tool_validates_envelope_207_truncation_and_redaction():
    class FakePartialTool:
        name = "fake_batch"

        def invoke(self, args):
            return make_envelope(207, "4 ok, 1 failed", {"ok": ["1", "2", "3", "4"], "failed": [{"id": "5", "reason": "404"}]})

    ctx = RunContext(agent_id="machine")
    res_partial = execute_tool(FakePartialTool(), {}, ctx)
    assert res_partial.status == "partial"
    assert res_partial.envelope["status_code"] == 207

    class FakeHugeTool:
        name = "fake_huge"

        def invoke(self, args):
            return {"big": "x" * (DEFAULT_TOOL_OUTPUT_CAP + 5000)}

    res_huge = execute_tool(FakeHugeTool(), {}, ctx)
    parsed = json.loads(res_huge.output)
    assert parsed["status_code"] == 200
    assert len(res_huge.output) <= DEFAULT_TOOL_OUTPUT_CAP + 200
