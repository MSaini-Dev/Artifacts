"""
Real Browser Runtime for Arya.

Controls a real visible browser using Playwright on the host laptop.
Supports navigation, element interaction (click, type), content extraction,
screenshots, JavaScript execution, and downloads.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional
from uuid import uuid4

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_MS = 30000
SCREENSHOT_DIR = Path("data/screenshots")


class BrowserSession:
    """
    Manages a persistent Playwright browser instance on the host machine.
    """

    _instance: Optional[BrowserSession] = None
    _lock = threading.Lock()

    def __init__(self):
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._headless = os.environ.get("ARYA_BROWSER_HEADLESS", "false").lower() in ("true", "1")
        self._active_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> BrowserSession:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def _ensure_browser(self, headless: Optional[bool] = None) -> Any:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError(
                "Playwright is not installed. Please run 'pip install playwright && playwright install chromium'."
            )

        is_headless = headless if headless is not None else self._headless

        if self._browser is None:
            if self._pw is None:
                self._pw = sync_playwright().start()

            # Attempt launching Chromium, falling back to installed Edge or Chrome
            launch_kwargs = {
                "headless": is_headless,
                "args": ["--start-maximized", "--disable-blink-features=AutomationControlled"],
            }
            try:
                self._browser = self._pw.chromium.launch(**launch_kwargs)
            except Exception as e:
                # If chromium binary is missing, attempt system msedge channel on Windows
                if os.name == "nt":
                    try:
                        self._browser = self._pw.chromium.launch(channel="msedge", **launch_kwargs)
                    except Exception:
                        raise RuntimeError(
                            f"Could not launch browser. Chromium binaries missing and Edge launch failed: {e}. "
                            "Please run 'playwright install chromium' in terminal."
                        )
                else:
                    raise RuntimeError(
                        f"Could not launch browser: {e}. Please run 'playwright install chromium' in terminal."
                    )

            self._context = self._browser.new_context(
                no_viewport=True,
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            )
            self._page = self._context.new_page()

        return self._page

    def open_url(self, url: str, headless: Optional[bool] = None) -> Dict[str, Any]:
        """Open a URL in the browser, launching it if not already open."""
        with self._active_lock:
            try:
                page = self._ensure_browser(headless=headless)
                target_url = url if url.startswith(("http://", "https://", "file://")) else f"https://{url}"
                response = page.goto(target_url, timeout=DEFAULT_TIMEOUT_MS, wait_until="domcontentloaded")
                title = page.title()
                status = response.status if response else 200
                return {
                    "success": True,
                    "url": page.url,
                    "title": title,
                    "status_code": status,
                }
            except Exception as exc:
                logger.exception("Error opening URL %s", url)
                return {"success": False, "error": str(exc)}

    def navigate(self, url: str) -> Dict[str, Any]:
        """Navigate active page to URL."""
        return self.open_url(url)

    def click(self, selector: str, text: Optional[str] = None) -> Dict[str, Any]:
        """Click an element identified by CSS selector or visible text."""
        with self._active_lock:
            try:
                if self._page is None:
                    return {"success": False, "error": "No active browser session. Call browser_open first."}

                if text:
                    self._page.locator(selector).filter(has_text=text).first.click(timeout=DEFAULT_TIMEOUT_MS)
                else:
                    self._page.click(selector, timeout=DEFAULT_TIMEOUT_MS)

                return {
                    "success": True,
                    "clicked": selector,
                    "current_url": self._page.url,
                    "title": self._page.title(),
                }
            except Exception as exc:
                return {"success": False, "error": f"Failed to click '{selector}': {exc}"}

    def type_text(self, selector: str, text: str, clear: bool = True) -> Dict[str, Any]:
        """Type text into an input or textarea element."""
        with self._active_lock:
            try:
                if self._page is None:
                    return {"success": False, "error": "No active browser session. Call browser_open first."}

                locator = self._page.locator(selector).first
                if clear:
                    locator.fill(text, timeout=DEFAULT_TIMEOUT_MS)
                else:
                    locator.type(text, timeout=DEFAULT_TIMEOUT_MS)

                return {"success": True, "selector": selector, "typed_length": len(text)}
            except Exception as exc:
                return {"success": False, "error": f"Failed typing into '{selector}': {exc}"}

    def get_text(self, selector: Optional[str] = None, max_chars: int = 15000) -> Dict[str, Any]:
        """Extract text content from page or specific element."""
        with self._active_lock:
            try:
                if self._page is None:
                    return {"success": False, "error": "No active browser session. Call browser_open first."}

                if selector:
                    text = self._page.locator(selector).first.inner_text(timeout=DEFAULT_TIMEOUT_MS)
                else:
                    text = self._page.inner_text("body", timeout=DEFAULT_TIMEOUT_MS)

                cleaned = " ".join(text.split())
                return {
                    "success": True,
                    "url": self._page.url,
                    "title": self._page.title(),
                    "text": cleaned[:max_chars],
                    "total_chars": len(cleaned),
                }
            except Exception as exc:
                return {"success": False, "error": f"Failed getting text: {exc}"}

    def take_screenshot(self, path: Optional[str] = None, full_page: bool = False) -> Dict[str, Any]:
        """Capture a screenshot of the active browser page."""
        with self._active_lock:
            try:
                if self._page is None:
                    return {"success": False, "error": "No active browser session. Call browser_open first."}

                SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
                target_path = Path(path) if path else (SCREENSHOT_DIR / f"screenshot_{int(time.time())}_{uuid4().hex[:6]}.png")
                self._page.screenshot(path=str(target_path.resolve()), full_page=full_page)

                return {
                    "success": True,
                    "path": str(target_path.resolve()),
                    "url": self._page.url,
                }
            except Exception as exc:
                return {"success": False, "error": f"Failed taking screenshot: {exc}"}

    def evaluate_js(self, expression: str) -> Dict[str, Any]:
        """Evaluate a JavaScript expression in the active page context."""
        with self._active_lock:
            try:
                if self._page is None:
                    return {"success": False, "error": "No active browser session. Call browser_open first."}

                result = self._page.evaluate(expression)
                return {"success": True, "result": result}
            except Exception as exc:
                return {"success": False, "error": f"Failed evaluating JS: {exc}"}

    def close(self) -> Dict[str, Any]:
        """Close the active browser session."""
        with self._active_lock:
            try:
                if self._page:
                    self._page.close()
                    self._page = None
                if self._context:
                    self._context.close()
                    self._context = None
                if self._browser:
                    self._browser.close()
                    self._browser = None
                if self._pw:
                    self._pw.stop()
                    self._pw = None
                return {"success": True, "message": "Browser session closed."}
            except Exception as exc:
                return {"success": False, "error": f"Error closing browser: {exc}"}


# Convenience function wrappers
_session = BrowserSession.get_instance()

def browser_open(url: str, headless: Optional[bool] = None) -> Dict[str, Any]:
    return _session.open_url(url, headless=headless)

def browser_navigate(url: str) -> Dict[str, Any]:
    return _session.navigate(url)

def browser_click(selector: str, text: Optional[str] = None) -> Dict[str, Any]:
    return _session.click(selector, text=text)

def browser_type(selector: str, text: str, clear: bool = True) -> Dict[str, Any]:
    return _session.type_text(selector, text=text, clear=clear)

def browser_get_text(selector: Optional[str] = None, max_chars: int = 15000) -> Dict[str, Any]:
    return _session.get_text(selector=selector, max_chars=max_chars)

def browser_screenshot(path: Optional[str] = None, full_page: bool = False) -> Dict[str, Any]:
    return _session.take_screenshot(path=path, full_page=full_page)

def browser_evaluate(expression: str) -> Dict[str, Any]:
    return _session.evaluate_js(expression)

def browser_close() -> Dict[str, Any]:
    return _session.close()
