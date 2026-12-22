import re

import pytest
from playwright.sync_api import Page, expect


USER_LIST = "/panel/user/list"
ARTICLE_LIST = "/panel/article/list"
INACTIVE_PARAM = re.compile(r"[?&]active=0(?:&|$)")
ACTIVE_PARAM = re.compile(r"[?&]active=1(?:&|$)")
DEPT_PARAM = re.compile(r"dept-ids(?:\[|%5B)0(?:\]|%5D)=\d+")
ORG_PARAM = re.compile(r"org-ids(?:\[|%5B)0(?:\]|%5D)=\d+")
DRAFT_PARAM = re.compile(r"[?&]type=0(?:&|$)")


# ---------------------------------------------------------------- helpers

def _record_requests(page: Page, fragment: str):
    """Collect the URL of every request whose URL contains `fragment`, in order."""
    urls = []
    page.on("request", lambda r: urls.append(r.url) if fragment in r.url else None)
    return urls


def _open_views_panel(page: Page):
    """Open the 'Contact views' panel on All Contacts and make sure the Contacts tab is shown."""
    toggle = page.locator("#btn-toggle-views")
    expect(toggle).to_be_visible()
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    panel = page.locator("#contact-views-panel")
    expect(panel).to_be_visible()
    contacts_tab = panel.get_by_role("tab", name="Contacts")
    if contacts_tab.get_attribute("aria-selected") != "true":
        contacts_tab.click()
    expect(contacts_tab).to_have_attribute("aria-selected", "true")
    return panel


def _view_link(panel, label: str):
    return panel.get_by_role("link", name=label, exact=True)


def _leave_to_organizations(page: Page):
    """Leave All Contacts inside the app (router-link in the views panel) and land on the organizations list."""
    panel = _open_views_panel(page)
    panel.get_by_role("tab", name="Organizations").click()
    panel.get_by_role("link", name="All organizations", exact=True).click()
    expect(page).to_have_url(re.compile(r"/organizations/list"))


def _open_user_filter(page: Page):
    """Open the 'Filters' aside on All Contacts (toolbar button with aria-controls=filter-box)."""
    box = page.locator("#filter-box")
    if not box.is_visible():
        page.locator('button[aria-controls="filter-box"]').click()
    expect(box).to_be_visible()
    return box


def _pick_option(page: Page, box, field_id: str, option_name=None):
    """Open a filter dropdown (vue-select input id = field name) and choose an option; returns its text or None."""
    box.locator(f"#{field_id}").click()
    page.wait_for_load_state("networkidle")
    if option_name:
        option = page.get_by_role("option", name=option_name, exact=True)
    else:
        options = page.get_by_role("option")
        if options.count() == 0:
            page.keyboard.press("Escape")
            return None
        option = options.first
    expect(option).to_be_visible()
    text = option.inner_text().strip()
    option.click()
    page.keyboard.press("Escape")
    return text


def _selected_status(box, label: str):
    return box.locator(".vs__selected", has_text=re.compile(rf"^\s*{label}\s*$"))


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16583)
def test_user_list_keeps_inactive_view_after_going_back(agent_page: Page):
    """Automates test case 1: the 'Inactive users' view on All Contacts survives leaving the list and pressing Back,
    and the list asks the server for inactive contacts again (user-export-data with active=0)."""
    list_requests = _record_requests(agent_page, "user-export-data")
    agent_page.goto(USER_LIST)
    panel = _open_views_panel(agent_page)

    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url and bool(INACTIVE_PARAM.search(r.url))
    ):
        _view_link(panel, "Inactive users").click()
    expect(_view_link(panel, "Inactive users")).to_have_attribute("aria-current", "true")

    _leave_to_organizations(agent_page)

    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/user/list"))

    panel = _open_views_panel(agent_page)
    # Fails today: the page remounts with activeView = 'active' and the filter is lost.
    expect(_view_link(panel, "Inactive users")).to_have_attribute("aria-current", "true")
    expect(_view_link(panel, "Active users")).not_to_have_attribute("aria-current", "true")

    agent_page.wait_for_load_state("networkidle")
    assert list_requests, "All Contacts sent no user-export-data request"
    last = list_requests[-1]
    assert INACTIVE_PARAM.search(last), f"after Back the list asked for {last}, expected active=0 (inactive contacts only)"


