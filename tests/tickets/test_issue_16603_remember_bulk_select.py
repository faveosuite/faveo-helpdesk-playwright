import re
import pytest
from playwright.sync_api import Page, expect

TICKET_LIST = "/panel/tickets"
ROW_CHECKBOX = 'input[name="check-row"]'
ROW = 'li[role="listitem"]'
BULK_BAR = "#bulk-actions"
SORT_CONTROLS = "#sort-controls"
LAYOUT_CONTROL = "#layout-control"


def _open_list(page: Page, minimum: int, path: str = TICKET_LIST):
    page.goto(path)
    first = page.locator(ROW_CHECKBOX).first
    expect(first).to_be_visible(timeout=20000)
    count = page.locator(ROW_CHECKBOX).count()
    if count < minimum:
        pytest.skip(f"needs at least {minimum} tickets in the list view, found {count}")


def _checkbox_by_ticket_id(page: Page, ticket_id: str):
    return page.locator(f'{ROW_CHECKBOX}[id="{ticket_id}"]')


def _open_ticket_row(page: Page, index: int):
    page.locator(ROW).nth(index).locator(".ticket-no").first.click()
    expect(page).to_have_url(re.compile(r"/thread/\d+"), timeout=20000)


def _back_to_list(page: Page, wait_for_id: str):
    page.go_back()
    expect(page).to_have_url(re.compile(r"/panel/tickets"), timeout=20000)
    expect(_checkbox_by_ticket_id(page, wait_for_id)).to_be_visible(timeout=20000)


def _assert_none_checked(page: Page):
    boxes = page.locator(ROW_CHECKBOX)
    for i in range(boxes.count()):
        expect(boxes.nth(i)).not_to_be_checked()
    expect(page.locator(BULK_BAR)).to_have_count(0)


def _status_id(page: Page, ticket_id: str):
    res = page.request.get(f"/api/agent/ticket-details/{ticket_id}")
    assert res.ok, f"ticket-details failed for {ticket_id}: {res.status}"
    status = res.json()["data"]["ticket"]["status"]
    return status["id"] if isinstance(status, dict) else status


def _select_open_back_restored(page: Page):
    """Selects the first two rows, opens the third, presses Back and asserts the selection."""
    boxes = page.locator(ROW_CHECKBOX)
    ids = [boxes.nth(i).get_attribute("id") for i in range(3)]
    boxes.nth(0).check()
    boxes.nth(1).check()
    expect(page.locator(BULK_BAR)).to_be_visible()
    _open_ticket_row(page, 2)
    _back_to_list(page, ids[0])
    expect(_checkbox_by_ticket_id(page, ids[0])).to_be_checked()
    expect(_checkbox_by_ticket_id(page, ids[1])).to_be_checked()
    expect(_checkbox_by_ticket_id(page, ids[2])).not_to_be_checked()
    expect(page.locator(BULK_BAR)).to_be_visible()
    return ids


@pytest.mark.issue(16603)
def test_selected_tickets_restored_after_back(agent_page: Page):
    """Automates: Selected tickets are still checked after opening a ticket and pressing the browser Back button."""
    _open_list(agent_page, 3)
    expect(agent_page.locator(SORT_CONTROLS)).to_contain_text("Sort By")
    expect(agent_page.locator(LAYOUT_CONTROL)).to_contain_text("Layout:")

    boxes = agent_page.locator(ROW_CHECKBOX)
    first_id = boxes.nth(0).get_attribute("id")
    second_id = boxes.nth(1).get_attribute("id")
    third_id = boxes.nth(2).get_attribute("id")

    boxes.nth(0).check()
    boxes.nth(1).check()
    expect(agent_page.locator(BULK_BAR)).to_be_visible()
    expect(agent_page.locator(SORT_CONTROLS)).to_have_count(0)
    expect(agent_page.locator(LAYOUT_CONTROL)).to_have_count(0)

    _open_ticket_row(agent_page, 2)
    _back_to_list(agent_page, first_id)

    expect(_checkbox_by_ticket_id(agent_page, first_id)).to_be_checked()
    expect(_checkbox_by_ticket_id(agent_page, second_id)).to_be_checked()
    expect(_checkbox_by_ticket_id(agent_page, third_id)).not_to_be_checked()
    expect(agent_page.locator(BULK_BAR)).to_be_visible()

    _checkbox_by_ticket_id(agent_page, first_id).uncheck()
    _checkbox_by_ticket_id(agent_page, second_id).uncheck()
    expect(agent_page.locator(BULK_BAR)).to_have_count(0)
    expect(agent_page.locator(SORT_CONTROLS)).to_contain_text("Sort By")
    expect(agent_page.locator(LAYOUT_CONTROL)).to_contain_text("Layout:")


