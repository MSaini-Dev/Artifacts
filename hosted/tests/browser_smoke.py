"""Exercise the shared Brain Studio UI against a running hosted build."""

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def main(url, evidence=None):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        page = browser.new_page(viewport={"width": 1280, "height": 800}, color_scheme="light")
        requests, sockets, errors = [], [], []
        page.on("request", lambda req: requests.append(req.url))
        page.on("websocket", lambda ws: sockets.append(ws.url))
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(url)
        expect(page).to_have_title("Brain Studio")
        button = lambda label: page.get_by_role("button", name=label, exact=True)
        expect(page.get_by_role("navigation").get_by_role("button")).to_have_count(6)
        for label, heading in [("Mesh", "Mesh"), ("Tools", "Tools"), ("Database", "Database"),
                               ("Logs", "Execution logs"), ("Flow", "Project flow")]:
            button(label).click()
            expect(page.get_by_role("heading", name=heading, exact=True).first).to_be_visible()
            if label == "Tools":
                expect(button("Create tool")).to_be_disabled()
            if label == "Database":
                expect(button("Add provider")).to_be_disabled()
                page.get_by_role("tab", name="API keys").click()
                expect(button("Add key")).to_be_disabled()
            if label == "Mesh":
                expect(button("Connect to Mesh peer")).to_be_disabled()
        page.get_by_role("link", name="Explore guided recovery in Chat").evaluate("(link) => link.click()")
        expect(page.get_by_role("heading", name="What can I help with?")).to_be_visible()
        button("Explore a routing failure").click()
        expect(button("Cool down the provider")).to_be_visible()
        if evidence:
            page.evaluate("document.fonts.ready")
            page.screenshot(path=evidence)
        button("Cool down the model").click()
        button("Choose another action").click()
        button("Cool down the provider").click()
        expect(button("Confirm preview")).to_be_visible()
        button("Confirm preview").click()
        expect(page.get_by_text("In this example the router", exact=False)).to_be_visible()
        button("New chat").click()
        expect(page.get_by_role("heading", name="What can I help with?")).to_be_visible()
        assert not sockets and not errors, (sockets, errors)
        for request in requests:
            target = urlsplit(request)
            if target.netloc == urlsplit(url).netloc:
                assert target.path == "/" or target.path.startswith("/assets/"), target.path
            else:
                assert target.path.startswith("/api/recovery") and not target.query, target.path
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else None)
