import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect


NOT_ONLY_DEFAULT = re.compile(r"^\s*SUPPORT CENTER\s*$")
PERMISSION_DENIED = "Permission denied, you do not have permission to access the requested page."


def _title_contains(label):
    return re.compile(re.escape(label), re.IGNORECASE)


def _csrf_token(page: Page) -> str:
    return page.locator('meta[name="csrf-token"]').get_attribute("content") or ""


def _get_system_setting(page: Page) -> dict:
    response = page.request.get("/api/admin/get-system-setting")
    assert response.ok, response.text()
    return response.json()["data"]


def _system_payload(data: dict, name: str) -> dict:
    # rules: SystemSettingUpdateRequest (name, time_zone_id, time_format, date_format, max_column, releases)
    time_zone = data.get("system_time_zone") or {}
    date_format = data.get("date_format")
    time_format = data.get("time_format")
    return {
        "name": name,
        "time_zone_id": time_zone.get("id"),
        "date_format": date_format.get("name") if isinstance(date_format, dict) else date_format,
        "time_format": time_format.get("format") if isinstance(time_format, dict) else time_format,
        "max_column": int(data.get("max_column") or 15),
        "releases": data.get("releases") or "official",
        "status": int(data.get("status") or 0),
        "sidebar_count": 1 if data.get("sidebar_count") else 0,
    }


def _update_system_setting(page: Page, payload: dict):
    response = page.request.post(
        "/api/admin/update-system-setting",
        data=json.dumps(payload),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-CSRF-TOKEN": _csrf_token(page),
        },
    )
    assert response.ok, response.text()
    return response


@pytest.mark.issue(16323)
def test_agent_pages_have_their_own_titles(agent_page: Page):
    """Automates: Agent panel pages each show their own browser tab title."""
    agent_page.goto("/panel/dashboard")
    expect(agent_page).to_have_title(_title_contains("Dashboard"))
    expect(agent_page).not_to_have_title(NOT_ONLY_DEFAULT)
    dashboard_title = agent_page.title()

    agent_page.goto("/panel/canned/list")
    expect(agent_page).to_have_title(_title_contains("Canned Response"))
    canned_title = agent_page.title()

    agent_page.goto("/panel/user/list")
    expect(agent_page).to_have_title(_title_contains("All Contacts"))
    contacts_title = agent_page.title()

    assert len({dashboard_title, canned_title, contacts_title}) == 3

    agent_page.reload()
    expect(agent_page).to_have_title(_title_contains("All Contacts"))


@pytest.mark.issue(16323)
def test_admin_pages_have_their_own_titles(admin_page: Page):
    """Automates: Admin panel pages each show their own browser tab title."""
    titles = []
    for path, label in [
        ("/admin/agent/list", "Agents"),
        ("/admin/department/list", "Departments"),
        ("/admin/team/list", "Teams"),
    ]:
        admin_page.goto(path)
        expect(admin_page).to_have_title(_title_contains(label))
        titles.append(admin_page.title())

    assert len(set(titles)) == 3


@pytest.mark.issue(16323)
def test_title_updates_on_in_app_navigation(agent_page: Page):
    """Automates: Tab title updates when moving between pages without a full page load."""
    agent_page.goto("/panel/canned/list")
    expect(agent_page).to_have_title(_title_contains("Canned Response"))

    agent_page.get_by_role("link", name="Dashboard").first.click()
    expect(agent_page).to_have_url(re.compile(r"/panel(/dashboard)?/?$"))
    expect(agent_page).to_have_title(_title_contains("Dashboard"))

    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/panel/canned/list"))
    expect(agent_page).to_have_title(_title_contains("Canned Response"))


