import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

CLIENT_TEMPLATE = "ticket_status_changed_alert_client_template"
MAIL_LOG_STATUSES = ["queued", "sent", "accepted"]


def _percent_decode(value: str) -> str:
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


def _json(response):
    assert response.ok, f"{response.url} answered {response.status}"
    return response.json()


def _csrf_headers(page: Page) -> dict:
    headers = {"Accept": "application/json"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = _percent_decode(cookie["value"])
    return headers


def _open_panel(page: Page):
    page.goto("/panel/dashboard")
    expect(page.locator("body")).to_be_visible()


def _active_email_set_id(page: Page):
    for channel in ("mail", "email"):
        data = _json(page.request.get("/notify/api/template-sets", params={"channel": channel, "limit": 100}))
        sets = (data.get("data") or {}).get("data") or []
        active = [s for s in sets if s.get("active") and not s.get("department_id")]
        if active:
            return active[0]["id"]
    pytest.skip("No active email template set found")


def _client_template_id(page: Page, set_id) -> int:
    data = _json(page.request.get("/notify/api/templates", params={"set_id": set_id}))
    for drafts in (data.get("data") or {}).values():
        for draft in drafts:
            if draft.get("template") == CLIENT_TEMPLATE and draft.get("templates"):
                return draft["templates"][0]["id"]
    pytest.skip("Client status-changed template not found in the active set")


def _pick_ticket_and_target_status(page: Page):
    tickets = _json(page.request.get("/api/agent/ticket-list", params={"category": "inbox", "limit": 10})).get("data") or {}
    ticket_rows = tickets.get("tickets") or tickets.get("data") or []
    if not ticket_rows:
        pytest.skip("No ticket available in the inbox")
    ticket = ticket_rows[0]
    current = ticket.get("status")
    current_id = current.get("id") if isinstance(current, dict) else current
    statuses = _json(page.request.get("/api/dependency/statuses")).get("data") or {}
    status_rows = statuses.get("statuses") if isinstance(statuses, dict) else statuses
    candidates = [s for s in (status_rows or []) if s.get("id") != current_id]
    if not candidates:
        pytest.skip("No second status to switch to")
    return ticket, current_id, candidates[0]


def _change_status(page: Page, ticket_id, status_id, comment: str):
    response = page.request.post(
        f"/ticket/change-status/{ticket_id}/{status_id}",
        headers=_csrf_headers(page),
        data={"comment": comment, "as-reply": False, "uniqueKey": uuid.uuid4().hex},
    )
    assert response.ok, f"status change answered {response.status}"


def _find_status_mail_bodies(page: Page, needle: str, deadline_seconds: int = 30):
    categories = _json(page.request.get("/api/log-category-list", params={"limit": 100})).get("data") or {}
    category_ids = [c["id"] for c in (categories.get("data") or [])]
    end = time.monotonic() + deadline_seconds
    while time.monotonic() < end:
        bodies = []
        for category_id in category_ids:
            for status in MAIL_LOG_STATUSES:
                logs = _json(page.request.get("/api/logs/mail", params={
                    "category_id": category_id, "status": status, "search-query": needle, "limit": 50,
                })).get("data") or {}
                for row in logs.get("data") or []:
                    if re.search("status", str(row.get("subject") or ""), re.I):
                        body = _json(page.request.get(f"/api/get-log-mail-body/{row['id']}"))
                        bodies.append((body.get("data") or {}).get("mail_body") or "")
        if bodies:
            return bodies
    return []


@pytest.mark.issue(14401)
def test_requester_status_mail_contains_change_status_comment(admin_page: Page):
    """Automates: Requester's status-change email includes the Change Status comment through {!! $message_content !!}.

    Assumes the fix fills {!! $message_content !!} with the comment entered in the Change Status dialog.
    """
    page = admin_page
    _open_panel(page)
    set_id = _active_email_set_id(page)
    template_id = _client_template_id(page, set_id)
    original = _json(page.request.get(f"/notify/api/get-template/{template_id}"))["data"]
    marker = f"QA14401MARK-{uuid.uuid4().hex[:8]}"
    comment = f"QA14401COMMENT-{uuid.uuid4().hex[:8]}"
    ticket, original_status, target = _pick_ticket_and_target_status(page)
    try:
        update = page.request.patch(
            f"/notify/api/update-template/{template_id}",
            headers=_csrf_headers(page),
            data={"subject": original["subject"], "content": original["content"] + f"<p>{marker}: {{!! $message_content !!}}</p>"},
        )
        assert update.ok, f"template update answered {update.status}"
        _change_status(page, ticket["id"], target["id"], comment)
        bodies = _find_status_mail_bodies(page, marker)
        assert bodies, "No status-changed email with the template marker was logged"
        assert any(comment in body for body in bodies), "The Change Status comment is missing from the status-changed email"
    finally:
        page.request.patch(
            f"/notify/api/update-template/{template_id}",
            headers=_csrf_headers(page),
            data={"subject": original["subject"], "content": original["content"]},
        )
        if original_status:
            _change_status(page, ticket["id"], original_status, "")


@pytest.mark.issue(14401)
def test_status_change_still_sends_status_mail_with_ticket_number(admin_page: Page):
    """Automates: Status change without any template edits still sends the default status-changed emails."""
    page = admin_page
    _open_panel(page)
    ticket, original_status, target = _pick_ticket_and_target_status(page)
    ticket_number = str(ticket.get("ticket_number") or "")
    if not ticket_number:
        pytest.skip("Ticket number not returned by the ticket list")
    try:
        _change_status(page, ticket["id"], target["id"], f"QA14401-regression-{uuid.uuid4().hex[:8]}")
        bodies = _find_status_mail_bodies(page, ticket_number)
        assert bodies, "No status-changed email was logged for the ticket"
        assert any(ticket_number in body for body in bodies)
    finally:
        if original_status:
            _change_status(page, ticket["id"], original_status, "")
