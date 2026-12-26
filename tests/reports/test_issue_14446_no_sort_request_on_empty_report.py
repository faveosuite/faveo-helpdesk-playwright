import re
import uuid

import pytest
from playwright.sync_api import Page, expect


REPORT_DATA_PATHS = {
    "team-performance": "api/agent/team-performance-report/",
    "agent-performance": "api/agent/agent-performance-report/",
    "department-performance": "api/agent/department-performance-report/",
}

SEARCH_PLACEHOLDER = "Type and press enter to search..."
TABLE = "#dynamic-datatable-container"


def _find_report_id(page: Page, report_type: str):
    """Id of the default report of the given type from the report list API, or None."""
    response = page.request.get("/api/agent/report-list")
    if not response.ok:
        return None
    try:
        categories = response.json()["data"]
    except Exception:
        return None
    for category in categories:
        for report in category["reports"]:
            if report.get("type") == report_type and int(report.get("is_default", 1)) == 1:
                return int(report["id"])
    return None


def _report_id(page: Page, report_type: str) -> int:
    report_id = _find_report_id(page, report_type)
    if report_id is None:
        pytest.skip(f"no {report_type} report is available to this user")
    return report_id


def _open_report(page: Page, report_type: str) -> str:
    report_id = _report_id(page, report_type)
    page.goto(f"/panel/reports/{report_type}/{report_id}")
    expect(page.locator(TABLE)).to_be_visible(timeout=45000)
    return REPORT_DATA_PATHS[report_type] + str(report_id)


def _search(page: Page, data_path: str, term: str) -> None:
    """Type a term in the report search box, press Enter and wait for the matching data request."""
    box = page.get_by_placeholder(SEARCH_PLACEHOLDER)
    box.fill(term)
    with page.expect_response(
        lambda r: data_path in r.url and f"search-query={term}" in r.url, timeout=30000
    ):
        box.press("Enter")


def _clear_search(page: Page, data_path: str) -> None:
    """Empty the search box, press Enter and wait for the request with an empty search-query."""
    box = page.get_by_placeholder(SEARCH_PLACEHOLDER)
    box.fill("")
    with page.expect_response(
        lambda r: data_path in r.url and re.search(r"search-query=(&|$)", r.url) is not None, timeout=30000
    ):
        box.press("Enter")


def _sort_requests_after_click(page: Page, data_path: str, click, check_still_empty=False) -> list:
    """Make the table empty, run `click`, then send a second search as a marker and
    return the data requests that went out for the empty search after the click."""
    empty_term = f"zz-empty-{uuid.uuid4().hex}"
    marker_term = f"zz-marker-{uuid.uuid4().hex}"

    _search(page, data_path, empty_term)
    expect(page.get_by_text("No matching records")).to_be_visible(timeout=30000)

    captured = []

    def record(request):
        if data_path in request.url and f"search-query={empty_term}" in request.url:
            captured.append(request.url)

    page.on("request", record)
    try:
        click()
        if check_still_empty:
            expect(page.get_by_text("No matching records")).to_be_visible()
        # A later, unrelated search: anything the sort click sent has gone out before it.
        _search(page, data_path, marker_term)
    finally:
        page.remove_listener("request", record)

    # leave the report as it was found
    _clear_search(page, data_path)
    return captured


@pytest.mark.issue(14446)
def test_sort_click_on_empty_team_performance_sends_no_request(admin_page: Page):
    """Automates: Clicking a column sort icon on an empty Team Performance report sends no request."""
    data_path = _open_report(admin_page, "team-performance")

    header = admin_page.get_by_role("columnheader", name="Tickets with resolution SLA met")

    sent = _sort_requests_after_click(admin_page, data_path, lambda: header.click())

    sort_requests = [url for url in sent if re.search(r"sort-field=tickets_with_resolution_sla_met", url)]
    assert sort_requests == [], (
        "Sorting an empty Team Performance table still called the report API: " + ", ".join(sort_requests)
    )
    expect(admin_page.locator(TABLE)).to_be_visible()


