import re
import uuid

import pytest
from playwright.sync_api import Page, expect


EXCEPTION_LOGS_PATH = "/admin/system-logs/list?tab=exception"
THROTTLED_PATH = "/api/kb/check-ticket-status"  # route middleware: throttle:10,1


def _default_category_id(page: Page):
    resp = page.request.get("/api/log-category-list", params={"search-query": "default", "limit": "50"})
    assert resp.ok, f"log-category-list failed: {resp.status}"
    items = resp.json().get("data", {}).get("data", [])
    for item in items:
        if item.get("name") == "default":
            return item["id"]
    pytest.skip("No 'default' log category on this install")


def _exception_total(page: Page, category_id, term: str) -> int:
    resp = page.request.get(
        "/api/logs/exception",
        params={"category_id": str(category_id), "search-query": term, "limit": "1"},
    )
    assert resp.ok, f"api/logs/exception failed: {resp.status}"
    body = resp.json()
    assert body.get("success") is True
    return int(body.get("data", {}).get("total", 0))


def _check_status_params():
    suffix = uuid.uuid4().hex[:8]
    return {"email_address": f"qa-16553-{suffix}@example.com", "ticket_number": f"QA-16553-{suffix}"}


@pytest.mark.issue(16553)
def test_throttled_requests_are_not_stored_in_exception_logs(admin_page: Page):
    """Automates: Rate-limited requests ('Too Many Attempts.') are not stored in the Exception logs."""
    category_id = _default_category_id(admin_page)
    term = "Too Many Attempts"
    before = _exception_total(admin_page, category_id, term)

    params = _check_status_params()
    statuses = [
        admin_page.request.get(THROTTLED_PATH, params=params, headers={"Accept": "application/json"}).status
        for _ in range(12)
    ]
    assert 429 in statuses, f"throttle limit was not reached: {statuses}"

    after = _exception_total(admin_page, category_id, term)
    assert after == before, f"'Too Many Attempts.' rows grew from {before} to {after}"


@pytest.mark.issue(16553)
def test_throttle_boundary_first_ten_pass_then_429(page: Page):
    """Automates: Rate-limited requests ('Too Many Attempts.') are not stored in the Exception logs (steps 2-3: boundary 10 allowed, 11th and 12th get 429)."""
    params = _check_status_params()
    headers = {"Accept": "application/json"}

    first = page.request.get(THROTTLED_PATH, params=params, headers=headers)
    limit = first.headers.get("x-ratelimit-limit")
    remaining = first.headers.get("x-ratelimit-remaining")
    if limit != "10" or remaining != "9":
        pytest.skip(f"rate-limit window for this visitor is not fresh (limit={limit}, remaining={remaining})")

    statuses = [first.status] + [
        page.request.get(THROTTLED_PATH, params=params, headers=headers).status for _ in range(11)
    ]
    assert all(s != 429 for s in statuses[:10]), f"one of the first ten requests was throttled: {statuses[:10]}"
    assert statuses[10] == 429, f"11th request should be 429, got {statuses[10]}"
    assert statuses[11] == 429, f"12th request should be 429, got {statuses[11]}"


@pytest.mark.issue(16553)
def test_denied_channel_auth_is_not_stored_in_exception_logs(admin_page: Page):
    """Automates: A handled 4xx abort (HTTP exception) is not stored in the Exception logs."""
    admin_page.goto(EXCEPTION_LOGS_PATH)
    token = admin_page.locator('meta[name="csrf-token"]').get_attribute("content")
    assert token, "CSRF token meta tag not found on the panel page"

    category_id = _default_category_id(admin_page)
    term = "Broadcasters/Broadcaster.php"
    before = _exception_total(admin_page, category_id, term)

    resp = admin_page.request.post(
        "/reverb/broadcasting/auth",
        form={"channel_name": f"private-qa-issue-16553-{uuid.uuid4().hex}", "socket_id": "1234.5678"},
        headers={"X-CSRF-TOKEN": token, "Accept": "application/json"},
    )
    if resp.status == 404:
        pytest.skip("Reverb is not configured; reverb/broadcasting/auth is not registered")
    assert resp.status == 403, f"expected 403 for an unknown private channel, got {resp.status}"

    after = _exception_total(admin_page, category_id, term)
    assert after == before, f"Broadcaster.php rows grew from {before} to {after}"


