import json
import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

# Wording from lang/en/lang.php and app/TimeTrack/resources/lang/en/lang.php
WORKTIME_ERROR = "Work Time: Required before you can send"
TYPE_PROMPT = "Type a reply to enable Send"

SETTING_KEYS = (
    "additional",
    "require_thread_worktime",
    "show_worktime_type_field",
    "require_worktime_type_field",
)


def _unquote(value):
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


def _xsrf_headers(page):
    token = next((c["value"] for c in page.context.cookies() if c["name"] == "XSRF-TOKEN"), "")
    return {
        "X-XSRF-TOKEN": _unquote(token),
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json",
    }


def _get_settings(admin_page):
    response = admin_page.request.get("/time-track/get-settings", headers={"Accept": "application/json"})
    assert response.ok, response.text()
    body = response.json()
    assert body.get("success") is True
    return body["data"]


def _save_settings(admin_page, values):
    payload = {key: 1 if values.get(key) else 0 for key in SETTING_KEYS}
    response = admin_page.request.post("/time-track", data=payload, headers=_xsrf_headers(admin_page))
    assert response.ok, response.text()
    assert response.json().get("success") is True


def _items(body):
    data = body.get("data", body) if isinstance(body, dict) else body
    if isinstance(data, dict):
        for key in ("data", "tickets"):
            if isinstance(data.get(key), list):
                return data[key]
    return data if isinstance(data, list) else []


def _client_ticket_path(client_page):
    response = client_page.request.get("/api/client/ticket-list", headers={"Accept": "application/json"})
    assert response.ok, response.text()
    for ticket in _items(response.json()):
        if isinstance(ticket, dict) and ticket.get("encrypted_id"):
            return "/check-ticket/" + ticket["encrypted_id"]
    pytest.skip("The client account has no ticket to reply to")


def _agent_ticket_path(agent_page):
    response = agent_page.request.get("/api/agent/ticket-list", headers={"Accept": "application/json"})
    assert response.ok, response.text()
    for ticket in _items(response.json()):
        if isinstance(ticket, dict) and ticket.get("id"):
            return "/thread/" + str(ticket["id"])
    pytest.skip("The agent account has no ticket to open")


def _editor_body(page):
    body = page.frame_locator(".tox-edit-area iframe").first.locator("body")
    expect(body).to_be_visible()
    return body


def _type_reply(page, text):
    _editor_body(page).click()
    page.keyboard.type(text)


@pytest.fixture
def worktime_required(admin_page: Page):
    """Turns on every Time Track setting from the report and restores the previous values afterwards."""
    admin_page.goto("/time-track/settings")
    expect(admin_page.get_by_role("heading", name="Time Track Settings")).to_be_visible()
    original = _get_settings(admin_page)
    _save_settings(admin_page, {key: 1 for key in SETTING_KEYS})
    saved = _get_settings(admin_page)
    assert saved["require_thread_worktime"] and saved["additional"]
    yield
    _save_settings(admin_page, original)


@pytest.mark.issue(16555)
def test_client_reply_not_blocked_by_required_worktime(worktime_required, client_page: Page):
    """Automates: 'End user can reply in the client portal when Work Time is required for replies' (steps 3-4)."""
    client_page.goto(_client_ticket_path(client_page))
    expect(client_page.get_by_text("Leave a reply").first).to_be_visible()
    _type_reply(client_page, "Client reply " + uuid.uuid4().hex[:8])
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    expect(client_page.locator("button.replybox-send-btn")).to_be_enabled()


@pytest.mark.issue(16555)
def test_client_reply_is_posted_with_required_worktime(worktime_required, client_page: Page):
    """Automates: 'End user can reply in the client portal when Work Time is required for replies' (step 5)."""
    client_page.goto(_client_ticket_path(client_page))
    reply_text = "Client reply " + uuid.uuid4().hex
    _type_reply(client_page, reply_text)
    send = client_page.locator("button.replybox-send-btn")
    expect(send).to_be_enabled()
    send.click()
    expect(client_page.get_by_text(reply_text).first).to_be_visible()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)


@pytest.mark.issue(16555)
def test_client_empty_reply_shows_normal_prompt(worktime_required, client_page: Page):
    """Automates: 'Client portal reply with an empty editor keeps Send disabled and shows the normal prompt'."""
    client_page.goto(_client_ticket_path(client_page))
    _editor_body(client_page)
    expect(client_page.locator(".replybox-submit-hint")).to_contain_text(TYPE_PROMPT)
    expect(client_page.locator("button.replybox-send-btn")).to_be_disabled()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)


@pytest.mark.issue(16555)
def test_agent_reply_still_requires_worktime(worktime_required, agent_page: Page):
    """Automates: 'Agent reply still requires Work Time when the setting is Yes (regression)' (steps 1-2)."""
    agent_page.goto(_agent_ticket_path(agent_page))
    _type_reply(agent_page, "Agent draft " + uuid.uuid4().hex[:8])
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_be_visible()
    expect(agent_page.locator("button.replybox-send-btn").first).to_be_disabled()
