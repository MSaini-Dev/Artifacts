"""Run against the built site: python hosted/tests/browser_smoke.py FRONTEND_URL."""

import os
import sys

from playwright.sync_api import expect, sync_playwright


def main(url):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page()
        page.goto(url)
        for activity in ("Plan a focus session", "Review recent work"):
            page.get_by_role("button", name=activity).click()
            page.get_by_role("button", name="10 minutes").click()
            page.get_by_role("button", name="Back").click()
            page.get_by_role("button", name="25 minutes").click()
            expect(page.get_by_role("heading", name="Show this plan?")).to_be_visible()
            page.get_by_role("button", name="Show my plan").click()
            expect(page.get_by_role("heading", name="Your session plan")).to_be_visible()
            expect(page.get_by_role("listitem")).to_have_count(3)
            page.get_by_role("button", name="Start again").click()
        expect(page.get_by_role("heading", name="What would you like to do?")).to_be_visible()
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1])
