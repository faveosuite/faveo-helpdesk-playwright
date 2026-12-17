import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

# How many recent Email-source tickets to inspect; keeps the test fast on big installs.
MAX_TICKETS_TO_CHECK = 25


# ---------------------------------------------------------------- helpers

def _email_source_ids(page: Page):
    """Ids of ticket sources named Email (GET api/source-list, admin only)."""
    response = page.request.get("/api/source-list?search-query=email&limit=50")
    expect(response).to_be_ok()
    sources = response.json().get("data", {}).get("ticketSources", [])
    return [
        s["id"]
        for s in sources
        if str(s.get("name", "")).lower() == "email" or str(s.get("value", "")).lower() == "email"
    ]


def _recent_email_tickets(page: Page, source_ids):
    query = "&".join(f"source-ids[{i}]={sid}" for i, sid in enumerate(source_ids))
    response = page.request.get(
        f"/api/agent/ticket-list?category=all&limit={MAX_TICKETS_TO_CHECK}"
        f"&sort-field=created_at&sort-order=desc&{query}"
    )
    expect(response).to_be_ok()
    return response.json().get("data", {}).get("tickets", [])


def _ticket_details(page: Page, ticket_id):
    response = page.request.get(f"/api/agent/ticket-details/{ticket_id}")
    expect(response).to_be_ok()
    return response.json().get("data", {}).get("ticket", {})


def _requester_id(ticket):
    user = ticket.get("user") or {}
    return user.get("id", ticket.get("user_id"))


def _fetched_email_tickets(page: Page):
    """Email-source tickets that came in by mail fetch (not agent-composed 'Email' conversations)."""
    source_ids = _email_source_ids(page)
    if not source_ids:
        pytest.skip("No ticket source named Email exists on this install")
    tickets = []
    for listed in _recent_email_tickets(page, source_ids):
        details = _ticket_details(page, listed["id"])
        # is_email_ticket marks tickets an agent composed via Compose Email; those are legitimately
        # created by the agent, so they are left out.
        if details and not details.get("is_email_ticket"):
            tickets.append(details)
    if not tickets:
        pytest.skip("No ticket fetched from email is available; send one to a configured mailbox first")
    return tickets


def _logged_in_user(page: Page):
    """The signed-in user (GET api/get-auth-info -> data.user_data)."""
    response = page.request.get("/api/get-auth-info")
    expect(response).to_be_ok()
    user = response.json().get("data", {}).get("user_data") or {}
    assert user.get("id"), "api/get-auth-info returned no signed-in user"
    return user


def _display_name(user):
    return (user.get("first_name") or "").strip() or (user.get("user_name") or "").strip()


def _write_headers(page: Page):
    """Headers for a state-changing web route: Laravel accepts the XSRF-TOKEN cookie echoed back
    as X-XSRF-TOKEN (or, when the cookie is http-only, reads the cookie itself)."""
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = (
                cookie["value"].replace("%3D", "=").replace("%2F", "/").replace("%2B", "+")
            )
    return headers


def _delete_ticket_forever(admin_page: Page, ticket_id):
    """Clean-up: POST api/ticket/delete-forever with ticket-ids."""
    admin_page.goto("/tickets")
    admin_page.request.post(
        "/api/ticket/delete-forever",
        data=json.dumps({"ticket-ids": [ticket_id]}),
        headers=_write_headers(admin_page),
    )


def _expect_activity_created_by(page: Page, ticket_id, name):
    page.goto(f"/thread/{ticket_id}")
    page.get_by_text("Activity", exact=True).first.click()
    created_entry = page.get_by_text(re.compile(r"Ticket has been created by")).first
    expect(created_entry).to_be_visible()
    expect(created_entry).to_contain_text(
        re.compile(r"Ticket has been created by\s+" + re.escape(name), re.IGNORECASE)
    )


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16572)
def test_fetched_email_tickets_have_sender_as_creator(admin_page: Page):
    """Automates 'Ticket created from a fetched email records the sender as Creator'
    (API part): every recent ticket that came in by mail fetch must have creator_id equal
    to its requester. Fails while an agent's id is recorded as creator of such tickets.
    Note: a ticket an agent created by hand with Source set to Email would also be listed;
    run on data where such tickets are not present or review any reported mismatch."""
    tickets = _fetched_email_tickets(admin_page)

    mismatches = [
        (t.get("ticket_number"), t.get("creator_id"), _requester_id(t))
        for t in tickets
        if t.get("creator_id") != _requester_id(t)
    ]
    assert not mismatches, (
        "Email tickets whose creator is not the sender (ticket_number, creator_id, requester_id): "
        f"{mismatches}"
    )


