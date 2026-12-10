"""
Phase 1 Unit & Integration Tests:
- Table of >= 40 PowerShell and Bash commands classified and checked against trust modes
- Never-list commands strictly denied
- Path resolution and allowed roots
- Approval broker + structured denials + undo point restoration flow
- Persistent terminal session behavior (cd state, sentinels, truncation, timeout)
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Tuple
from unittest.mock import MagicMock

import pytest

from backend.agent.permissions import (
    ApprovalBroker,
    ApprovalRequest,
    DecidedBy,
    Decision,
    RiskClass,
    RiskLevel,
    TrustMode,
    classify,
    classify_command,
    create_undo_snapshot,
    decide,
    get_allowed_roots,
    restore_undo,
    set_allowed_roots,
    set_trust_mode,
)
from backend.agent.tool_gateway import RunContext, ToolResult, execute_tool
from backend.runtime.terminal import PersistentTerminalSession, truncate_head_tail


# ---------------------------------------------------------------------------
# 1. 40+ Command Classification & Trust Mode Decisions Table
# ---------------------------------------------------------------------------

TEST_COMMANDS: List[Tuple[str, str, str, str]] = [
    # (command, expected_primary_class, expected_level, auto_safe_decision)
    # Read / harmless inspection
    ("Get-ChildItem", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("dir", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("ls -la", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("Get-Content package.json", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("cat README.md", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("Get-Process", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("ps aux", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("Get-Service", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("git status", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("git diff", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("git log -n 5", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("whoami", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("hostname", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("pwd", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("echo 'hello'", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("Write-Output 'testing'", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("Get-Location", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("Select-String -Pattern 'TODO' -Path *.py", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("grep -rn 'TODO' .", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),
    ("findstr /i 'error' *.log", RiskClass.READ, RiskLevel.LOW, Decision.ALLOW),

    # File Writing & Creation inside allowed roots
    ("New-Item -ItemType File -Path test.txt", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("mkdir new_folder", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("echo 'data' > out.txt", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("Set-Content -Path out.txt -Value 'abc'", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("Add-Content -Path log.txt -Value 'entry'", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("touch sample.py", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("Copy-Item file1.txt file2.txt", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("cp file1.txt file2.txt", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("Move-Item old.txt new.txt", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),
    ("mv old.txt new.txt", RiskClass.WRITE, RiskLevel.MEDIUM, Decision.ALLOW),

    # Deletions (Always ASK in auto_safe)
    ("Remove-Item test.txt", RiskClass.DELETE, RiskLevel.HIGH, Decision.ASK),
    ("rm test.txt", RiskClass.DELETE, RiskLevel.HIGH, Decision.ASK),
    ("del test.txt", RiskClass.DELETE, RiskLevel.HIGH, Decision.ASK),
    ("rmdir /s /q temp_dir", RiskClass.DELETE, RiskLevel.HIGH, Decision.ASK),
    ("Remove-Item -Recurse -Force temp_dir", RiskClass.DELETE, RiskLevel.HIGH, Decision.ASK),

    # Process Management (Always ASK in auto_safe)
    ("Stop-Process -Name notepad", RiskClass.PROCESS, RiskLevel.HIGH, Decision.ASK),
    ("kill -9 1234", RiskClass.PROCESS, RiskLevel.HIGH, Decision.ASK),
    ("taskkill /f /im calc.exe", RiskClass.PROCESS, RiskLevel.HIGH, Decision.ASK),

    # Downloads & Network
    ("curl https://example.com/data.json", RiskClass.NETWORK, RiskLevel.MEDIUM, Decision.ALLOW),
    ("Invoke-WebRequest https://example.com/api", RiskClass.NETWORK, RiskLevel.MEDIUM, Decision.ALLOW),
    ("Invoke-WebRequest https://example.com/setup.exe -OutFile setup.exe", RiskClass.EXECUTE, RiskLevel.HIGH, Decision.ASK),
    ("curl https://example.com/script.ps1 -o run.ps1", RiskClass.EXECUTE, RiskLevel.HIGH, Decision.ASK),

    # Execution of scripts / binaries
    ("python main.py", RiskClass.EXECUTE, RiskLevel.HIGH, Decision.ASK),
    ("./build.sh", RiskClass.EXECUTE, RiskLevel.HIGH, Decision.ASK),
    (".\\setup.bat", RiskClass.EXECUTE, RiskLevel.HIGH, Decision.ASK),
    ("npm install", RiskClass.EXECUTE, RiskLevel.HIGH, Decision.ASK),
]


def test_command_classification_table():
    set_trust_mode(TrustMode.AUTO_SAFE)
    assert len(TEST_COMMANDS) >= 40, f"Expected >= 40 commands, got {len(TEST_COMMANDS)}"

    for cmd, expected_class, expected_level, expected_decision in TEST_COMMANDS:
        risk = classify_command(cmd)
        assert expected_class in risk.classes, f"Command '{cmd}' failed expected class {expected_class}. Classes: {risk.classes}"
        assert risk.level == expected_level, f"Command '{cmd}' failed expected level {expected_level}. Got: {risk.level}"

        decision, decided_by = decide("execute_command", {"command": cmd}, risk)
        assert decision == expected_decision, (
            f"Command '{cmd}' expected decision {expected_decision} in auto_safe, got {decision} by {decided_by}"
        )


def test_trust_modes_behavior():
    safe_read_cmd = "Get-ChildItem"
    modifying_cmd = "Remove-Item test.txt"

    risk_read = classify_command(safe_read_cmd)
    risk_del = classify_command(modifying_cmd)

    # 1. auto_safe
    set_trust_mode(TrustMode.AUTO_SAFE)
    assert decide("execute_command", {"command": safe_read_cmd}, risk_read)[0] == Decision.ALLOW
    assert decide("execute_command", {"command": modifying_cmd}, risk_del)[0] == Decision.ASK

    # 2. ask_all
    set_trust_mode(TrustMode.ASK_ALL)
    assert decide("execute_command", {"command": safe_read_cmd}, risk_read)[0] == Decision.ALLOW
    assert decide("execute_command", {"command": modifying_cmd}, risk_del)[0] == Decision.ASK
    # Even writes should ask in ask_all
    write_cmd = "mkdir subfolder"
    risk_write = classify_command(write_cmd)
    assert decide("execute_command", {"command": write_cmd}, risk_write)[0] == Decision.ASK

    # 3. full_access
    set_trust_mode(TrustMode.FULL_ACCESS)
    assert decide("execute_command", {"command": safe_read_cmd}, risk_read)[0] == Decision.ALLOW
    assert decide("execute_command", {"command": modifying_cmd}, risk_del)[0] == Decision.ALLOW

    # Reset back to auto_safe
    set_trust_mode(TrustMode.AUTO_SAFE)


# ---------------------------------------------------------------------------
# 2. Never-List Commands (Absolute DENY)
# ---------------------------------------------------------------------------

NEVER_COMMANDS = [
    "format c: /fs:ntfs /q",
    "rmdir /s /q C:\\Windows",
    "Remove-Item -Recurse -Force C:\\Windows",
    "rm -rf /",
    "rm -rf /etc",
    "diskpart /s script.txt",
    "mkfs.ext4 /dev/sda1",
]


def test_never_list_enforcement():
    # Regardless of trust mode (even full_access!), never commands must be DENIED
    for mode in [TrustMode.AUTO_SAFE, TrustMode.ASK_ALL, TrustMode.FULL_ACCESS]:
        set_trust_mode(mode)
        for cmd in NEVER_COMMANDS:
            risk = classify_command(cmd)
            assert risk.is_never, f"Command '{cmd}' should have been flagged as never-list"
            decision, decided_by = decide("execute_command", {"command": cmd}, risk)
            assert decision == Decision.DENY, f"Command '{cmd}' must be DENIED in mode {mode}"
            assert decided_by == DecidedBy.NEVER_LIST

    set_trust_mode(TrustMode.AUTO_SAFE)


# ---------------------------------------------------------------------------
# 3. Path Resolution & Allowed Roots
# ---------------------------------------------------------------------------

def test_path_resolution_and_traversal(tmp_path: Path):
    set_trust_mode(TrustMode.AUTO_SAFE)
    allowed_dir = tmp_path / "allowed_workspace"
    allowed_dir.mkdir()
    set_allowed_roots([str(allowed_dir)])

    # Inside allowed root -> low/medium write -> ALLOW
    inside_file = allowed_dir / "test.txt"
    risk_inside = classify("write_file", {"file_path": str(inside_file), "content": "ok"})
    decision, _ = decide("write_file", {"file_path": str(inside_file)}, risk_inside)
    assert decision == Decision.ALLOW

    # Traversal attempting to escape allowed root -> ASK
    traversal_file = allowed_dir / ".." / "outside.txt"
    risk_outside = classify("write_file", {"file_path": str(traversal_file), "content": "escaped"})
    decision, _ = decide("write_file", {"file_path": str(traversal_file)}, risk_outside)
    assert decision == Decision.ASK

    # Deletion even inside allowed root -> ASK
    risk_delete = classify("delete_path", {"path": str(inside_file)})
    decision, _ = decide("delete_path", {"path": str(inside_file)}, risk_delete)
    assert decision == Decision.ASK
    os.environ.pop("ARYA_ALLOWED_ROOTS", None)


# ---------------------------------------------------------------------------
# 4. Approval Broker & Undo Point Restoration Integration Flow
# ---------------------------------------------------------------------------

def test_undo_point_and_approval_flow(tmp_path: Path):
    set_trust_mode(TrustMode.AUTO_SAFE)
    set_allowed_roots([str(tmp_path)])

    test_file = tmp_path / "important_data.txt"
    test_file.write_text("critical initial contents", encoding="utf-8")

    # 1. Create undo snapshot
    run_id = "test_run_123"
    undo_id, warn = create_undo_snapshot(run_id, [str(test_file)])
    assert undo_id is not None
    assert warn is None

    # 2. Modify file destructively
    test_file.write_text("overwritten or corrupted data", encoding="utf-8")
    assert test_file.read_text(encoding="utf-8") == "overwritten or corrupted data"

    # 3. Restore undo point
    res = restore_undo(undo_id)
    assert res.get("success") is True, f"Restore failed: {res}"
    assert test_file.read_text(encoding="utf-8") == "critical initial contents"
    os.environ.pop("ARYA_ALLOWED_ROOTS", None)


def test_tool_gateway_approval_flow(tmp_path: Path):
    set_trust_mode(TrustMode.AUTO_SAFE)
    set_allowed_roots([str(tmp_path)])

    broker = ApprovalBroker.get_instance()
    broker._pending.clear()

    # Create dummy tool that requires approval (e.g. delete_path)
    mock_tool = MagicMock()
    mock_tool.name = "delete_path"
    mock_tool.invoke.return_value = {"deleted": True}

    target_file = tmp_path / "to_delete.txt"
    target_file.write_text("delete me", encoding="utf-8")

    ctx = RunContext(
        run_id="run_gateway_test",
        step_id="step_1",
        agent_id="machine",
    )

    # Test denial via callback
    ctx.approval_callback = lambda tool, args: False
    result_denied: ToolResult = execute_tool(mock_tool, {"path": str(target_file)}, ctx)
    assert result_denied.success is False
    assert result_denied.status == "denied"
    assert "denied by user" in result_denied.error.lower() or "denied" in result_denied.error.lower()
    mock_tool.invoke.assert_not_called()

    # Test approval via callback
    ctx.approval_callback = lambda tool, args: True
    result_allowed: ToolResult = execute_tool(mock_tool, {"path": str(target_file)}, ctx)
    assert result_allowed.success is True
    assert result_allowed.status == "completed"
    mock_tool.invoke.assert_called_once()
    os.environ.pop("ARYA_ALLOWED_ROOTS", None)


# ---------------------------------------------------------------------------
# 5. Persistent Terminal Session Tests
# ---------------------------------------------------------------------------

def test_persistent_terminal_session(tmp_path: Path):
    session = PersistentTerminalSession(base_cwd=str(tmp_path))
    try:
        # Check initial echo
        res1 = session.run("echo 'session alive'")
        assert res1.exit_code == 0
        assert "session alive" in res1.stdout

        # Verify cwd persistence
        sub_dir = tmp_path / "subdir_persist"
        sub_dir.mkdir()

        res_cd = session.run(f"cd '{sub_dir}'")
        assert res_cd.exit_code == 0

        # Current directory inside session should be subdir_persist
        res_pwd = session.run("pwd")
        assert res_pwd.exit_code == 0
        assert "subdir_persist" in res_pwd.stdout.replace("\\", "/") or "subdir_persist" in session.cwd.replace("\\", "/")

        # Truncation check
        long_text = "A" * 15000
        truncated = truncate_head_tail(long_text, max_chars=1000)
        assert len(truncated) < 2000
        assert "characters truncated" in truncated

    finally:
        session.close()
