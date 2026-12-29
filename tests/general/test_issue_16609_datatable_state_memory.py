import re
import uuid

import pytest
from playwright.sync_api import Page, expect


CANNED_LIST = "/canned/list"
OTHER_PAGE = "/tickets"
PAGER_RE = re.compile(r"^\s*(\d+) - (\d+) of (\d+)\s*$")
CLIENT_PAGER_RE = re.compile(r"^\s*(\d+) - (\d+)\s+of\s+(\d+)\s*$")
LIMIT_SELECT = "#my_canned .VueTables__limit-field select"


# ---------------------------------------------------------------- helpers

def _toolbar(page: Page):
    return page.get_by_role("toolbar", name="Canned Response")


def _pager_text(page: Page):
    return _toolbar(page).get_by_text(PAGER_RE)


def _open_canned_list(page: Page):
    page.goto(CANNED_LIST)
    expect(page.locator("#my_canned")).to_be_visible()


def _pager_numbers(page: Page):
    pager = _pager_text(page)
    expect(pager).to_be_visible()
    match = PAGER_RE.match(pager.inner_text())
    assert match, "pager text not in the expected 'from - to of total' form"
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _total_records(page: Page) -> int:
    return _pager_numbers(page)[2]


def _canned_request(params: dict):
    def predicate(request):
        if "api/canned/list" not in request.url:
            return False
        return all(
            re.search(r"[?&]" + re.escape(key) + "=" + re.escape(str(value)) + r"(&|$)", request.url)
            for key, value in params.items()
        )
    return predicate


def _go_elsewhere(page: Page):
    page.goto(OTHER_PAGE)
    expect(page).to_have_url(re.compile(r"/tickets"))


def _back_to_canned(page: Page):
    page.go_back()
    expect(page).to_have_url(re.compile(r"/canned/list"))
    expect(page.locator("#my_canned")).to_be_visible()


def _leave_and_come_back(page: Page):
    _go_elsewhere(page)
    _back_to_canned(page)


def _axios(page: Page, method: str, url: str, data=None) -> int:
    """Send a request through the app's own axios (it carries the session and CSRF token)."""
    return page.evaluate(
        """async ([method, url, data]) => {
            try { const r = await window.axios({ method, url, data }); return r.status; }
            catch (e) { return e.response ? e.response.status : -1; }
        }""",
        [method, url, data],
    )


def _canned_rows(page: Page, params: dict):
    response = page.request.get("/api/canned/list", params=params)
    assert response.ok, f"api/canned/list answered {response.status}"
    return response.json()["data"]["data"]


def _canned_id_by_title(page: Page, title: str):
    rows = _canned_rows(page, {"search-query": title, "page": 1, "limit": 10,
                               "sort-field": "updated_at", "sort-order": "desc"})
    for row in rows:
        if row.get("title") == title:
            return row["id"]
    return None


def _choose_sort(page: Page, field_label: str, direction_label: str):
    toggle = page.locator("#sort-by-toggle")
    menu = page.locator("#sort-by-menu")
    toggle.click()
    expect(menu).to_be_visible()
    menu.get_by_text(field_label, exact=True).click()
    expect(toggle).to_contain_text(field_label)
    toggle.click()
    expect(menu).to_be_visible()
    menu.get_by_text(direction_label, exact=True).click()


# ------------------------------------------------------------------ tests

@pytest.mark.issue(16609)
def test_page_is_kept_after_browser_back(admin_page: Page):
    """Automates: Data table returns to the same page after leaving the list and pressing the browser Back button."""
    _open_canned_list(admin_page)
    total = _total_records(admin_page)
    if total <= 10:
        pytest.skip("needs more than 10 canned responses to have a second page")

    with admin_page.expect_request(_canned_request({"page": 2})):
        _toolbar(admin_page).get_by_role("button", name="Next").click()
    expect(_pager_text(admin_page)).to_have_text(re.compile(r"^\s*11 - \d+ of " + str(total) + r"\s*$"))

    _go_elsewhere(admin_page)

    with admin_page.expect_request(_canned_request({"page": 2})):
        admin_page.go_back()
    expect(admin_page).to_have_url(re.compile(r"/canned/list"))
    expect(_pager_text(admin_page)).to_have_text(re.compile(r"^\s*11 - "))

    _toolbar(admin_page).get_by_role("button", name="Previous").click()
    expect(_pager_text(admin_page)).to_have_text(re.compile(r"^\s*1 - 10 of " + str(total) + r"\s*$"))


