"""Browser acceptance check for an isolated local deployment with demo access.

Install Playwright separately and set CHROMIUM_PATH or install its Chromium.
Start the API, worker and built frontend using the release test configuration.
Only test a disposable local instance. No guest content leaves the demo.
"""
from __future__ import annotations

import os
import re
import time

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:13000"


def run(page, width):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(8000)

    def button(label):
        return page.get_by_role("button", name=re.compile(label, re.I)).first

    def check_width(label):
        if page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 1"):
            offenders = page.locator("body *").evaluate_all("""elements => elements
                .filter(e => e.getBoundingClientRect().right > window.innerWidth + 1)
                .map(e => [e.tagName, e.className, Math.round(e.getBoundingClientRect().right)])
                .slice(-8)""")
            raise AssertionError((label, width, offenders))

    page.goto(BASE + "/login")
    button("try the demo").wait_for()
    check_width("login")
    started = time.monotonic()
    button("try the demo").click()
    page.get_by_text("Draft email", exact=True).first.wait_for()
    check_width("Today")
    page.get_by_text("Draft email", exact=True).first.click()
    button("Edit draft").click()
    body = page.get_by_role("textbox", name="Body", exact=True).first
    body.fill(body.input_value() + "\n\nThanks for your time.")
    button("Save as new revision").click()
    expect(body).to_have_count(0)
    flags = page.get_by_role("checkbox", name="I reviewed the quality flags")
    if flags.count():
        flags.check()
    button("Approve outreach").click()
    button("Copy body").click()
    assert "Thanks for your time." in page.evaluate("navigator.clipboard.readText()")
    with page.expect_download() as saved:
        page.get_by_text("Export draft", exact=True).click()
    assert "Thanks for your time." in saved.value.path().read_text()
    check_width("lead")
    button("Preview Slack handoff").click()
    preview = page.get_by_role("region", name="Slack preview")
    expect(preview).to_contain_text("Simulation only")
    expect(preview).to_contain_text("Workspace")
    expect(preview).to_contain_text("Channel")
    check_width("Slack preview")
    button("Simulate Slack handoff").click()
    expect(page.get_by_text(re.compile("Slack handoff simulated", re.I)).first).to_be_visible()
    check_width("handoff history")
    elapsed = time.monotonic() - started
    assert elapsed < 120
    print(f"PASS {width}px guest edit, approval, copy, export, simulated handoff in {elapsed:.1f}s")
    counts = page.request.get(BASE + "/api/inbox").json()["counts"]
    assert counts["all"] == 10 and counts["simulated"] == 1 and counts["sent"] == 0
    button("Preview Slack handoff").click()
    button("Simulate Slack handoff").click()
    expect(page.get_by_text("Already simulated.", exact=False).first).to_be_visible()
    metrics = page.request.get(BASE + "/api/metrics/dashboard").json()
    assert metrics["real_messages_delivered"] == 0
    totals = metrics["lead_counts"]
    assert totals["contacted"] == 0 and totals["drafted"] == 2 and totals["simulated"] == 1
    print("PASS replay protection, separate simulated count, two unique drafted leads and zero contacts")
    if width == 1280:
        button("Set reminder").click()
        later = page.evaluate("""() => {
            const d = new Date(Date.now() + 3600000);
            return new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0, 16);
        }""")
        page.get_by_label("Reminder date and time").fill(later)
        button("Save reminder").click()
        button("Clear reminder").click()
        for action in ("contacted", "replied", "converted"):
            with page.expect_response(lambda res: res.url.endswith("/activity") and res.request.method == "POST") as result:
                button("Mark " + action).click()
            assert result.value.ok, result.value.status
        totals = page.request.get(BASE + "/api/metrics/dashboard").json()["lead_counts"]
        assert all(totals[key] == 1 for key in ("contacted", "replied", "converted"))
        assert totals["reply_rate"] == 100
        print("PASS manual follow-up, reply rate and reminders")
    page.goto(BASE + "/leads")
    page.get_by_role("checkbox", name=re.compile("^Select ")).first.check()
    page.wait_for_function("() => !!sessionStorage.getItem('gtmflow:lead-selection')")
    check_width("lead search")
    page.on("dialog", lambda dialog: dialog.accept())
    if not button("Reset demo").is_visible():
        button("open (menu|navigation)").click()
    button("Reset demo").click()
    with page.expect_response("**/api/demo/reset") as response:
        button("Confirm reset").click()
    assert response.value.ok, response.value.status
    page.get_by_text("Draft email", exact=True).first.wait_for()
    inbox = page.request.get(BASE + "/api/inbox").json()
    assert inbox["total"] == len({item["company_name"] for item in inbox["items"]}) == 10
    assert not page.evaluate("sessionStorage.getItem('gtmflow:lead-selection')")
    assert not errors, errors
    print("PASS reset to ten distinct leads, no page errors")


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"), headless=True)
        for width in map(int, os.getenv("WIDTHS", "1280,390,360").split(",")):
            context = browser.new_context(viewport={"width": width, "height": 900},
                                          permissions=["clipboard-read", "clipboard-write"])
            page = context.new_page()
            try:
                run(page, width)
            except Exception:
                print(page.url, page.locator("body").inner_text()[:3600])
                raise
            finally:
                context.close()
        browser.close()
