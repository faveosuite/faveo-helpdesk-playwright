import pytest
from playwright.sync_api import Page, expect

PAGINATE = "/api/agent/report-columns/paginate/{report}"
MAX_PAGES = 200


def _all_columns(page: Page, report: str):
    """Follow the paginated column list to the end and return every column."""
    columns = []
    page_no = 1
    while page_no <= MAX_PAGES:
        resp = page.request.get(PAGINATE.format(report=report), params={"page": page_no})
        assert resp.ok, f"{report} page {page_no} returned {resp.status}"
        body = resp.json()
        assert body.get("success") is True
        rc = body["data"]["report_columns"]
        columns.extend(rc["data"])
        if not rc.get("next_page_url"):
            return columns
        page_no += 1
    pytest.fail(f"{report}: column list still paginating after {MAX_PAGES} pages (duplicates)")


def _count_keys(columns):
    counts = {}
    for c in columns:
        counts[c["key"]] = counts.get(c["key"], 0) + 1
    return counts


@pytest.mark.issue(15374)
@pytest.mark.parametrize("report", ["problem-report", "change-report", "release-report"])
def test_sd_report_columns_have_no_duplicate_keys(admin_page: Page, report: str):
    """Automates 'Changes list column picker shows the Status column only once' and
    'Problems and Releases column pickers have no duplicate columns' (API steps)."""
    columns = _all_columns(admin_page, report)
    keys = _count_keys(columns)
    duplicates = {k: n for k, n in keys.items() if n > 1}
    assert keys.get("status.modified_name", 0) <= 1, (
        f"{report}: status.modified_name appears {keys.get('status.modified_name')} times"
    )
    assert not duplicates, f"{report}: duplicate report columns {duplicates}"


@pytest.mark.issue(15374)
@pytest.mark.parametrize(
    "path",
    [
        "/panel/service-desk/changes/list",
        "/panel/service-desk/problem/list",
        "/panel/service-desk/releases/list",
    ],
)
def test_column_picker_lists_status_once(admin_page: Page, path: str):
    """Automates the UI steps of 'Changes list column picker shows the Status column only once'
    and 'Problems and Releases column pickers have no duplicate columns'."""
    admin_page.goto(path)
    columns_button = admin_page.locator("#dropdown-menu-columns")
    expect(columns_button).to_be_visible()

    with admin_page.expect_response(lambda r: "/report-columns/paginate/" in r.url and r.ok):
        columns_button.click()

    panel = admin_page.get_by_role("menu", name="Columns")
    expect(panel).to_be_visible()
    panel.get_by_placeholder("Search").fill("Status")

    status_rows = panel.get_by_role("checkbox", name="Status", exact=True)
    expect(status_rows).to_have_count(1)


@pytest.mark.issue(15374)
def test_changes_column_picker_still_opens_and_closes(admin_page: Page):
    """Regression check for 'Showing and hiding a column on the Changes list still works':
    the picker opens with its controls and closes on Cancel without changing anything."""
    admin_page.goto("/panel/service-desk/changes/list")
    columns_button = admin_page.locator("#dropdown-menu-columns")
    expect(columns_button).to_be_visible()
    columns_button.click()

    panel = admin_page.get_by_role("menu", name="Columns")
    expect(panel).to_be_visible()
    expect(panel.get_by_placeholder("Search")).to_be_visible()
    expect(panel.get_by_role("button", name="Update")).to_be_visible()

    panel.get_by_role("button", name="Cancel").click()
    expect(panel).to_be_hidden()
