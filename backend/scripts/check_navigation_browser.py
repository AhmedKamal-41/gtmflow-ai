"""Keyboard, failed requests, session loss and layout checks on the local demo.

Run alongside check_demo_browser.py against the same disposable services.
"""
from __future__ import annotations

import os
import re

from playwright.sync_api import expect, sync_playwright

from check_demo_browser import BASE


def tab_to(page, target, max_tabs=50):
    target.wait_for()
    for _ in range(max_tabs):
        if target.evaluate("el => el === document.activeElement"):
            expect(target).to_be_focused()
            return
        page.keyboard.press("Tab")
    raise AssertionError(f"Keyboard did not reach {target}")


def width_check(page, label, width):
    offenders = page.evaluate("""() => {
      const max = document.documentElement.clientWidth;
      if (document.documentElement.scrollWidth <= max + 1) return [];
      return Array.from(document.querySelectorAll("body *"))
        .filter(e => e.getBoundingClientRect().right > max + 1)
        .map(e => [e.tagName, e.textContent.slice(0, 40), Math.round(e.getBoundingClientRect().right)])
        .slice(-8);
    }""")
    assert not offenders, (label, width, offenders)


def check(browser, width):
    context = browser.new_context(viewport={"width": width, "height": 820})
    page = context.new_page()
    page.set_default_timeout(14000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def button(label):
        return page.get_by_role("button", name=re.compile(label, re.I)).first

    try:
        page.route("**/api/auth/options", lambda route: route.fulfill(status=503, json={}), times=1)
        page.goto(BASE + "/login")
        retry = button("Try again")
        tab_to(page, retry)
        width_check(page, "login options unavailable", width)
        page.keyboard.press("Enter")
        tab_to(page, button("Try the demo"))
        page.keyboard.press("Enter")
        page.get_by_text("Draft email", exact=True).first.wait_for()
        width_check(page, "today", width)
        if width < 1024:
            tab_to(page, button("Open menu"))
            page.keyboard.press("Enter")
            button("Close menu").wait_for()
            page.keyboard.press("Escape")
            expect(button("Open menu")).to_be_focused()
            page.keyboard.press("Enter")
        tab_to(page, page.get_by_role("link", name="Leads", exact=True).first)
        page.route("**/api/inbox?**", lambda route: route.fulfill(status=503, json={}), times=1)
        page.keyboard.press("Enter")
        retry = button("Retry loading leads")
        tab_to(page, retry)
        page.keyboard.press("Enter")
        row = page.get_by_role("checkbox", name=re.compile("^Select ")).first
        tab_to(page, row)
        page.keyboard.press("Space")
        expect(row).to_be_checked()
        width_check(page, "lead selection", width)
        page.keyboard.press("Space")
        expect(row).not_to_be_checked()
        print(f"PASS {width}px login retry, keyboard demo entry, navigation, list retry, row selection")
        batch_id = page.request.get(BASE + "/api/inbox").json()["items"][0]["batch_id"]
        for path in ("/imports", "/batches/" + batch_id, "/assistant", "/metrics", "/settings", "/seller-profile"):
            page.goto(BASE + path)
            page.wait_for_load_state("networkidle")
            page.get_by_role("heading", level=1).first.wait_for()
            width_check(page, path, width)
            assert not page.get_by_text("Application error", exact=False).count(), path
            assert page.url == BASE + path
        print(f"PASS {width}px imports, batch, assistant, Insights, settings, profile")
        session = page.request.get(BASE + "/api/auth/session").json()
        assert page.request.post(BASE + "/api/auth/logout", headers={"X-CSRF-Token": session["csrf_token"]}).ok
        page.goto(BASE + "/leads")
        button("Try the demo").wait_for()
        assert "/login" in page.url
        assert page.request.get(BASE + "/api/inbox").status == 401
        assert not errors, errors
        print(f"PASS {width}px expired session returns to sign-in and prior records are unavailable")
    except Exception:
        print(page.url, page.locator("body").inner_text()[:650])
        raise
    finally:
        context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"), headless=True)
        for width in map(int, os.getenv("WIDTHS", "360,390,1280").split(",")):
            check(browser, width)
        browser.close()