@pytest.mark.issue(16609)
def test_records_per_page_is_kept_after_browser_back(admin_page: Page):
    """Automates: Data table keeps the records-per-page choice after leaving the list and coming back."""
    _open_canned_list(admin_page)
    total = _total_records(admin_page)
    if total <= 10:
        pytest.skip("needs more than 10 canned responses")

    limit_select = admin_page.locator(LIMIT_SELECT)
    expect(limit_select).to_have_value("10")
    expect(admin_page.locator("#my_canned td.canned-name")).to_have_count(10)

    expected_rows = min(25, total)
    try:
        with admin_page.expect_request(_canned_request({"limit": 25})):
            limit_select.select_option("25")
        expect(admin_page.locator("#my_canned td.canned-name")).to_have_count(expected_rows)
        expect(_pager_text(admin_page)).to_have_text(
            re.compile(r"^\s*1 - " + str(expected_rows) + " of " + str(total) + r"\s*$"))

        _go_elsewhere(admin_page)
        with admin_page.expect_request(_canned_request({"limit": 25})):
            admin_page.go_back()
        expect(admin_page).to_have_url(re.compile(r"/canned/list"))
        expect(admin_page.locator(LIMIT_SELECT)).to_have_value("25")
        expect(admin_page.locator("#my_canned td.canned-name")).to_have_count(expected_rows)

        admin_page.reload()
        expect(admin_page.locator(LIMIT_SELECT)).to_have_value("25")
    finally:
        # leave things as found
        _open_canned_list(admin_page)
        if admin_page.locator(LIMIT_SELECT).input_value() != "10":
            admin_page.locator(LIMIT_SELECT).select_option("10")


@pytest.mark.issue(16609)
def test_sort_is_kept_after_browser_back(admin_page: Page):
    """Automates: Data table keeps the sort field and direction after leaving the list and coming back."""
    _open_canned_list(admin_page)
    if _total_records(admin_page) < 2:
        pytest.skip("needs at least 2 canned responses")

    toggle = admin_page.locator("#sort-by-toggle")
    menu = admin_page.locator("#sort-by-menu")
    toggle.click()
    expect(menu).to_be_visible()
    expect(menu.get_by_placeholder("Search fields")).to_be_visible()
    for label in ["Name", "Updated by", "Created on", "Updated At", "Ascending", "Descending"]:
        expect(menu.get_by_text(label, exact=True)).to_be_visible()

    with admin_page.expect_request(_canned_request({"sort-field": "title"})):
        menu.get_by_text("Name", exact=True).click()
    expect(toggle).to_contain_text("Name")

    toggle.click()
    expect(menu).to_be_visible()
    with admin_page.expect_request(_canned_request({"sort-field": "title", "sort-order": "desc"})):
        menu.get_by_text("Descending", exact=True).click()
    expect(toggle).to_contain_text("Name")

    expected_titles = [row["title"].strip() for row in _canned_rows(
        admin_page, {"sort-field": "title", "sort-order": "desc", "page": 1, "limit": 10, "search-query": ""})]
    name_cells = admin_page.locator("#my_canned td.canned-name")
    expect(name_cells).to_have_count(len(expected_titles))
    expect(name_cells).to_have_text(expected_titles)

    _go_elsewhere(admin_page)
    with admin_page.expect_request(_canned_request({"sort-field": "title", "sort-order": "desc"})):
        admin_page.go_back()
    expect(admin_page).to_have_url(re.compile(r"/canned/list"))

    toggle = admin_page.locator("#sort-by-toggle")
    expect(toggle).to_contain_text("Name")
    expect(admin_page.locator("#my_canned td.canned-name")).to_have_text(expected_titles)

    toggle.click()
    menu = admin_page.locator("#sort-by-menu")
    expect(menu.locator(".sort-by-item--active", has_text="Name")).to_be_visible()
    expect(menu.locator(".sort-by-item--active", has_text="Descending")).to_be_visible()