@pytest.mark.issue(16553)
def test_exception_logs_page_still_works_for_admin(admin_page: Page):
    """Automates: Exception logs page stays reachable only with the debugging permission (admin part)."""
    admin_page.goto(EXCEPTION_LOGS_PATH)
    expect(admin_page.get_by_text("System Logs").first).to_be_visible()
    expect(admin_page.get_by_text("Exception", exact=True).first).to_be_visible()
    expect(admin_page.get_by_role("button", name="Delete Logs")).to_be_visible()
    search = admin_page.get_by_placeholder("Type and press enter to search...")
    expect(search).to_be_visible()
    search.fill(f"qa-16553-{uuid.uuid4().hex[:8]}")
    search.press("Enter")
    expect(search).to_have_value(re.compile(r"^qa-16553-"))

    category_id = _default_category_id(admin_page)
    resp = admin_page.request.get("/api/logs/exception", params={"category_id": str(category_id)})
    assert resp.ok
    assert resp.json().get("success") is True


@pytest.mark.issue(16553)
def test_admin_sees_all_log_tabs_date_picker_and_paginated_data(admin_page: Page):
    """Automates: Exception logs page stays reachable only with the debugging permission (steps 1-2: tabs, date picker, paginated API data)."""
    admin_page.goto(EXCEPTION_LOGS_PATH)

    expect(admin_page.get_by_role("heading", name="System Logs")).to_be_visible()
    tablist = admin_page.get_by_role("tablist")
    expect(tablist.get_by_role("tab", name=re.compile(r"^\s*Cron\s*$"))).to_be_visible()
    expect(tablist.get_by_role("tab", name=re.compile(r"^\s*Mail\s*$"))).to_be_visible()
    expect(tablist.get_by_role("tab", name=re.compile(r"^\s*sms\s*$", re.IGNORECASE))).to_be_visible()
    exception_tab = tablist.get_by_role("tab", name=re.compile(r"^\s*Exception\s*$"))
    expect(exception_tab).to_be_visible()
    expect(exception_tab).to_have_attribute("aria-selected", "true")

    # date picker: previous/next day buttons around the date label
    expect(admin_page.get_by_role("button", name="Previous", exact=True)).to_be_visible()
    expect(admin_page.get_by_role("button", name="Next", exact=True)).to_be_visible()
    date_toggle = admin_page.locator('button[aria-haspopup="dialog"]').first
    expect(date_toggle).to_be_visible()
    expect(date_toggle).to_have_attribute("aria-expanded", "false")
    date_toggle.click()
    expect(date_toggle).to_have_attribute("aria-expanded", "true")
    date_toggle.click()
    expect(date_toggle).to_have_attribute("aria-expanded", "false")

    category_id = _default_category_id(admin_page)
    resp = admin_page.request.get(
        "/api/logs/exception", params={"category_id": str(category_id), "limit": "10"}
    )
    assert resp.status == 200, f"admin got {resp.status}"
    body = resp.json()
    assert body.get("success") is True
    data = body.get("data")
    assert isinstance(data, dict), "data is not a paginated object"
    assert isinstance(data.get("data"), list)
    assert int(data.get("current_page")) == 1
    assert int(data.get("per_page")) == 10
    assert "total" in data
    assert len(data["data"]) <= 10


@pytest.mark.issue(16553)
def test_exception_logs_api_refused_for_agent(agent_page: Page):
    """Automates: Exception logs page stays reachable only with the debugging permission (agent part)."""
    resp = agent_page.request.get(
        "/api/logs/exception", params={"category_id": "1"}, headers={"Accept": "application/json"}
    )
    refused = resp.status >= 400
    if not refused:
        try:
            refused = resp.json().get("success") is not True
        except Exception:
            refused = True
    assert refused, "agent without the debugging permission could read exception logs"


@pytest.mark.issue(16553)
def test_agent_page_shows_no_exception_log_table(agent_page: Page):
    """Automates: Exception logs page stays reachable only with the debugging permission (step 4: agent sees no exception table)."""
    agent_page.goto(EXCEPTION_LOGS_PATH)
    agent_page.wait_for_load_state("networkidle")
    expect(agent_page.locator("#exception_logs_title")).to_have_count(0)
    expect(agent_page.get_by_role("tab", name=re.compile(r"^\s*Exception\s*$"))).to_have_count(0)
    expect(agent_page.get_by_role("button", name="Delete Logs")).to_have_count(0)
