import json
import uuid

import pytest
from playwright.sync_api import Page, expect


def _find_list(payload):
    """Return the first list of dicts carrying an 'id' found in a JSON payload."""
    if isinstance(payload, list):
        if payload and isinstance(payload[0], dict) and "id" in payload[0]:
            return payload
        for item in payload:
            found = _find_list(item)
            if found:
                return found
        return []
    if isinstance(payload, dict):
        for key in ("tickets", "users", "data"):
            if key in payload:
                found = _find_list(payload[key])
                if found:
                    return found
        for value in payload.values():
            found = _find_list(value)
            if found:
                return found
    return []


def _xsrf_headers(page: Page):
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = cookie["value"].replace("%3D", "=").replace("%2B", "+").replace("%2F", "/")
            return {"X-XSRF-TOKEN": token, "Accept": "application/json", "Content-Type": "application/json"}
    return {"Accept": "application/json", "Content-Type": "application/json"}


def _ticket_details(page: Page, ticket_id):
    res = page.request.get(f"/api/agent/ticket-details/{ticket_id}")
    assert res.ok, res.text()
    return res.json()["data"]["ticket"]


def _ticket_with_collaborator(page: Page):
    """Pick an open ticket and make sure it has at least one collaborator; return (id, collaborator ids)."""
    page.goto("/tickets")
    res = page.request.get("/api/agent/ticket-list")
    assert res.ok, res.text()
    tickets = _find_list(res.json())
    if not tickets:
        pytest.skip("No ticket available to test on")
    ticket_id = tickets[0]["id"]
    ticket = _ticket_details(page, ticket_id)
    requester_id = (ticket.get("user") or {}).get("id")

    if not ticket.get("collaborators"):
        users_res = page.request.get("/api/dependency/users?meta=true")
        assert users_res.ok, users_res.text()
        candidates = [u for u in _find_list(users_res.json()) if u.get("id") != requester_id]
        if not candidates:
            pytest.skip("No user available to add as collaborator")
        add = page.request.post(
            "/api/ticket/collaborators",
            data=json.dumps({"collaborator-ids": [candidates[0]["id"]], "ticket-id": ticket_id}),
            headers=_xsrf_headers(page),
        )
        assert add.ok, add.text()
        ticket = _ticket_details(page, ticket_id)

    collaborator_ids = sorted(c["id"] for c in ticket.get("collaborators") or [])
    assert collaborator_ids, "Ticket should have at least one collaborator before the check"
    return ticket_id, collaborator_ids


@pytest.mark.issue(16552)
def test_reply_editor_cc_count_shows_existing_collaborators(agent_page: Page):
    """Automates: Reply editor CC count matches the ticket's existing collaborators."""
    ticket_id, collaborator_ids = _ticket_with_collaborator(agent_page)

    agent_page.goto(f"/thread/{ticket_id}")
    cc_button = agent_page.locator('[data-test-id="replybox-cc-trigger"]').first
    expect(cc_button).to_be_visible()
    expect(cc_button.locator(".rtb-pill, .rtb-badge")).to_have_text(str(len(collaborator_ids)))


@pytest.mark.issue(16552)
def test_agent_reply_keeps_existing_collaborators(agent_page: Page):
    """Automates: Agent reply without touching CC keeps the collaborators (collaborator list part)."""
    ticket_id, collaborator_ids = _ticket_with_collaborator(agent_page)

    agent_page.goto(f"/thread/{ticket_id}")
    editor_body = agent_page.frame_locator(".replybox-tinymce iframe").first.locator("body")
    expect(editor_body).to_be_visible()
    message = f"QA 16552 collaborator check {uuid.uuid4().hex[:8]}"
    editor_body.click()
    editor_body.type(message)

    with agent_page.expect_response(lambda r: f"/api/thread/reply/{ticket_id}" in r.url and r.request.method == "POST") as reply_info:
        agent_page.get_by_role("button", name="Send", exact=True).first.click()
    assert reply_info.value.ok, reply_info.value.text()

    expect(agent_page.get_by_text(message).first).to_be_visible()

    after = _ticket_details(agent_page, ticket_id)
    after_ids = sorted(c["id"] for c in after.get("collaborators") or [])
    assert after_ids == collaborator_ids, (
        f"Collaborators changed after a plain agent reply: before {collaborator_ids}, after {after_ids}"
    )