@pytest.mark.issue(16609)
def test_saved_page_falls_back_when_it_no_longer_exists(admin_page: Page):
    """Automates: Saved page falls back safely when it no longer exists."""
    _open_canned_list(admin_page)
    existing = _total_records(admin_page) if _toolbar(admin_page).get_by_text(PAGER_RE).count() else 0

    # bring the total to 10*n + 1 so the last page holds exactly one row, one of ours
    to_create = (1 - existing) % 10 or 10
    if existing + to_create < 11:
        to_create += 10
    prefix = f"zzz-16609-{uuid.uuid4().hex[:8]}"
    titles = [f"{prefix}-{i:02d}" for i in range(to_create)]
    created = []
    try:
        for title in titles:
            status = _axios(admin_page, "post", "api/agent/canned-response",
                            {"title": title, "message": "<p>QA issue 16609</p>"})
            assert status == 200, f"creating canned response {title} answered {status}"
            created.append(title)

        total = existing + to_create
        _open_canned_list(admin_page)
        expect(_pager_text(admin_page)).to_have_text(re.compile(r" of " + str(total) + r"\s*$"))

        # our titles sort last by name, ascending
        _choose_sort(admin_page, "Name", "Ascending")

        next_button = _toolbar(admin_page).get_by_role("button", name="Next")
        for _ in range(total // 10 + 1):
            if not next_button.is_enabled():
                break
            before = _pager_text(admin_page).inner_text()
            next_button.click()
            expect(_pager_text(admin_page)).not_to_have_text(before)
        expect(_pager_text(admin_page)).to_have_text(
            re.compile(r"^\s*" + str(total) + " - " + str(total) + " of " + str(total) + r"\s*$"))
        last_title = max(created)
        expect(admin_page.locator("#my_canned td.canned-name")).to_have_text([last_title])

        last_id = _canned_id_by_title(admin_page, last_title)
        assert last_id is not None
        assert _axios(admin_page, "delete", f"api/canned/delete/{last_id}") == 200
        created.remove(last_title)
        assert _canned_id_by_title(admin_page, last_title) is None

        _leave_and_come_back(admin_page)

        remaining = total - 1
        pager = _pager_text(admin_page)
        expect(pager).to_have_text(re.compile(r" of " + str(remaining) + r"\s*$"))
        first, last, _ = _pager_numbers(admin_page)
        assert 1 <= first <= last <= remaining, f"an empty or impossible page is shown: {first} - {last}"
        expect(admin_page.locator("#my_canned td.canned-name")).to_have_count(last - first + 1)
        if last == remaining:
            expect(_toolbar(admin_page).get_by_role("button", name="Next")).to_be_disabled()
        expect(admin_page.locator("#my_canned .bg-red-50")).to_have_count(0)
    finally:
        for title in created:
            canned_id = _canned_id_by_title(admin_page, title)
            if canned_id is not None:
                _axios(admin_page, "delete", f"api/canned/delete/{canned_id}")


@pytest.mark.issue(16609)
def test_state_is_kept_per_table_and_per_user(admin_page: Page, agent_page: Page):
    """Automates: Saved table state is kept separately for each table and each user (each role in its own browser session)."""
    admin_page.goto("/user/list")
    user_limit = admin_page.locator(".VueTables__limit-field select").first
    expect(user_limit).to_be_visible()
    user_default = user_limit.input_value()

    _open_canned_list(admin_page)
    _total_records(admin_page)
    try:
        with admin_page.expect_request(_canned_request({"limit": 25})):
            admin_page.locator(LIMIT_SELECT).select_option("25")
        expect(admin_page.locator(LIMIT_SELECT)).to_have_value("25")

        admin_page.goto("/user/list")
        expect(admin_page.locator(".VueTables__limit-field select").first).to_have_value(user_default)

        _open_canned_list(agent_page)
        expect(agent_page.locator(LIMIT_SELECT)).to_have_value("10")

        with admin_page.expect_request(_canned_request({"limit": 25})):
            admin_page.go_back()
        expect(admin_page).to_have_url(re.compile(r"/canned/list"))
        expect(admin_page.locator(LIMIT_SELECT)).to_have_value("25")
    finally:
        _open_canned_list(admin_page)
        if admin_page.locator(LIMIT_SELECT).input_value() != "10":
            admin_page.locator(LIMIT_SELECT).select_option("10")


@pytest.mark.issue(16609)
def test_client_my_tickets_page_is_kept_after_back(client_page: Page):
    """Automates: Client panel tables keep their page after Back."""
    client_page.goto("/mytickets")
    pager = client_page.get_by_text(CLIENT_PAGER_RE).first
    expect(pager).to_be_visible()
    match = CLIENT_PAGER_RE.match(pager.inner_text())
    assert match
    total = int(match.group(3))
    if total <= 10:
        pytest.skip("the client needs more than 10 tickets")

    def ticket_list_page_2(request):
        return "api/client/ticket-list" in request.url and re.search(r"[?&]page=2(&|$)", request.url)

    with client_page.expect_request(ticket_list_page_2):
        client_page.get_by_role("button", name="Next").first.click()
    expect(pager).to_have_text(re.compile(r"^\s*11 - "))

    ticket_link = client_page.locator("a[href*='check-ticket/']").first
    expect(ticket_link).to_be_visible()
    ticket_link.click()
    expect(client_page).to_have_url(re.compile(r"/check-ticket/"))

    with client_page.expect_request(ticket_list_page_2):
        client_page.go_back()
    expect(client_page).to_have_url(re.compile(r"/mytickets"))
    expect(client_page.get_by_text(CLIENT_PAGER_RE).first).to_have_text(re.compile(r"^\s*11 - "))


@pytest.mark.issue(16609)
def test_paging_still_works_within_one_visit(admin_page: Page):
    """Automates: Regression: paging, sorting and records per page still work within a single visit (paging and API part)."""
    _open_canned_list(admin_page)
    total = _total_records(admin_page)
    if total <= 10:
        pytest.skip("needs more than 10 canned responses to have a second page")

    toolbar = _toolbar(admin_page)
    expect(toolbar.get_by_role("button", name="Previous")).to_be_disabled()

    toolbar.get_by_role("button", name="Next").click()
    expect(_pager_text(admin_page)).to_have_text(re.compile(r"^\s*11 - "))

    toolbar.get_by_role("button", name="Previous").click()
    expect(_pager_text(admin_page)).to_have_text(re.compile(r"^\s*1 - "))

    response = admin_page.request.get(
        "/api/canned/list?page=2&limit=10&sort-field=title&sort-order=asc"
    )
    assert response.ok, f"api/canned/list answered {response.status}"
    body = response.json()
    assert isinstance(body.get("data", {}).get("data"), list)
    assert len(body["data"]["data"]) == min(10, total - 10)


@pytest.mark.issue(16609)
def test_ticket_list_layout_switch_still_saves(agent_page: Page):
    """Automates: Regression: paging, sorting and records per page still work within a single visit (ticket list view switch part)."""
    settings = agent_page.request.get("/ticket-datatable-settings")
    assert settings.ok, f"ticket-datatable-settings answered {settings.status}"
    original = settings.json()["data"]["view"]
    target = "datatable" if original == "list" else "list"
    labels = {"list": "List view", "datatable": "Table view"}

    def switch_to(view: str):
        layout_button = agent_page.locator("#layout-control").get_by_role("button", name=re.compile(r"List view|Table view"))
        expect(layout_button).to_be_visible()
        layout_button.click()
        menu = agent_page.get_by_role("menu", name="Layout")
        expect(menu).to_be_visible()
        with agent_page.expect_response(
                lambda r: "update-settings/ticket-datatable" in r.url and r.request.method == "POST") as info:
            menu.get_by_role("menuitem", name=labels[view]).click()
        assert info.value.status == 200, f"update-settings/ticket-datatable answered {info.value.status}"
        expect(agent_page.locator("#layout-control")).to_contain_text(labels[view])
        check = agent_page.request.get("/ticket-datatable-settings")
        assert check.ok
        assert check.json()["data"]["view"] == view

    agent_page.goto(OTHER_PAGE)
    expect(agent_page.locator("#tickets-index")).to_be_visible()
    switch_to(target)
    # leave things as found
    switch_to(original)
