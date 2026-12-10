"""
Browser Tools for Arya.

Exposes Playwright-driven browser automation tools for specialist agents.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from backend.runtime import browser


def browser_open(url: str, headless: Optional[bool] = None) -> Dict[str, Any]:
    """
    Open a URL in a real web browser (visible on desktop by default).

    Args:
        url: The web address to open (e.g. 'https://github.com').
        headless: Whether to run in headless mode. Defaults to False (visible window).
    """
    return browser.browser_open(url, headless=headless)


def browser_navigate(url: str) -> Dict[str, Any]:
    """
    Navigate the currently active browser page to a new URL.

    Args:
        url: The destination address to load.
    """
    return browser.browser_navigate(url)


def browser_click(selector: str, text: Optional[str] = None) -> Dict[str, Any]:
    """
    Click an element on the current page.

    Args:
        selector: CSS selector of the target element (e.g. 'button.submit', '#login').
        text: Optional text to filter matching elements.
    """
    return browser.browser_click(selector, text=text)


def browser_type(selector: str, text: str, clear: bool = True) -> Dict[str, Any]:
    """
    Type text into an input or textarea element on the current page.

    Args:
        selector: CSS selector of the input element.
        text: The text to type into the field.
        clear: Whether to clear existing content before typing (default True).
    """
    return browser.browser_type(selector, text=text, clear=clear)


def browser_get_text(selector: Optional[str] = None, max_chars: int = 15000) -> Dict[str, Any]:
    """
    Extract readable text content from the current page or a specific element.

    Args:
        selector: Optional CSS selector to extract text from a specific section.
        max_chars: Maximum characters to return (default 15000).
    """
    return browser.browser_get_text(selector=selector, max_chars=max_chars)


def browser_screenshot(path: Optional[str] = None, full_page: bool = False) -> Dict[str, Any]:
    """
    Capture a screenshot of the current browser page.

    Args:
        path: Optional file path to save the screenshot image.
        full_page: Whether to capture the entire scrollable page height.
    """
    return browser.browser_screenshot(path=path, full_page=full_page)


def browser_evaluate(expression: str) -> Dict[str, Any]:
    """
    Execute a JavaScript expression in the context of the active browser page.

    Args:
        expression: JavaScript snippet to execute (e.g. 'document.title', 'window.scrollBy(0, 500)').
    """
    return browser.browser_evaluate(expression)


def browser_close() -> Dict[str, Any]:
    """
    Close the active browser window and end the browser session.
    """
    return browser.browser_close()
