"""Exercise private onboarding using a disposable loopback SMTP inbox and Chromium.

Use an isolated local release database and the frontend/worker settings used by
check_demo_browser.py. In addition, set SMTP_HOST=127.0.0.1 SMTP_PORT=18025
SMTP_STARTTLS=false EMAIL_FROM=demo@example.test SELF_SIGNUP_ENABLED=true.
Install playwright and aiosmtpd separately. No outside mailbox is used.
"""
from __future__ import annotations

import os
import re
import secrets
from email import message_from_bytes, policy
from queue import Queue

from aiosmtpd.controller import Controller
from playwright.sync_api import expect, sync_playwright

from check_demo_browser import BASE
from check_navigation_browser import width_check

WIDTH = int(os.getenv("PRIVATE_WIDTH", "1280"))

ADDRESS = "solo-" + secrets.token_hex(6) + "@example.test"


class Inbox:
    def __init__(self):
        self.mail = Queue()

    async def handle_DATA(self, server, session, envelope):
        assert envelope.rcpt_tos == [ADDRESS]
        self.mail.put(message_from_bytes(envelope.content, policy=policy.default))
        return "250 OK"

    def code(self, purpose):
        email = self.mail.get(timeout=8)
        assert purpose in email["Subject"]
        return re.search(r"code is ([0-9]{6})", email.get_content()).group(1)


def onboarding(page, mailbox):
    def click(name):
        page.get_by_role("button", name=name, exact=True).first.click()

    def field(name, value):
        page.get_by_label(name, exact=True).first.fill(value)

    def seller():
        return page.request.get(BASE + "/api/seller-profile/status").json()["active_profile"]

    password, fresh = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    page.goto(BASE + "/login")
    click("Create an account")
    field("Email", ADDRESS)
    field("Password", password)
    click("Create account")
    field("Verification code", mailbox.code("verification"))
    click("Verify and continue")
    click("Set up seller profile")
    assert seller() is None
    assert page.request.get(BASE + "/api/inbox").json()["total"] == 0
    print("PASS verified signup via private SMTP, new workspace is empty")
    fields = {"Company name": "Fictional Tools", "Product or service": "Shift Calendar",
              "Value proposition": "We help medical practices plan staff schedules.",
              "Target customers, in your words": "Practice managers at healthcare companies.",
              "Industries": "Healthcare", "Signature (optional)": "Sam\nFictional Tools"}
    for name, value in fields.items():
        page.get_by_label(re.compile("^" + re.escape(name), re.I)).first.fill(value)
    width_check(page, "seller setup", WIDTH)
    click("Save and activate")
    click("Confirm activation")
    page.wait_for_function("async () => (await (await fetch('/api/seller-profile/status')).json()).state === 'active'")
    active = seller()
    assert active["profile"]["signature"] == fields["Signature (optional)"]
    print("PASS activated customized profile with signature")
    page.goto(BASE + "/")
    if WIDTH < 1024:
        click("Open menu")
    click("Sign out")
    click("Forgot password?")
    field("Email", ADDRESS)
    click("Send reset code")
    field("Reset code", mailbox.code("password reset"))
    field("New password", fresh)
    click("Reset password")
    expect(page.get_by_label("Email or username", exact=True)).to_have_value(ADDRESS)
    assert page.request.post(BASE + "/api/auth/login", data={"username": ADDRESS, "password": password}).status == 401
    field("Password", fresh)
    click("Sign in")
    page.wait_for_url(BASE + "/")
    expect(page.get_by_role("button", name="Import leads", exact=True).first).to_be_visible()
    assert seller()["id"] == active["id"]
    print("PASS SMTP recovery, old password rejected, profile retained")
    return fresh


def lead_entry(page):
    def button(name):
        return page.get_by_role("button", name=name, exact=True).first

    def create(company, email, hold=False):
        page.goto(BASE + "/leads/new")
        page.get_by_label("Company name", exact=False).first.fill(company)
        page.get_by_label("Contact email", exact=True).fill(email)
        page.get_by_label("Industry", exact=True).first.fill("Healthcare")
        if hold:
            page.get_by_label("Contact preference").select_option("do_not_contact")
        width_check(page, "manual entry", WIDTH)
        button("Save lead").click()
        page.get_by_role("link", name="Edit lead", exact=True).wait_for()
        return page.url.rsplit("/", 1)[-1]

    def edit():
        page.get_by_role("link", name="Edit lead", exact=True).click()

    first = create("Example Clinic", "hold@example.test", True)
    expect(page.get_by_text("Outreach blocked.", exact=True)).to_be_visible()
    edit()
    page.get_by_label("Location", exact=True).fill("Queens, NY")
    button("Save changes").click()
    expect(page.get_by_text("Outreach blocked.", exact=True)).to_be_visible()
    edit()
    button("Archive lead").click()
    button("Confirm archive").click()
    page.wait_for_url(BASE + "/leads")
    assert page.request.get(BASE + "/api/leads/" + first).status == 404
    second = create("Another Practice", "HOLD@EXAMPLE.TEST")
    expect(page.get_by_text("Outreach blocked.", exact=True)).to_be_visible()
    edit()
    button("Delete lead").click()
    button("Keep lead").click()
    assert page.request.get(BASE + "/api/leads/" + second).status == 200
    button("Delete lead").click()
    button("Confirm deletion").click()
    page.wait_for_url(BASE + "/leads")
    assert page.request.get(BASE + "/api/leads/" + second).status == 404
    print("PASS manual entry, edit, opt-out after archive, cancel and confirmed deletion")