@pytest.mark.issue(16323)
def test_create_edit_and_ticket_pages_have_meaningful_titles(admin_page: Page):
    """Automates: Create and edit pages have meaningful titles."""
    admin_page.goto("/admin/agent/list")
    expect(admin_page).to_have_title(_title_contains("Agents"))
    list_title = admin_page.title()

    admin_page.goto("/admin/agent/create")
    expect(admin_page).to_have_title(_title_contains("Create"))
    expect(admin_page).to_have_title(_title_contains("Agent"))
    create_title = admin_page.title()

    users = admin_page.request.get("/api/admin/get-users-list?limit=1")
    assert users.ok, users.text()
    agents = users.json()["data"]["data"]
    if not agents:
        pytest.skip("No agent exists to open an edit page for")
    agent_id = agents[0]["id"]

    admin_page.goto(f"/admin/agent/{agent_id}/edit")
    expect(admin_page).to_have_title(_title_contains("Edit"))
    expect(admin_page).to_have_title(_title_contains("Agent"))
    edit_title = admin_page.title()

    assert len({list_title, create_title, edit_title}) == 3

    tickets = admin_page.request.get("/api/agent/ticket-list?limit=1")
    assert tickets.ok, tickets.text()
    ticket_rows = tickets.json()["data"].get("tickets") or []
    if not ticket_rows:
        pytest.skip("No ticket is visible to open a ticket details page")
    ticket = ticket_rows[0]

    admin_page.goto(f"/panel/thread/{ticket['id']}")
    expect(admin_page).to_have_title(_title_contains(str(ticket["ticket_number"])))


@pytest.mark.issue(16323)
def test_title_matches_page_shown_after_permission_redirect(agent_page: Page):
    """Automates: Role without permission: the title matches the page actually shown."""
    agent_page.goto("/admin/agent/list")
    agent_page.wait_for_load_state("networkidle")
    if re.search(r"/admin/agent/list", agent_page.url):
        pytest.skip("The agent account used here can open the admin agents list")
    expect(agent_page).to_have_url(re.compile(r"error="))
    expect(agent_page.get_by_text(PERMISSION_DENIED).first).to_be_visible()
    expect(agent_page).not_to_have_title(_title_contains("Agents"))

    agent_page.goto("/panel/canned/list")
    agent_page.wait_for_load_state("networkidle")
    if re.search(r"/panel/canned/list", agent_page.url):
        pytest.skip("The agent account used here can open Canned Response")
    expect(agent_page).to_have_url(re.compile(r"/panel/dashboard\?error="))
    expect(agent_page.get_by_text(PERMISSION_DENIED).first).to_be_visible()
    expect(agent_page).to_have_title(_title_contains("Dashboard"))
    expect(agent_page).not_to_have_title(_title_contains("Canned Response"))


@pytest.mark.issue(16323)
def test_system_name_change_keeps_page_title(admin_page: Page):
    """Automates: Page titles cannot be edited and pages before login keep their SEO titles (system name steps)."""
    admin_page.goto("/admin/getsystem")
    original = _get_system_setting(admin_page)
    original_name = original["name"]
    temporary_name = f"QA16323-{uuid.uuid4().hex[:8]}"

    _update_system_setting(admin_page, _system_payload(original, temporary_name))
    try:
        assert _get_system_setting(admin_page)["name"] == temporary_name
        admin_page.goto("/panel/dashboard")
        expect(admin_page).to_have_title(_title_contains("Dashboard"))
    finally:
        admin_page.goto("/admin/getsystem")
        _update_system_setting(admin_page, _system_payload(original, original_name))

    assert _get_system_setting(admin_page)["name"] == original_name


@pytest.mark.issue(16323)
def test_login_page_keeps_seo_meta_title(admin_page: Page, page: Page):
    """Automates: Page titles cannot be edited and pages before login keep their SEO titles (login page step)."""
    response = admin_page.request.get("/api/seo-data?limit=50")
    assert response.ok, response.text()
    rows = response.json()["data"]["data"]
    login_rows = [row for row in rows if row.get("page_name") == "auth-login"]
    assert login_rows, "No SEO entry for the login page"
    meta_title = login_rows[0]["meta_title"]
    assert meta_title

    page.goto("/auth/login")
    expect(page).to_have_title(_title_contains(meta_title))
