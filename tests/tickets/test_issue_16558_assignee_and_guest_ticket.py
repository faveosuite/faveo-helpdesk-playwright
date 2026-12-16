import re

import pytest
from playwright.sync_api import Page, expect


def _ticket_list(agent_page: Page, extra: dict) -> list:
    params = {"category": "all", "limit": "50"}
    params.update(extra)
    resp = agent_page.request.get("/api/agent/ticket-list", params=params)
    assert resp.ok, f"ticket-list failed: {resp.status}"
    body = resp.json().get("data") or {}
    tickets = body.get("tickets") or body.get("data") or []
    return tickets if isinstance(tickets, list) else []


def _details(agent_page: Page, ticket_id) -> dict:
    resp = agent_page.request.get(f"/api/agent/ticket-details/{ticket_id}")
    if not resp.ok:
        return {}
    return (resp.json().get("data") or {}).get("ticket") or {}


def _team_name(ticket: dict) -> str:
    team = ticket.get("assigned_team")
    return team.get("name", "") if isinstance(team, dict) else ""


def _agent_name(ticket: dict) -> str:
    agent = ticket.get("assigned")
    return agent.get("full_name", "") if isinstance(agent, dict) else ""


def _find_ticket(agent_page: Page, with_team: bool):
    extra = {"assigned_agent": "1", "assigned_team": "1" if with_team else "0"}
    for row in _ticket_list(agent_page, extra):
        ticket = _details(agent_page, row.get("id"))
        if not ticket:
            continue
        team, agent = _team_name(ticket), _agent_name(ticket)
        if agent and bool(team) == with_team:
            return row.get("id"), team, agent
    pytest.skip("No suitable ticket (team=%s, agent=yes) visible to the agent" % with_team)


def _guest_ticket_setting(admin_page: Page) -> int:
    resp = admin_page.request.get("/api/admin/get-user-options")
    assert resp.ok, f"get-user-options failed: {resp.status}"
    return int((resp.json().get("data") or {}).get("allow_users_to_create_ticket") or 0)


@pytest.mark.issue(16558)
def test_assigned_to_shows_agent_when_team_and_agent_assigned(agent_page: Page):
    """Automates: Ticket page shows the assigned agent when a ticket is assigned to both a team and an agent."""
    ticket_id, team, agent = _find_ticket(agent_page, with_team=True)
    agent_page.goto(f"/thread/{ticket_id}")
    row = agent_page.locator('[data-testid="ticket-info-assigned-to"]')
    expect(row).to_be_visible()
    expect(row).to_contain_text(agent)


@pytest.mark.issue(16558)
def test_assigned_to_shows_agent_when_only_agent_assigned(agent_page: Page):
    """Automates: Ticket page still shows the agent when a ticket is assigned to an agent only."""
    ticket_id, _team, agent = _find_ticket(agent_page, with_team=False)
    agent_page.goto(f"/thread/{ticket_id}")
    row = agent_page.locator('[data-testid="ticket-info-assigned-to"]')
    expect(row).to_be_visible()
    expect(row).to_contain_text(agent)


@pytest.mark.issue(16558)
def test_login_page_offers_submit_ticket_to_guests(admin_page: Page, page: Page):
    """Automates: Login page offers Submit Ticket to signed-out visitors when unauthenticated ticket creation is allowed."""
    if _guest_ticket_setting(admin_page) != 1:
        pytest.skip("'Allow unauthenticated contacts to create tickets' is not Yes on this instance")
    page.goto("/auth/login")
    expect(page.get_by_text("Create Account").first).to_be_visible()
    expect(page.get_by_role("link", name="Submit Ticket").first).to_be_visible()


@pytest.mark.issue(16558)
def test_guest_can_open_create_ticket_form_when_allowed(admin_page: Page, page: Page):
    """Automates: Login page offers Submit Ticket to guests (step: the ticket form opens without a login redirect)."""
    if _guest_ticket_setting(admin_page) != 1:
        pytest.skip("'Allow unauthenticated contacts to create tickets' is not Yes on this instance")
    page.goto("/create-ticket")
    expect(page).to_have_url(re.compile(r"/create-ticket"))
    expect(page).not_to_have_url(re.compile(r"/auth/login"))


@pytest.mark.issue(16558)
def test_login_page_hides_submit_ticket_when_not_allowed(admin_page: Page, page: Page):
    """Automates: Login page hides Submit Ticket when unauthenticated ticket creation is not allowed."""
    if _guest_ticket_setting(admin_page) != 0:
        pytest.skip("'Allow unauthenticated contacts to create tickets' is Yes on this instance")
    page.goto("/auth/login")
    expect(page.get_by_text("Create Account").first).to_be_visible()
    expect(page.get_by_role("link", name="Submit Ticket")).to_have_count(0)