def csv_import(page):
    page.goto(BASE + "/imports")
    page.get_by_text("Paste CSV", exact=True).first.click()
    text = page.get_by_label("CSV text", exact=False).first
    header = "company_name,contact_email,industry,location,status"
    csv = "\n".join([
        header,
        'New Clinic,sam@example.test,Healthcare,"Queens, NY",',
        'New Clinic,sam@example.test,Healthcare,"Queens, NY",',
        'New Clinic,ana@example.test,Healthcare,NY,Unsubscribed',
        'Listed Clinic,protected@example.test,Healthcare,NY,Do Not Contact',
        'Syntax Clinic,test@example.test,Healthcare,Queens, NY,',
        'Invalid Clinic,broken,Healthcare,NY,',
    ])
    text.fill(csv)
    page.get_by_role("button", name="Preview import").click()
    report = page.get_by_role("button", name="Download error report")
    width_check(page, "CSV results", WIDTH)
    with page.expect_download() as downloaded:
        report.click()
    contents = downloaded.value.path().read_text()
    assert all(str(n) in contents for n in (6, 7)), contents[:300]
    assert page.request.get(BASE + "/api/inbox").json()["total"] == 0
    page.get_by_role("button", name="Import and rank").click()
    expect(page.get_by_text("3 saved out of 6 rows")).to_be_visible()
    expect(page.get_by_text("3 added · 0 merged · 1 skipped · 2 rejected")).to_be_visible()
    inbox = page.request.get(BASE + "/api/inbox").json()
    assert inbox["total"] == 3
    assert sum(row["blocked"] for row in inbox["items"]) == 2
    print("PASS preview, error report, quoted CSV, skip duplicates, separate contacts, opt-outs")


def list_navigation(page):
    from urllib.parse import parse_qs, urlsplit

    login = page.request.get(BASE + "/api/auth/session").json()
    headers = {"X-CSRF-Token": login["csrf_token"]}
    content = "company_name,industry,contact_email\n" + "".join(
        f"River Practice {i:03d},Healthcare,p{i}@example.test\n" for i in range(55)
    )
    uploaded = page.request.post(BASE + "/api/batches/upload", headers=headers, multipart={
        "file": {"name": "practices.csv", "mimeType": "text/csv", "buffer": content.encode()},
        "duplicate_policy": "skip",
    })
    assert uploaded.ok, uploaded.status
    batch_id = uploaded.json()["batch_id"]
    ranked = page.request.post(BASE + f"/api/batches/{batch_id}/fit-score", headers=headers)
    assert ranked.ok, ranked.status
    page.goto(BASE + "/leads?stage=needs_draft&priority=Hot&q=River")
    first = page.get_by_role("checkbox", name="Select River Practice 000").first
    first.check()
    page.get_by_role("button", name="Next", exact=True).first.click()
    last = page.get_by_role("checkbox", name="Select River Practice 054").first
    width_check(page, "paginated search", WIDTH)
    last.check()
    page.get_by_text("River Practice 054", exact=True).first.click()
    page.get_by_role("link", name="Back to results").click()
    expect(last).to_be_checked()
    params = parse_qs(urlsplit(page.url).query)
    for field, value in (("q", "River"), ("stage", "needs_draft"), ("priority", "Hot"), ("page", "2")):
        assert params.get(field) == [value], params
    page.get_by_role("button", name="Previous", exact=True).first.click()
    expect(first).to_be_checked()
    print("PASS search, priority, stage, page and two checked leads survive a details visit")


    # Create enough distinct test batches to push the initial one onto page 2.
    for i in range(25):
        extra = page.request.post(BASE + "/api/batches/upload", headers=headers, multipart={
            "file": {"name": "list.csv", "mimeType": "text/csv", "buffer": f"company_name\nGroup {i}\n".encode()},
            "batch_name": "Monthly list", "duplicate_policy": "skip",
        })
        assert extra.ok, extra.status
    page.goto(BASE + "/imports")
    page.get_by_role("navigation", name="Past imports").get_by_role("button", name="Next").click()
    page.locator(f'a[href="/batches/{batch_id}"]').click()
    page.wait_for_url(BASE + "/batches/" + batch_id)
    print("PASS open the 26th import from history")