@pytest.mark.issue(16583)
def test_user_list_keeps_filter_panel_values_after_going_back(agent_page: Page):
    """Automates test case 2: Departments, Organizations and Status chosen in the Filters panel are still applied
    and still shown after leaving All Contacts and pressing Back."""
    list_requests = _record_requests(agent_page, "user-export-data")
    agent_page.goto(USER_LIST)
    expect(agent_page.locator("#btn-toggle-views")).to_be_visible()

    box = _open_user_filter(agent_page)
    expect(box.get_by_role("button", name="Apply")).to_be_visible()
    expect(box.get_by_role("button", name="Reset")).to_be_visible()

    dept = _pick_option(agent_page, box, "departments")
    org = _pick_option(agent_page, box, "organizations")
    if not dept or not org:
        pytest.skip("needs at least one department and one organization to filter on")
    _pick_option(agent_page, box, "status", "Inactive")

    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url
        and bool(INACTIVE_PARAM.search(r.url))
        and bool(DEPT_PARAM.search(r.url))
        and bool(ORG_PARAM.search(r.url))
    ) as applied:
        box.get_by_role("button", name="Apply").click()
    applied_url = applied.value.url

    _leave_to_organizations(agent_page)
    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/user/list"))
    expect(agent_page.locator("#btn-toggle-views")).to_be_visible()

    agent_page.wait_for_load_state("networkidle")
    last = list_requests[-1]
    assert INACTIVE_PARAM.search(last) and DEPT_PARAM.search(last) and ORG_PARAM.search(last), (
        f"after Back the list asked for {last}, expected the applied filter as in {applied_url}"
    )

    box = _open_user_filter(agent_page)
    expect(box).to_contain_text(dept[:10])
    expect(box).to_contain_text(org[:10])
    expect(_selected_status(box, "Inactive")).to_be_visible()

    # The API answers the remembered filter the same way it answered the original one.
    path = last[last.index("/user-export-data"):]
    again = agent_page.request.get(path)
    assert again.ok, f"{path} answered {again.status}"


@pytest.mark.issue(16583)
def test_user_list_reset_then_back_shows_default(agent_page: Page):
    """Automates test case 3: after Reset, leaving and coming back shows the default list (Active users, Status Active),
    not the filter that was cleared."""
    list_requests = _record_requests(agent_page, "user-export-data")
    agent_page.goto(USER_LIST)
    expect(agent_page.locator("#btn-toggle-views")).to_be_visible()

    box = _open_user_filter(agent_page)
    _pick_option(agent_page, box, "status", "Inactive")
    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url and bool(INACTIVE_PARAM.search(r.url))
    ):
        box.get_by_role("button", name="Apply").click()

    box = _open_user_filter(agent_page)
    reset = box.get_by_role("button", name="Reset")
    expect(reset).to_be_enabled()
    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url and bool(ACTIVE_PARAM.search(r.url))
    ):
        reset.click()

    _leave_to_organizations(agent_page)
    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/user/list"))

    panel = _open_views_panel(agent_page)
    expect(_view_link(panel, "Active users")).to_have_attribute("aria-current", "true")
    expect(_view_link(panel, "Inactive users")).not_to_have_attribute("aria-current", "true")

    agent_page.wait_for_load_state("networkidle")
    last = list_requests[-1]
    assert ACTIVE_PARAM.search(last), f"after Reset and Back the list asked for {last}, expected active=1"
    assert not DEPT_PARAM.search(last) and not ORG_PARAM.search(last)

    box = _open_user_filter(agent_page)
    expect(_selected_status(box, "Active")).to_be_visible()
    expect(box.get_by_text("Inactive", exact=True)).to_have_count(0)


