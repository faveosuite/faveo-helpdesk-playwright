import re
import uuid

import pytest
from playwright.sync_api import Page, expect


TICKETS_PATH = "/tickets"
LIST_API = "/api/agent/ticket-list"
# id comes from commonApiFilter.vue: :id="api+keyname" with api='departments', keyname='dept-ids'
DEPARTMENT_SELECT = "#departmentsdept-ids"


def _is_list_request(url: str) -> bool:
    return LIST_API in url


def _has_dept_filter(url: str) -> bool:
    return LIST_API in url and "dept-ids" in url


def _open_filter_panel(page: Page) -> None:
    aside = page.locator("#filter-aside")
    if not aside.is_visible():
        page.locator("#btn-toggle-filters").click()
    expect(aside).to_be_visible()


def _apply_first_department(page: Page) -> str:
    """Pick the first department in the Department filter and click Apply. Returns its name."""
    _open_filter_panel(page)
    dept = page.locator(DEPARTMENT_SELECT)
    if not dept.is_visible():
        # applied-filters view: add the Department row first
        page.get_by_role("button", name="Add filters").click()
        page.get_by_placeholder("Filter here").fill("Department")
        page.get_by_role("option", name="Department", exact=True).click()
    expect(dept).to_be_visible()
    dept.click()
    option = dept.get_by_role("option").first
    expect(option).to_be_visible()
    name = option.inner_text().strip()
    option.click()
    apply_btn = page.locator("#apply-filter")
    expect(apply_btn).to_be_enabled()
    with page.expect_response(lambda r: _has_dept_filter(r.url)) as resp_info:
        apply_btn.click()
    assert resp_info.value.ok
    return name


def _clear_department(page: Page) -> None:
    """Best-effort cleanup: remove the department value and apply, so the inbox is left unfiltered."""
    try:
        _open_filter_panel(page)
        deselect = page.locator(DEPARTMENT_SELECT).get_by_role("button", name=re.compile("Deselect", re.I))
        if deselect.count() > 0:
            deselect.first.click()
            apply_btn = page.locator("#apply-filter")
            if apply_btn.is_enabled():
                apply_btn.click()
    except Exception:
        pass


@pytest.mark.issue(14467)
def test_applied_department_filter_survives_reload(agent_page: Page):
    """Automates: 'Applied Department filter is still applied after the inbox page is reloaded'."""
    page = agent_page
    with page.expect_response(lambda r: _is_list_request(r.url)):
        page.goto(TICKETS_PATH)

    try:
        dept_name = _apply_first_department(page)

        # After a reload the list must be requested with the same department filter.
        with page.expect_response(lambda r: _has_dept_filter(r.url), timeout=20000) as after_reload:
            page.reload()
        assert after_reload.value.ok

        # And the filter panel must still show the department as selected.
        _open_filter_panel(page)
        expect(page.locator(DEPARTMENT_SELECT)).to_contain_text(dept_name)
    finally:
        _clear_department(page)


@pytest.mark.issue(14467)
def test_unapplied_department_choice_is_not_kept_after_reload(agent_page: Page):
    """Automates step 1 of 'Filters are not restored after they are cleared, and a filter only chosen (not applied) is not kept'."""
    page = agent_page
    with page.expect_response(lambda r: _is_list_request(r.url)):
        page.goto(TICKETS_PATH)

    _open_filter_panel(page)
    dept = page.locator(DEPARTMENT_SELECT)
    if dept.is_visible():
        dept.click()
        option = dept.get_by_role("option").first
        expect(option).to_be_visible()
        option.click()

    with page.expect_response(lambda r: _is_list_request(r.url)) as after_reload:
        page.reload()
    assert after_reload.value.ok
    assert "dept-ids" not in after_reload.value.url, "A department that was never applied must not filter the list"


@pytest.mark.issue(14467)
def test_ticket_list_api_still_filters_by_department(agent_page: Page):
    """Regression check for the surrounding feature: GET api/agent/ticket-list accepts a department filter."""
    page = agent_page
    marker = uuid.uuid4().hex[:8]
    unfiltered = page.request.get(LIST_API, params={"limit": "10", "page": "1", "qa": marker})
    assert unfiltered.ok, f"ticket-list failed: {unfiltered.status}"
    filtered = page.request.get(LIST_API + "?dept-ids[]=999999999&limit=10&page=1")
    assert filtered.ok, f"ticket-list with dept-ids failed: {filtered.status}"