def review(page, password):
    def button(tab, name):
        return tab.get_by_role("button", name=name, exact=True).first

    records = page.request.get(BASE + "/api/inbox?q=River%20Practice%20000").json()
    assert records["total"] == 1
    lead_id = records["items"][0]["id"]
    page.goto(BASE + "/leads/" + lead_id)
    page.get_by_role("combobox", name="Tone", exact=True).select_option("direct")
    page.get_by_role("combobox", name="Length", exact=True).select_option("short")
    button(page, "Generate outreach").click()
    button(page, "Edit draft").click()
    body = page.get_by_role("textbox", name="Body", exact=True).first
    width_check(page, "draft editor", WIDTH)
    original = body.input_value()
    assert "Sam\nFictional Tools" in original and "\\n" not in original, repr(original)
    pending = original + "\nMy unsaved text."
    body.fill(pending)
    expect(button(page, "Regenerate draft")).to_be_disabled()
    second = page.context.new_page()
    second.set_default_timeout(12000)
    second.goto(page.url)
    second.get_by_role("combobox", name="Tone", exact=True).select_option("friendly")
    button(second, "Regenerate draft").click()
    expect(button(second, "Edit draft")).to_be_enabled()
    button(page, "Save as new revision").click()
    expect(page.get_by_text("This revision changed", exact=False)).to_be_visible()
    expect(body).to_have_value(pending)
    button(page, "Discard and reload").click()
    expect(body).to_have_count(0)
    second.close()
    print("PASS signed draft, line breaks, editing lock and concurrent revision conflict")
    page.reload()
    button(page, "Edit draft").wait_for()
    flags = page.get_by_role("checkbox", name="I reviewed the quality flags")
    if flags.count():
        flags.check()
    button(page, "Approve outreach").click()
    button(page, "Preview Slack handoff").click()
    expect(page.get_by_role("region", name="Slack preview")).to_contain_text("Simulation only")
    if os.getenv("PUBLIC_APP_URL") == "https://review.example.test":
        target = page.get_by_role("link", name="Open review link").get_attribute("href")
        assert target == "https://review.example.test/leads/" + lead_id
        # Exercise the path with an independent device and empty cookies.
        # The disposable server listens only on loopback.
        device = page.context.browser.new_context(viewport={"width": 390, "height": 844})
        try:
            other = device.new_page()
            other.set_default_timeout(15000)
            local = target.replace("https://review.example.test", BASE)
            other.goto(local)
            other.get_by_label("Email or username", exact=True).fill(ADDRESS)
            other.get_by_label("Password", exact=True).first.fill(password)
            button(other, "Sign in").click()
            other.wait_for_url(local)
            expect(button(other, "Copy body")).to_be_visible()
            expect(other.get_by_role("heading", name="River Practice 000")).to_be_visible()
            width_check(other, "shared review", 390)
        finally:
            device.close()
        print("PASS public HTTPS review path preserved through sign-in on independent mobile context")


def assistant(page):
    records = page.request.get(BASE + "/api/inbox?q=River%20Practice%20000").json()
    page.goto(BASE + "/assistant")
    page.get_by_label("Import", exact=True).select_option(records["items"][0]["batch_id"])
    page.get_by_label("Maximum leads").select_option("1")
    request = page.get_by_role("textbox", name="Which leads are you looking for?")
    find = page.get_by_role("button", name="Find leads", exact=True)
    request.fill("Hot healthcare with an unknown budget")
    find.click()
    expect(page.get_by_text("No drafts were queued.", exact=False)).to_be_visible()
    request.fill("Find Hot healthcare leads")
    find.click()
    expect(page.get_by_text("Priority · Hot")).to_be_visible()
    expect(page.get_by_text("Industry · Healthcare")).to_be_visible()
    page.get_by_role("button", name="Prepare 1 draft", exact=True).click()
    expect(page.get_by_role("link", name="Review drafts", exact=True)).to_be_visible(timeout=30000)
    expect(page.get_by_text("1 generated", exact=False)).to_be_visible()
    width_check(page, "assistant job", WIDTH)
    print("PASS unsupported constraint, Hot healthcare filters and one confirmed background draft")


def main():
    assert os.getenv("SMTP_HOST") == "127.0.0.1" and os.getenv("SMTP_PORT") == "18025"
    inbox = Inbox()
    smtp = Controller(inbox, hostname="127.0.0.1", port=18025)
    smtp.start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"), headless=True)
            context = browser.new_context(viewport={"width": WIDTH, "height": 900})
            page = context.new_page()
            page.set_default_timeout(15000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            try:
                password = onboarding(page, inbox)
                lead_entry(page)
                csv_import(page)
                list_navigation(page)
                review(page, password)
                assistant(page)
                assert not errors, errors
            except Exception:
                print(page.url, page.locator("body").inner_text()[:1100])
                raise
            finally:
                browser.close()
    finally:
        smtp.stop()


if __name__ == "__main__":
    main()
