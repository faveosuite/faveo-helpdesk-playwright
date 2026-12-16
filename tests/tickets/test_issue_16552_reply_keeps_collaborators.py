import re
import uuid

import pytest
from playwright.sync_api import Page, expect


def _xsrf_headers(page: Page) -> dict:
    """Laravel web routes need the CSRF token; take it from the page meta tag or the XSRF-TOKEN cookie."""
    headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    meta = page.locator('meta[name="csrf-token"]')
    if meta.count() > 0:
        token = meta.first.get_attribute("content")
        if token:
            headers["X-CSRF-TOKEN"] = token
            return headers
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return headers


def _create_email_ticket(page: Page):
    """Compose an email ticket with 2 Cc and 1 Bcc recipients through POST email/send."""
    page.goto("/tickets")
    suffix = uuid.uuid4().hex[:10]
    to_addr = f"qa16552-req-{suffix}@example.com"
    cc_addrs = [f"qa16552-cc1-{suffix}@example.com", f"qa16552-cc2-{suffix}@example.com"]
    bcc_addrs = [f"qa16552-bcc-{suffix}@example.com"]
    response = page.request.post(
        "/email/send",
        headers=_xsrf_headers(page),
        data={
            "to": [to_addr],
            "cc": cc_addrs,
            "bcc": bcc_addrs,
            "subject": f"QA 16552 collaborators {suffix}",
            "description": "Collaborator retention check",
        },
    )
    if not response.ok:
        pytest.skip(f"Could not compose an email ticket (needs an outgoing mailbox): {response.status} {response.text()[:200]}")
    body = response.json()
    data = body.get("data", body)
    ticket_id = data.get("id") if isinstance(data, dict) else None
    if not ticket_id:
        pytest.skip(f"email/send returned no ticket id: {body}")
    return ticket_id, cc_addrs, bcc_addrs


def _ticket_details(page: Page, ticket_id) -> dict:
    response = page.request.get(f"/api/agent/ticket-details/{ticket_id}", headers={"Accept": "application/json"})
    assert response.ok, response.text()[:300]
    return response.json()["data"]["ticket"]


def _emails(users) -> set:
    return {str(u.get("email", "")).lower() for u in (users or [])}


def _trigger(page: Page, key: str):
    # ReplyTopBarButton renders data-test-id="replybox-<key>-trigger"; hidden measuring copies are skipped.
    return page.locator(f'[data-test-id="replybox-{key}-trigger"]:visible').first


@pytest.mark.issue(16552)
def test_ticket_details_lists_cc_and_bcc_collaborators(agent_page: Page):
    """Regression check (first case, step 1): an email ticket composed with Cc/Bcc stores its collaborators."""
    ticket_id, cc_addrs, bcc_addrs = _create_email_ticket(agent_page)
    ticket = _ticket_details(agent_page, ticket_id)
    assert set(cc_addrs) <= _emails(ticket.get("collaborators"))
    assert set(bcc_addrs) <= _emails(ticket.get("bcc_recipients"))


@pytest.mark.issue(16552)
def test_reply_box_shows_existing_cc_and_bcc_counts(agent_page: Page):
    """Automates 'Reply box shows the Cc and Bcc counts for collaborators already on an email ticket'."""
    ticket_id, cc_addrs, bcc_addrs = _create_email_ticket(agent_page)
    agent_page.goto(f"/thread/{ticket_id}")

    to_button = _trigger(agent_page, "to")
    expect(to_button).to_be_visible(timeout=30000)
    expect(to_button.locator(".rtb-pill")).to_have_text("1")

    expect(_trigger(agent_page, "cc").locator(".rtb-pill")).to_have_text(str(len(cc_addrs)))
    expect(_trigger(agent_page, "bcc").locator(".rtb-pill")).to_have_text(str(len(bcc_addrs)))


@pytest.mark.issue(16552)
def test_agent_reply_keeps_existing_collaborators(agent_page: Page):
    """Automates 'Agent reply without touching Cc/Bcc keeps the ticket's existing collaborators'."""
    ticket_id, cc_addrs, bcc_addrs = _create_email_ticket(agent_page)
    agent_page.goto(f"/thread/{ticket_id}")

    expect(_trigger(agent_page, "to")).to_be_visible(timeout=30000)
    editor = agent_page.frame_locator("iframe[id^='mini_tinymce_editor_ticket_thread_reply']").locator("body")
    expect(editor).to_be_visible(timeout=30000)
    editor.click()
    editor.type(f"QA 16552 reply {uuid.uuid4().hex[:6]}")

    send = agent_page.get_by_role("button", name="Send", exact=True)
    expect(send).to_be_enabled()
    send.click()
    expect(agent_page.get_by_text("Successfully replied")).to_be_visible(timeout=30000)

    ticket = _ticket_details(agent_page, ticket_id)
    assert set(cc_addrs) <= _emails(ticket.get("collaborators")), "Cc collaborators were removed by a plain reply"
    assert set(bcc_addrs) <= _emails(ticket.get("bcc_recipients")), "Bcc recipients were removed by a plain reply"