@pytest.mark.issue(16603)
def test_select_all_restored_after_back(agent_page: Page):
    """Automates: Select all tickets is restored after Back."""
    _open_list(agent_page, 2)
    first_id = agent_page.locator(ROW_CHECKBOX).first.get_attribute("id")
    agent_page.locator("input#all").check()
    expect(agent_page.locator(BULK_BAR)).to_be_visible()
    boxes = agent_page.locator(ROW_CHECKBOX)
    for i in range(boxes.count()):
        expect(boxes.nth(i)).to_be_checked()

    _open_ticket_row(agent_page, 0)
    _back_to_list(agent_page, first_id)

    expect(agent_page.locator("input#all")).to_be_checked()
    boxes = agent_page.locator(ROW_CHECKBOX)
    for i in range(boxes.count()):
        expect(boxes.nth(i)).to_be_checked()

    agent_page.locator("input#all").uncheck()
    _assert_none_checked(agent_page)


@pytest.mark.issue(16603)
def test_selection_not_kept_after_reload(agent_page: Page):
    """Automates: Selection is restored only once and is not stored permanently (restore by Back, then reload)."""
    _open_list(agent_page, 3)
    _select_open_back_restored(agent_page)

    agent_page.reload()
    expect(agent_page.locator(ROW_CHECKBOX).first).to_be_visible(timeout=20000)
    _assert_none_checked(agent_page)


@pytest.mark.issue(16603)
def test_selection_not_restored_via_sidebar(agent_page: Page):
    """Automates: Selection is restored only once and is not stored permanently (return through the sidebar ticket menu)."""
    _open_list(agent_page, 3)
    _select_open_back_restored(agent_page)

    # open a ticket again and come back through the sidebar link to the ticket list, not Back
    _open_ticket_row(agent_page, 2)
    sidebar_link = agent_page.locator('a.sidebar-nav[href$="/panel/tickets"], a.submenu-item[href$="/panel/tickets"]').first
    expect(sidebar_link).to_be_visible(timeout=20000)
    sidebar_link.click()
    expect(agent_page).to_have_url(re.compile(r"/panel/tickets"), timeout=20000)
    expect(agent_page.locator(ROW_CHECKBOX).first).to_be_visible(timeout=20000)
    _assert_none_checked(agent_page)


@pytest.mark.issue(16603)
def test_bulk_bar_toggles_with_selection(agent_page: Page):
    """Automates: the last step of the first test case: the bulk action bar appears and disappears with the selection (regression check)."""
    _open_list(agent_page, 1)
    expect(agent_page.locator(LAYOUT_CONTROL)).to_contain_text("Layout:")

    first = agent_page.locator(ROW_CHECKBOX).first
    first.check()
    expect(agent_page.locator(BULK_BAR)).to_be_visible()
    expect(agent_page.locator(LAYOUT_CONTROL)).to_have_count(0)

    first.uncheck()
    expect(agent_page.locator(BULK_BAR)).to_have_count(0)
    expect(agent_page.locator(LAYOUT_CONTROL)).to_contain_text("Layout:")


