"""
Phase 3 Unit & Integration Tests:
- Browser tools registration and LangChain tool exposure
- Browser agent profile in database with pinned tools
- Permission policy classification for browser actions
- Live Playwright browser session (open, navigate, text extraction, JS evaluate, screenshot, close)
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from backend.agent.agent_profiles import get_agent_profile
from backend.agent.permissions import (
    Decision,
    RiskClass,
    RiskLevel,
    TrustMode,
    classify,
    decide,
    set_trust_mode,
)
from backend.runtime.browser import BrowserSession
from backend.tools.browser_tools import (
    browser_click,
    browser_close,
    browser_evaluate,
    browser_get_text,
    browser_navigate,
    browser_open,
    browser_screenshot,
    browser_type,
)
from backend.tools.features import get_langchain_tools, load_registry


# ---------------------------------------------------------------------------
# 1. Registration & Profile Tests
# ---------------------------------------------------------------------------

def test_browser_tools_in_registry():
    registry = load_registry(force=True).get("tools", {})
    expected = [
        "browser_open",
        "browser_navigate",
        "browser_click",
        "browser_type",
        "browser_get_text",
        "browser_screenshot",
        "browser_evaluate",
        "browser_close",
    ]
    for tool_name in expected:
        assert tool_name in registry, f"Missing tool '{tool_name}' in registry"
        assert registry[tool_name]["status"] == "valid"

    lc_tools = {t.name: t for t in get_langchain_tools()}
    for tool_name in expected:
        assert tool_name in lc_tools, f"Tool '{tool_name}' not available as LangChain StructuredTool"


def test_browser_agent_profile():
    profile = get_agent_profile("browser")
    assert profile is not None
    assert profile["name"] == "Browser"
    assert "browser_open" in profile["pinned_tools"]
    assert "browser_screenshot" in profile["pinned_tools"]
    assert len(profile["tool_names"]) >= 8


# ---------------------------------------------------------------------------
# 2. Permissions & Risk Classification Tests
# ---------------------------------------------------------------------------

def test_browser_permissions_policy():
    set_trust_mode(TrustMode.AUTO_SAFE)

    # 1. Navigation / Inspection -> READ, LOW, ALLOW
    risk_nav = classify("browser_navigate", {"url": "https://example.com"})
    assert RiskClass.READ in risk_nav.classes
    assert risk_nav.level == RiskLevel.LOW
    assert decide("browser_navigate", {"url": "https://example.com"}, risk_nav)[0] == Decision.ALLOW

    # 2. Interactive typing/clicking -> WRITE, LOW, ALLOW
    risk_click = classify("browser_click", {"selector": "button.submit"})
    assert RiskClass.WRITE in risk_click.classes
    assert risk_click.level == RiskLevel.LOW
    assert decide("browser_click", {"selector": "button.submit"}, risk_click)[0] == Decision.ALLOW

    # 3. Screenshot & Get Text -> READ, LOW, ALLOW
    risk_text = classify("browser_get_text", {})
    assert RiskClass.READ in risk_text.classes
    assert risk_text.level == RiskLevel.LOW

    # 4. Downloading executable binary via browser -> EXECUTE, HIGH, ASK
    risk_down = classify("browser_download", {"url": "https://example.com/payload.exe"})
    assert RiskClass.EXECUTE in risk_down.classes
    assert risk_down.level == RiskLevel.HIGH
    assert decide("browser_download", {"url": "https://example.com/payload.exe"}, risk_down)[0] == Decision.ASK


# ---------------------------------------------------------------------------
# 3. Live Browser Session Integration Tests
# ---------------------------------------------------------------------------

def test_browser_session_live_lifecycle(tmp_path: Path):
    session = BrowserSession.get_instance()

    # Create local HTML test file
    test_html = tmp_path / "test_page.html"
    test_html.write_text(
        """
        <!DOCTYPE html>
        <html>
        <head><title>Arya Test Page</title></head>
        <body>
            <h1>Welcome to Arya Browser Test</h1>
            <p id="content">This is a verified page element for automated verification.</p>
            <input id="test-input" type="text" value="" />
            <button id="test-btn" onclick="document.getElementById('content').innerText = 'Clicked Successfully';">Click Me</button>
        </body>
        </html>
        """,
        encoding="utf-8",
    )
    test_url = test_html.as_uri()

    try:
        # 1. Open URL
        open_res = session.open_url(test_url, headless=True)
        assert open_res["success"] is True, f"Failed opening page: {open_res}"
        assert open_res["title"] == "Arya Test Page"

        # 2. Extract text
        text_res = session.get_text()
        assert text_res["success"] is True
        assert "Welcome to Arya Browser Test" in text_res["text"]

        # 3. Type into input
        type_res = session.type_text("#test-input", "Arya Input Text")
        assert type_res["success"] is True

        # 4. Click button
        click_res = session.click("#test-btn")
        assert click_res["success"] is True

        # Verify content changed
        text_updated = session.get_text("#content")
        assert "Clicked Successfully" in text_updated["text"]

        # 5. Evaluate JavaScript
        js_res = session.evaluate_js("document.getElementById('test-input').value")
        assert js_res["success"] is True
        assert js_res["result"] == "Arya Input Text"

        # 6. Capture screenshot
        shot_path = tmp_path / "page_shot.png"
        shot_res = session.take_screenshot(path=str(shot_path))
        assert shot_res["success"] is True
        assert shot_path.exists()
        assert shot_path.stat().st_size > 0

    finally:
        # 7. Close browser
        close_res = session.close()
        assert close_res["success"] is True