@pytest.mark.issue(16572)
def test_activity_tab_names_sender_as_creator_of_email_ticket(admin_page: Page):
    """Automates 'Ticket created from a fetched email records the sender as Creator'
    (UI part): the Activity tab of the most recent fetched email ticket must say the ticket
    was created by its requester, not by an agent."""
    ticket = _fetched_email_tickets(admin_page)[0]
    requester = ticket.get("user") or {}
    display = _display_name(requester)
    if not display:
        pytest.skip("Requester of the email ticket has no name to look for")

    _expect_activity_created_by(admin_page, ticket["id"], display)


@pytest.mark.issue(16572)
def test_agent_created_ticket_records_agent_as_creator(agent_page: Page, client_page: Page, admin_page: Page):
    """Automates 'Ticket created by an agent from the New Ticket form records the agent as
    Creator (regression)': the agent submits the New Ticket form's endpoint (POST newticket/post)
    for the client, then creator_id must be the agent and user_id the client (ticket-details),
    and the Activity tab must say the agent created it. The ticket is deleted afterwards."""
    client = _logged_in_user(client_page)
    agent_page.goto("/newticket")
    agent = _logged_in_user(agent_page)
    subject = f"Issue 16572 agent creator {uuid.uuid4().hex[:10]}"

    response = agent_page.request.post(
        "/newticket/post",
        data=json.dumps({
            "requester": client["id"],
            "subject": subject,
            "description": f"<p>{subject}</p>",
        }),
        headers=_write_headers(agent_page),
    )
    expect(response).to_be_ok()
    ticket_id = response.json().get("data", {}).get("id")
    assert ticket_id, f"Ticket was not created: {response.text()}"

    try:
        details = _ticket_details(agent_page, ticket_id)
        assert details.get("creator_id") == agent["id"], (
            f"creator_id {details.get('creator_id')} is not the agent {agent['id']}"
        )
        assert _requester_id(details) == client["id"], (
            f"requester {_requester_id(details)} is not the client {client['id']}"
        )
        name = _display_name(agent)
        if name:
            _expect_activity_created_by(agent_page, ticket_id, name)
    finally:
        _delete_ticket_forever(admin_page, ticket_id)


@pytest.mark.issue(16572)
def test_client_panel_ticket_records_client_as_creator(client_page: Page, admin_page: Page):
    """Automates 'Ticket submitted from the client panel records the client as Creator
    (regression)': the client submits the client panel ticket form's endpoint (POST postedform),
    then, as staff, ticket-details must show creator_id == user_id == the client, and the
    Activity tab must say the client created it. The ticket is deleted afterwards.
    A client-panel captcha on the ticket form makes this submission fail; turn it off for the run."""
    client_page.goto("/")
    client = _logged_in_user(client_page)
    subject = f"Issue 16572 client creator {uuid.uuid4().hex[:10]}"

    response = client_page.request.post(
        "/postedform",
        data=json.dumps({"subject": subject, "description": f"<p>{subject}</p>"}),
        headers=_write_headers(client_page),
    )
    expect(response).to_be_ok()
    assert response.json().get("success") is not False, f"Ticket was not created: {response.text()}"

    listed = admin_page.request.get(
        f"/api/agent/ticket-list?category=all&limit=10&search-query={subject.replace(' ', '%20')}"
    )
    expect(listed).to_be_ok()
    matches = [
        t for t in listed.json().get("data", {}).get("tickets", [])
        if t.get("title") == subject or t.get("subject") == subject
    ]
    assert matches, f"Client ticket '{subject}' not found in the agent ticket list"
    ticket_id = matches[0]["id"]

    try:
        details = _ticket_details(admin_page, ticket_id)
        assert _requester_id(details) == client["id"], (
            f"requester {_requester_id(details)} is not the client {client['id']}"
        )
        assert details.get("creator_id") == client["id"], (
            f"creator_id {details.get('creator_id')} is not the client {client['id']}"
        )
        name = _display_name(client)
        if name:
            _expect_activity_created_by(admin_page, ticket_id, name)
    finally:
        _delete_ticket_forever(admin_page, ticket_id)