@pytest.mark.issue(16583)
def test_user_list_view_switch_still_filters(agent_page: Page):
    """Automates the surrounding-feature check: switching views on All Contacts still filters the list (active=0 / active=1)."""
    agent_page.goto(USER_LIST)
    panel = _open_views_panel(agent_page)

    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url and bool(INACTIVE_PARAM.search(r.url))
    ) as inactive_request:
        _view_link(panel, "Inactive users").click()
    expect(_view_link(panel, "Inactive users")).to_have_attribute("aria-current", "true")
    assert inactive_request.value.response().ok

    api = agent_page.request.get("/user-export-data?active=0")
    assert api.ok, f"user-export-data?active=0 answered {api.status}"

    # Leave the page as it was found: back to the default view.
    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url and bool(ACTIVE_PARAM.search(r.url))
    ):
        _view_link(panel, "Active users").click()
    expect(_view_link(panel, "Active users")).to_have_attribute("aria-current", "true")


@pytest.mark.issue(16583)
def test_user_list_fresh_visit_shows_default_view(agent_page: Page):
    """Automates test case 4 (first steps): with nothing remembered, All Contacts opens on 'Active users' and asks for active=1."""
    with agent_page.expect_request(
        lambda r: "user-export-data" in r.url and bool(ACTIVE_PARAM.search(r.url))
    ):
        agent_page.goto(USER_LIST)
    panel = _open_views_panel(agent_page)
    expect(_view_link(panel, "Active users")).to_have_attribute("aria-current", "true")
    expect(_view_link(panel, "Inactive users")).not_to_have_attribute("aria-current", "true")


@pytest.mark.issue(16583)
def test_kb_article_list_keeps_filter_after_going_back(admin_page: Page):
    """Automates test case 5 for the knowledge base article list: Type = Draft applied in the Filters panel is
    still applied (get-articles with type=0) and still shown after leaving the list and pressing Back."""
    article_requests = _record_requests(admin_page, "get-articles")
    admin_page.goto(ARTICLE_LIST)
    toggle = admin_page.locator("#article-filter-toggle")
    expect(toggle).to_be_visible()
    toggle.click()
    box = admin_page.locator("#filter-box")
    expect(box).to_be_visible()

    _pick_option(admin_page, box, "type", "Draft")
    with admin_page.expect_request(
        lambda r: "get-articles" in r.url and bool(DRAFT_PARAM.search(r.url))
    ):
        box.get_by_role("button", name="Apply").click()

    # Leave the list inside the app.
    admin_page.get_by_role("link", name="Create Article").click()
    expect(admin_page).to_have_url(re.compile(r"/article/create"))

    admin_page.go_back()
    expect(admin_page).to_have_url(re.compile(r"/article/list"))
    expect(admin_page.locator("#article-filter-toggle")).to_be_visible()

    admin_page.wait_for_load_state("networkidle")
    last = article_requests[-1]
    assert DRAFT_PARAM.search(last), f"after Back the article list asked for {last}, expected type=0 (Draft)"

    if not box.is_visible():
        admin_page.locator("#article-filter-toggle").click()
    expect(box).to_be_visible()
    expect(_selected_status(box, "Draft")).to_be_visible()


@pytest.mark.issue(16583)
def test_ticket_inbox_keeps_page_after_opening_ticket(agent_page: Page):
    """Automates part of test case 6 (regression of PR #16575): the inbox page number survives opening a ticket and pressing Back."""
    agent_page.goto("/panel/tickets?page=2")
    ticket = agent_page.locator('.inbox-pop .ticket-no, a[href*="/panel/thread/"]').first
    expect(ticket).to_be_visible()
    if not re.search(r"[?&]page=2(?:&|$)", agent_page.url):
        pytest.skip("fewer than two pages of tickets for this agent")
    list_url = agent_page.url

    ticket.click()
    expect(agent_page).to_have_url(re.compile(r"/thread/\d+"))

    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/tickets.*[?&]page=2(?:&|$)"))
    assert agent_page.url == list_url, f"Back landed on {agent_page.url}, expected {list_url}"
    expect(agent_page.locator('.inbox-pop .ticket-no, a[href*="/panel/thread/"]').first).to_be_visible()