@pytest.mark.issue(16603)
def test_bulk_status_change_after_restore_hits_only_restored(agent_page: Page):
    """Automates: Bulk action after a restored selection applies only to the restored tickets."""
    _open_list(agent_page, 3)
    boxes = agent_page.locator(ROW_CHECKBOX)
    ids = [boxes.nth(i).get_attribute("id") for i in range(3)]
    original = {tid: _status_id(agent_page, tid) for tid in ids}
    token = agent_page.locator('meta[name="csrf-token"]').get_attribute("content")

    _select_open_back_restored(agent_page)

    status_button = agent_page.locator(f"{BULK_BAR} #status")
    if status_button.count() == 0:
        pytest.skip("signed-in agent has no permission to change ticket status")

    changed = []
    try:
        status_button.click()
        closed_item = agent_page.get_by_role("menuitem", name="Closed", exact=True)
        expect(closed_item).to_be_visible(timeout=20000)
        closed_item.click()
        changed = [ids[0], ids[1]]
        agent_page.get_by_role("button", name="Proceed").click()

        # closed tickets leave the inbox once the list reloads
        expect(_checkbox_by_ticket_id(agent_page, ids[0])).to_have_count(0, timeout=20000)
        expect(_checkbox_by_ticket_id(agent_page, ids[1])).to_have_count(0, timeout=20000)

        new_first = _status_id(agent_page, ids[0])
        new_second = _status_id(agent_page, ids[1])
        assert new_first != original[ids[0]], "first restored ticket did not change status"
        assert new_second != original[ids[1]], "second restored ticket did not change status"
        assert new_first == new_second, "restored tickets got different statuses"
        assert _status_id(agent_page, ids[2]) == original[ids[2]], "ticket that was not selected changed status"
    finally:
        for tid in changed:
            if _status_id(agent_page, tid) != original[tid]:
                agent_page.request.post(
                    f"/ticket/change-status/{tid}/{original[tid]}",
                    headers={"X-CSRF-TOKEN": token or "", "X-Requested-With": "XMLHttpRequest"},
                )


@pytest.mark.issue(16603)
def test_selection_restored_on_page_two(agent_page: Page):
    """Automates: Restored selection on a later page, with a filter applied, and in Table view (page 2 part)."""
    _open_list(agent_page, 1)
    next_button = agent_page.locator("#tickets-index").get_by_role("button", name="Next", exact=True)
    expect(next_button).to_be_visible()
    if next_button.is_disabled():
        pytest.skip("the inbox has only one page of tickets")

    old_first = agent_page.locator(ROW_CHECKBOX).first.get_attribute("id")
    next_button.click()
    expect(_checkbox_by_ticket_id(agent_page, old_first)).to_have_count(0, timeout=20000)
    expect(agent_page.locator(ROW_CHECKBOX).first).to_be_visible(timeout=20000)

    boxes = agent_page.locator(ROW_CHECKBOX)
    if boxes.count() < 2:
        pytest.skip("page 2 has fewer than 2 tickets")
    first_id = boxes.nth(0).get_attribute("id")
    second_id = boxes.nth(1).get_attribute("id")
    boxes.nth(0).check()
    boxes.nth(1).check()
    expect(agent_page.locator(BULK_BAR)).to_be_visible()

    _open_ticket_row(agent_page, 0)
    _back_to_list(agent_page, first_id)

    expect(_checkbox_by_ticket_id(agent_page, first_id)).to_be_checked()
    expect(_checkbox_by_ticket_id(agent_page, second_id)).to_be_checked()
    expect(_checkbox_by_ticket_id(agent_page, old_first)).to_have_count(0)
    expect(agent_page.locator(BULK_BAR)).to_be_visible()

    _checkbox_by_ticket_id(agent_page, first_id).uncheck()
    _checkbox_by_ticket_id(agent_page, second_id).uncheck()


@pytest.mark.issue(16603)
def test_admin_selection_restored_after_back(admin_page: Page):
    """Automates: Remembered selection works for the admin role and on other lists that have bulk selection (admin part)."""
    _open_list(admin_page, 3)
    ids = _select_open_back_restored(admin_page)
    _checkbox_by_ticket_id(admin_page, ids[0]).uncheck()
    _checkbox_by_ticket_id(admin_page, ids[1]).uncheck()
    expect(admin_page.locator(BULK_BAR)).to_have_count(0)