@pytest.mark.issue(14446)
def test_second_sort_click_and_clearing_search_on_empty_team_performance(admin_page: Page):
    """Automates steps 4 and 5 of: Clicking a column sort icon on an empty Team Performance report sends no request."""
    data_path = _open_report(admin_page, "team-performance")

    header = admin_page.get_by_role("columnheader", name="Tickets with resolution SLA met")

    def click_twice():
        header.click()
        header.click()

    # The helper clears the search afterwards and waits for the request with an empty search-query (step 5).
    sent = _sort_requests_after_click(admin_page, data_path, click_twice, check_still_empty=True)

    assert sent == [], "Sorting an empty Team Performance table twice still called the report API: " + ", ".join(sent)

    # After clearing the search the table shows its normal content: rows, or the empty row when there is truly no data.
    expect(admin_page.locator(f"{TABLE} tbody tr").first).to_be_visible(timeout=30000)
    expect(admin_page.get_by_placeholder(SEARCH_PLACEHOLDER)).to_have_value("")


@pytest.mark.issue(14446)
@pytest.mark.parametrize("report_type", ["agent-performance", "department-performance"])
def test_sort_click_on_other_empty_performance_reports_sends_no_request(admin_page: Page, report_type: str):
    """Automates: Sort click on an empty Agent Performance and Department Performance report sends no request."""
    data_path = _open_report(admin_page, report_type)

    sortable_header = admin_page.locator(f"{TABLE} th.VueTables__sortable").first
    expect(sortable_header).to_be_visible()

    sent = _sort_requests_after_click(admin_page, data_path, lambda: sortable_header.click())

    assert sent == [], f"Sorting an empty {report_type} table still called the report API: " + ", ".join(sent)


@pytest.mark.issue(14446)
def test_sort_by_dropdown_on_empty_team_performance_sends_no_request(admin_page: Page):
    """Automates: Sort By dropdown on an empty report table sends no request."""
    data_path = _open_report(admin_page, "team-performance")

    toggle = admin_page.locator("#sort-by-toggle")
    menu = admin_page.locator("#sort-by-menu")
    expect(toggle).to_be_visible()

    def use_sort_by():
        toggle.click()
        expect(menu).to_be_visible()
        fields = menu.locator(".sort-by-list [role=button]")
        expect(fields.first).to_be_visible()
        assert fields.count() >= 2, "Sort By should list the sortable columns of the report"
        fields.nth(0).click()
        # choose another column too, so at least one choice differs from the current sort
        toggle.click()
        menu.locator(".sort-by-list [role=button]").nth(1).click()
        toggle.click()
        menu.get_by_role("button", name="Descending").click()
        toggle.click()
        menu.get_by_role("button", name="Ascending").click()

    sent = _sort_requests_after_click(admin_page, data_path, use_sort_by, check_still_empty=True)

    assert sent == [], "Changing Sort By on an empty Team Performance table still called the report API: " + ", ".join(sent)


@pytest.mark.issue(14446)
def test_permitted_agent_sort_click_on_empty_report_sends_no_request(agent_page: Page):
    """Automates steps 1-3 of: Agent with report permissions sees the same behaviour on an empty report."""
    if _find_report_id(agent_page, "team-performance") is None:
        pytest.skip("the signed-in agent does not have the report permissions this case needs")

    data_path = _open_report(agent_page, "team-performance")

    header = agent_page.get_by_role("columnheader", name="Tickets with resolution SLA met")

    sent = _sort_requests_after_click(agent_page, data_path, lambda: header.click())

    assert sent == [], "Sorting an empty Team Performance table as an agent still called the report API: " + ", ".join(sent)


