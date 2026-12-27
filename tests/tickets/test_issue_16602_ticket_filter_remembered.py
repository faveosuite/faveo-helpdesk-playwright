import uuid

import pytest
from playwright.sync_api import Page, expect

TICKETS_PATH = "/tickets"
LIST_API = "api/agent/ticket-list"
# commonApiFilter.vue gives its v-select :id="api + keyname"; the Priority row uses api 'priorities', key 'priority-ids'
PRIORITY_SELECT = '#filter-aside [id="prioritiespriority-ids"]'


def _wait_for_list(page: Page):
    """Load /tickets and wait for the first ticket-list response."""
    with page.expect_response(lambda r: LIST_API in r.url):
        page.goto(TICKETS_PATH)


def _open_filter_panel(page: Page):
    toggle = page.locator("#btn-toggle-filters")
    expect(toggle).to_be_visible()
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    aside = page.locator("#filter-aside")
    expect(aside).to_be_visible()
    show_all = page.locator("#btn-show-all-filters")
    if show_all.is_visible() and show_all.inner_text().strip() == "Show all filters":
        show_all.click()
    expect(aside.get_by_text("Priority", exact=True).first).to_be_visible()


def _choose_first_priority(page: Page) -> str:
    select = page.locator(PRIORITY_SELECT)
    expect(select).to_be_visible()
    select.locator(".vs__search").click()
    option = page.get_by_role("option").first
    expect(option).to_be_visible()
    name = option.inner_text().strip()
    option.click()
    page.keyboard.press("Escape")
    expect(select.locator(".vs__selected-options")).to_contain_text(name)
    return name


def _apply(page: Page, must_contain: str = None):
    apply = page.locator("#apply-filter")
    expect(apply).to_be_enabled()

    def matches(r):
        if LIST_API not in r.url:
            return False
        return must_contain is None or must_contain in r.url

    with page.expect_response(matches) as info:
        apply.click()
    assert info.value.ok, "ticket-list request after Apply failed"


def _clear_priority(page: Page):
    """Best-effort cleanup: remove the chosen priority and apply, so the next run starts clean."""
    try:
        if page.url.find(TICKETS_PATH) == -1:
            _wait_for_list(page)
        _open_filter_panel(page)
        select = page.locator(PRIORITY_SELECT)
        deselect = select.locator(".vs__deselect")
        while deselect.count() > 0:
            deselect.first.click()
        apply = page.locator("#apply-filter")
        if apply.is_enabled():
            with page.expect_response(lambda r: LIST_API in r.url):
                apply.click()
    except Exception:
        pass


@pytest.mark.issue(16602)
@pytest.mark.parametrize("role_fixture", ["agent_page", "admin_page"])
def test_applied_priority_filter_survives_reload(request, role_fixture):
    """Automates: Applied ticket filter values are still applied after the ticket list page is reloaded."""
    page: Page = request.getfixturevalue(role_fixture)
    _wait_for_list(page)
    _open_filter_panel(page)
    chosen = _choose_first_priority(page)
    try:
        _apply(page, must_contain="priority-ids")

        list_requests = []
        page.on("request", lambda r: list_requests.append(r.url) if LIST_API in r.url else None)
        with page.expect_response(lambda r: LIST_API in r.url):
            page.reload()

        _open_filter_panel(page)
        # Bug: after the reload the Priority field is empty again
        expect(page.locator(PRIORITY_SELECT).locator(".vs__selected-options")).to_contain_text(chosen)
        assert any("priority-ids" in u for u in list_requests), (
            "After reload the ticket list was requested without the applied priority filter"
        )
    finally:
        _clear_priority(page)


@pytest.mark.issue(16602)
def test_applied_priority_filter_survives_leaving_ticket_list(agent_page: Page):
    """Automates: Applied filter values are kept after going to another module and back."""
    page = agent_page
    _wait_for_list(page)
    _open_filter_panel(page)
    chosen = _choose_first_priority(page)
    try:
        _apply(page, must_contain="priority-ids")

        page.goto("/")
        expect(page.locator("#btn-toggle-filters")).to_have_count(0)

        list_requests = []
        page.on("request", lambda r: list_requests.append(r.url) if LIST_API in r.url else None)
        _wait_for_list(page)

        _open_filter_panel(page)
        expect(page.locator(PRIORITY_SELECT).locator(".vs__selected-options")).to_contain_text(chosen)
        assert any("priority-ids" in u for u in list_requests), (
            "Coming back to the ticket list did not re-apply the remembered priority filter"
        )
    finally:
        _clear_priority(page)


@pytest.mark.issue(16602)
def test_cleared_filter_is_not_restored_after_reload(agent_page: Page):
    """Automates: Removing filter values clears what was remembered."""
    page = agent_page
    _wait_for_list(page)
    _open_filter_panel(page)
    _choose_first_priority(page)
    _apply(page, must_contain="priority-ids")

    select = page.locator(PRIORITY_SELECT)
    deselect = select.locator(".vs__deselect")
    while deselect.count() > 0:
        deselect.first.click()
    expect(select.locator(".vs__selected")).to_have_count(0)
    _apply(page)

    list_requests = []
    page.on("request", lambda r: list_requests.append(r.url) if LIST_API in r.url else None)
    with page.expect_response(lambda r: LIST_API in r.url):
        page.reload()

    _open_filter_panel(page)
    expect(page.locator(PRIORITY_SELECT).locator(".vs__selected")).to_have_count(0)
    assert not any("priority-ids" in u for u in list_requests), (
        "A filter the agent cleared came back after reload"
    )


@pytest.mark.issue(16602)
def test_saved_ticket_filters_endpoint_still_answers(agent_page: Page):
    """Automates the API part of: Saving a named ticket filter still works (the list of saved filters loads)."""
    marker = f"qa-16602-{uuid.uuid4().hex[:8]}"
    _wait_for_list(agent_page)
    response = agent_page.request.get("/api/agent/ticket-filters")
    assert response.ok, f"{marker}: GET api/agent/ticket-filters returned {response.status}"
    body = response.json()
    assert body.get("success") is True, f"{marker}: unexpected body {body}"
    expect(agent_page.locator("#btn-toggle-filters")).to_be_visible()
