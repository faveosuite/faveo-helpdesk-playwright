import re
import pytest
from playwright.sync_api import Page, expect


def _first_ticket(page: Page, assigned_agent: int, assigned_team: int):
    """Return the first ticket from the agent ticket list matching the assignment filters, or None."""
    resp = page.request.get(
        "/api/agent/ticket-list",
        params={
            "category": "all",
            "assigned_agent": str(assigned_agent),
            "assigned_team": str(assigned_team),
            "limit": "10",
        },
    )
    assert resp.ok, f"ticket-list failed: {resp.status}"
    tickets = (resp.json().get("data") or {}).get("tickets") or []
    for ticket in tickets:
        agent = ticket.get("assigned") or {}
        team = ticket.get("assigned_team")
        has_team = isinstance(team, dict) and bool(team.get("name"))
        has_agent = isinstance(agent, dict) and bool(agent.get("full_name"))
        if has_team == bool(assigned_team) and has_agent == bool(assigned_agent):
            return ticket
    return None


def _assigned_to_row(page: Page):
    return page.locator('[data-testid="ticket-info-assigned-to"]')


@pytest.mark.issue(16558)
def test_ticket_page_shows_agent_when_team_and_agent_assigned(agent_page: Page):
    """Automates: Ticket page shows the assigned agent when a ticket is assigned to both a team and an agent."""
    ticket = _first_ticket(agent_page, assigned_agent=1, assigned_team=1)
    if ticket is None:
        pytest.skip("No ticket assigned to both a team and an agent is visible to this agent")
    agent_name = ticket["assigned"]["full_name"]
    team_name = ticket["assigned_team"]["name"]

    agent_page.goto(f"/panel/thread/{ticket['id']}")
    row = _assigned_to_row(agent_page)
    expect(row).to_be_visible()
    expect(row).to_contain_text(team_name)
    expect(row).to_contain_text(agent_name)


@pytest.mark.issue(16558)
def test_ticket_page_shows_agent_when_only_agent_assigned(agent_page: Page):
    """Automates: Ticket page still shows the agent when a ticket is assigned to an agent only."""
    ticket = _first_ticket(agent_page, assigned_agent=1, assigned_team=0)
    if ticket is None:
        pytest.skip("No ticket assigned to an agent without a team is visible to this agent")
    agent_name = ticket["assigned"]["full_name"]

    agent_page.goto(f"/panel/thread/{ticket['id']}")
    row = _assigned_to_row(agent_page)
    expect(row).to_be_visible()
    expect(row).to_contain_text(agent_name)


@pytest.mark.issue(16558)
def test_ticket_page_shows_unassigned_without_team_or_agent(agent_page: Page):
    """Automates: Ticket with no team and no agent shows Unassigned."""
    ticket = _first_ticket(agent_page, assigned_agent=0, assigned_team=0)
    if ticket is None:
        pytest.skip("No unassigned ticket is visible to this agent")

    agent_page.goto(f"/panel/thread/{ticket['id']}")
    row = _assigned_to_row(agent_page)
    expect(row).to_be_visible()
    expect(row).to_contain_text("Unassigned")


@pytest.mark.issue(16558)
def test_login_page_offers_submit_ticket_when_guests_may_create(page: Page):
    """Automates: Login page offers Submit Ticket to signed-out visitors when unauthenticated ticket creation is allowed."""
    page.goto("/")
    submit_link = page.locator("#client_create_ticket")
    expect(page.locator("#client_header_home_link")).to_be_visible()
    if submit_link.count() == 0:
        pytest.skip("Unauthenticated ticket creation is not enabled on this instance")

    page.goto("/auth/login")
    expect(page.get_by_text("Welcome back!")).to_be_visible()
    guest_entry = page.get_by_role("link", name=re.compile(r"^(Home|Submit Ticket)$"))
    expect(guest_entry.first).to_be_visible()


@pytest.mark.issue(16558)
def test_signed_in_contact_can_open_ticket_form(client_page: Page):
    """Automates: Signed-in contact can still open the ticket form from the client panel."""
    client_page.goto("/")
    submit_link = client_page.locator("#client_create_ticket")
    if submit_link.count() == 0:
        pytest.skip("This contact's role cannot create tickets in the client panel")
    expect(submit_link).to_be_visible()
    submit_link.click()
    expect(client_page).to_have_url(re.compile(r"/create-ticket"))
    expect(client_page.get_by_role("heading", name="Submit Ticket").first).to_be_visible()