@pytest.mark.issue(14446)
def test_agent_without_report_permission_is_refused(admin_page: Page, agent_page: Page):
    """Automates step 4 of: Agent with report permissions sees the same behaviour on an empty report."""
    if _find_report_id(agent_page, "team-performance") is not None:
        pytest.skip("the signed-in agent has helpdesk_reports; this step needs an agent without it")

    report_id = _report_id(admin_page, "team-performance")

    response = agent_page.request.get(
        f"/api/agent/team-performance-report/{report_id}",
        params={"sort-field": "name", "sort-order": "asc", "search-query": "", "limit": 10},
        headers={"Accept": "application/json"},
    )
    try:
        body = response.json()
    except Exception:
        body = None

    served = response.ok and isinstance(body, dict) and body.get("success") is True and "total" in (body.get("data") or {})
    assert not served, "An agent without helpdesk_reports received Team Performance report data"
    assert response.status in (401, 403) or (isinstance(body, dict) and body.get("success") is False), (
        f"Expected the report API to refuse the agent, got HTTP {response.status}"
    )


@pytest.mark.issue(14446)
def test_team_performance_api_still_accepts_sorting(admin_page: Page):
    """Automates step 4 of: Sorting a report that has data still requests and reorders the rows."""
    report_id = _report_id(admin_page, "team-performance")

    for order in ("asc", "desc"):
        response = admin_page.request.get(
            f"/api/agent/team-performance-report/{report_id}",
            params={"sort-field": "name", "sort-order": order, "search-query": "", "limit": 10},
        )
        assert response.status == 200, f"sort-order={order} returned {response.status}"
        body = response.json()
        assert body.get("success") is True
        assert "total" in body["data"]


@pytest.mark.issue(14446)
def test_sorting_team_performance_with_data_requests_and_reorders(admin_page: Page):
    """Automates steps 1-4 of: Sorting a report that has data still requests and reorders the rows."""
    report_id = _report_id(admin_page, "team-performance")
    api = admin_page.request.get(
        f"/api/agent/team-performance-report/{report_id}",
        params={"sort-field": "name", "sort-order": "asc", "search-query": "", "limit": 10},
    )
    assert api.status == 200
    total = int(api.json()["data"]["total"])
    if total < 2:
        pytest.skip("Team Performance needs at least two rows (teams with tickets) for this case")
    if total > 10:
        pytest.skip("this check compares the whole result on one page; it needs 10 rows or fewer")

    data_path = _open_report(admin_page, "team-performance")
    rows = admin_page.locator(f"{TABLE} tbody tr")
    expect(rows).to_have_count(total, timeout=30000)

    # step 4: the record count on the page matches data.total
    count_text = admin_page.get_by_text(re.compile(rf"\b{total}\s+records"))
    if count_text.count() > 0:
        expect(count_text.first).to_be_visible()
    else:
        expect(rows).to_have_count(total)

    header = admin_page.get_by_role("columnheader", name="Tickets Assigned", exact=True)
    expect(header).to_have_class(re.compile(r"VueTables__sortable"))
    column_index = header.evaluate("el => Array.from(el.parentElement.children).indexOf(el)")
    cells = admin_page.locator(f"{TABLE} tbody tr td:nth-child({column_index + 1})")

    def number(text: str) -> int:
        found = re.findall(r"-?\d+", text)
        return int(found[0]) if found else 0

    values = [cells.nth(i).inner_text().strip() for i in range(cells.count())]

    orders = []
    for _ in range(2):
        with admin_page.expect_response(
            lambda r: data_path in r.url and "sort-field=" in r.url and "sort-order=" in r.url, timeout=30000
        ) as info:
            header.click()
        assert info.value.status == 200
        match = re.search(r"sort-order=(asc|desc)", info.value.url)
        assert match, f"sort request carried no sort-order: {info.value.url}"
        order = match.group(1)
        orders.append(order)
        expected = sorted(values, key=number, reverse=(order == "desc"))
        expect(cells).to_have_text(expected, timeout=30000)

    assert sorted(orders) == ["asc", "desc"], f"two clicks should sort both ways, got {orders}"
