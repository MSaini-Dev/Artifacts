import os

import pytest
from langchain_core.messages import HumanMessage

from backend.agent.brain_langchain import BrainChatModel
from backend.agent.orchestrator import call_orchestrator
from backend.tools.google_workspace import GoogleReauthorizationRequired, refresh_google_workspace_token


@pytest.mark.integration
def test_live_two_step_agent_profile_drive_task(monkeypatch):
    try:
        refresh_google_workspace_token()
    except GoogleReauthorizationRequired as exc:
        pytest.skip(f"Google Workspace auth unavailable: {exc}")
    except Exception as exc:
        pytest.skip(f"Google Workspace refresh unavailable: {exc}")

    try:
        BrainChatModel(temperature=0.1, max_tokens=64).invoke([
            HumanMessage(content="Reply with OK.")
        ])
    except Exception as exc:
        pytest.skip(f"Live Brain provider unavailable: {exc}")

    monkeypatch.setenv("ARYA_ORCH_VERSION", "v2")
    answer = call_orchestrator(
        "First find the Google Drive folder named Agent_Profile. "
        "Only after the folder is found, list its contents and download "
        "the first file. Return the folder ID and downloaded file name.",
        conversation_id=None,
        verbose=False,
        max_turns=12,
    )

    assert isinstance(answer, str)
    assert "Step" in answer or "step" in answer
    assert "download" in answer.lower()
