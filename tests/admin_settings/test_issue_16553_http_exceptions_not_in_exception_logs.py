import re
import uuid

import pytest
from playwright.sync_api import Page, expect


SEARCH_TEXT = "Invalid directory"


def _default_category_id(page: Page) -> int:
    resp = page.request.get("/api/log-category-list", params={"search-query": "default", "limit": "50"})
    assert resp.ok, f"log-category-list failed: {resp.status}"
    body = resp.json()
    rows = body.get("data", {}).get("data", [])
    for row in rows:
        if row.get("name") == "default":
            return int(row["id"])
    pytest.fail("log category 'default' not found")


def _exception_total(page: Page, category_id: int, search: str) -> int:
    resp = page.request.get(
        "/api/logs/exception",
        params={"category_id": str(category_id), "search-query": search, "limit": "100"},
    )
    assert resp.ok, f"api/logs/exception failed: {resp.status}"
    body = resp.json()
    assert body.get("success") is True
    data = body.get("data")
    if not data:
        return 0
    return int(data.get("total", len(data.get("data", []))))


@pytest.mark.issue(16553)
def test_http_exception_abort_is_not_written_to_exception_logs(admin_page: Page):
    """Automates: 'A handled 4xx abort (HTTP exception) is not stored in the Exception logs'.

    Uses the same code path as the maintenance-mode 503 from the report: an HttpException
    the handler lists in $dontReport, which report() still writes to exception_logs.
    """
    category_id = _default_category_id(admin_page)
    before = _exception_total(admin_page, category_id, SEARCH_TEXT)

    missing_dir = f"no-such-dir-{uuid.uuid4().hex}"
    resp = admin_page.request.get("/media/files", params={"year": missing_dir})
    assert resp.status == 401, f"expected 401 'Invalid directory', got {resp.status}"

    after = _exception_total(admin_page, category_id, SEARCH_TEXT)
    assert after == before, (
        f"HTTP exception was logged as an application exception: "
        f"'{SEARCH_TEXT}' rows went from {before} to {after}"
    )


@pytest.mark.issue(16553)
def test_system_logs_exception_tab_still_loads(admin_page: Page):
    """Automates: 'Exception logs page stays reachable only with the debugging permission' (admin part)."""
    admin_page.goto("/admin/system-logs/list")
    expect(admin_page.get_by_role("heading", name="System Logs")).to_be_visible()
    exception_tab = admin_page.get_by_role("tab", name=re.compile(r"Exception", re.I))
    expect(exception_tab).to_be_visible()
    exception_tab.click()
    expect(exception_tab).to_have_attribute("aria-selected", "true")
    expect(admin_page.get_by_role("button", name=re.compile(r"Delete Logs"))).to_be_visible()

    category_id = _default_category_id(admin_page)
    resp = admin_page.request.get("/api/logs/exception", params={"category_id": str(category_id)})
    assert resp.ok
    assert resp.json().get("success") is True
