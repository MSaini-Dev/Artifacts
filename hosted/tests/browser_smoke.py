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
        page.on("request", lambda req: requests.append(req))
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
        page.get_by_role("link", name="Open Chat to select guided recovery").evaluate("(link) => link.click()")
        expect(page.get_by_role("heading", name="What can I help with?")).to_be_visible()
        expect(button("Explore a routing failure")).to_have_count(0)
        expect(button("View project flow")).to_have_count(0)
        composer = page.get_by_role("textbox", name="Message", exact=True)
        # Simulate only the same-origin Vercel function. Railway remains the real local handler.
        prompts = []
        def chat(route):
            prompts.append(route.request.post_data_json["messages"])
            route.fulfill(json={"reply": "A synthetic reply about lunar orbits."})
        page.route(url.rstrip("/") + "/api/chat", chat)
        composer.fill("Explain lunar orbits.")
        composer.press("Enter")
        expect(page.get_by_text("A synthetic reply about lunar orbits.", exact=True)).to_be_visible()
        composer.fill("What about their shape?")
        button("Send message").click()
        expect(page.get_by_text("A synthetic reply about lunar orbits.", exact=True)).to_have_count(2)
        assert [m["role"] for m in prompts[1]] == ["user", "assistant", "user"]
        assert not any("/api/recovery" in req.url for req in requests)
        page.get_by_role("combobox").click()
        page.get_by_role("option", name="Guided recovery").click()
        composer.fill("Start")
        composer.press("Enter")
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
        for width, height in [(1280, 800), (390, 844)]:
            page.set_viewport_size({"width": width, "height": height})
            expect(button("Explore a routing failure")).to_have_count(0)
            expect(button("View project flow")).to_have_count(0)
            expect(button("Flow")).to_be_visible()
            composer = page.get_by_role("textbox", name="Message", exact=True)
            send = button("Send message")
            expect(composer).to_be_in_viewport(ratio=1)
            expect(send).to_be_in_viewport(ratio=1)
            first = len(requests)
            unknown_text = "![unrecognized](https://invalid.example/private-message)"
            composer.fill(unknown_text)
            composer.press("Enter")
            expect(button("Cool down the model")).to_be_visible()
            composer.fill("confirm")
            send.click()
            expect(page.get_by_text("Options: Cool down", exact=False)).to_be_visible()
            composer.fill("  PROVIDER  ")
            send.click()
            expect(button("Confirm preview")).to_be_visible()
            expect(composer).to_be_in_viewport(ratio=1)
            composer.fill("confirm")
            composer.press("Enter")
            expect(page.get_by_text("In this example the router", exact=False)).to_be_visible()
            traffic = requests[first:]
            assert [urlsplit(r.url).path for r in traffic] == [
                "/api/recovery", "/api/recovery/provider", "/api/recovery/provider/confirm"
            ]
            assert all(r.method == "GET" and not r.post_data and not urlsplit(r.url).query for r in traffic)
            button("New chat").click()
        assert not sockets and not errors, (sockets, errors)
        for request in requests:
            target = urlsplit(request.url)
            if target.netloc == urlsplit(url).netloc:
                assert target.path in ["/", "/api/chat"] or target.path.startswith("/assets/"), target.path
            else:
                assert target.path.startswith("/api/recovery") and not target.query, target.path
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) > 2 else None)
