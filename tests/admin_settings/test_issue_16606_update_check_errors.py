import json
import re

import pytest
from playwright.sync_api import Page, expect

FATAL_MARKERS = (
    "Cannot use object of type",
    "JsonResponse::getBody does not exist",
)

# Headers the SPA's axios sends; they make the role middleware answer with JSON
# instead of redirecting.
AJAX_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


@pytest.mark.issue(16606)
def test_check_updates_api_does_not_return_server_error(admin_page: Page):
    """Automates: 'Update check on an install already on the latest version does not raise
    Cannot use object of type JsonResponse as array' (API step)."""
    response = admin_page.request.get("/api/check-updates", headers=AJAX_HEADERS)
    body = response.text()

    assert response.status < 500, f"api/check-updates returned {response.status}: {body[:300]}"
    for marker in FATAL_MARKERS:
        assert marker not in body, f"Fatal update-check error leaked: {marker}"

    payload = json.loads(body)
    assert isinstance(payload, dict)
    if response.status == 200:
        message = payload.get("message")
        assert isinstance(message, dict), "successful check must return version details"
        assert message.get("current"), "version details must include the current version"


@pytest.mark.issue(16606)
def test_system_updates_page_refresh_shows_version_state(admin_page: Page):
    """Automates: 'Update check on an install already on the latest version does not raise
    Cannot use object of type JsonResponse as array' (UI steps)."""
    admin_page.goto("/admin/check-updates")
    expect(admin_page.get_by_role("heading", name="Application Updates")).to_be_visible()

    with admin_page.expect_response(lambda r: "/api/check-updates" in r.url) as info:
        admin_page.get_by_role("button", name="Refresh").first.click()

    assert info.value.status < 500, f"api/check-updates returned {info.value.status}"

    up_to_date = admin_page.get_by_role("status").filter(
        has_text="You are already running the latest version."
    )
    current_tile = admin_page.locator("#current_version_value")
    expect(up_to_date.or_(current_tile).first).to_be_visible()

    for marker in FATAL_MARKERS:
        expect(admin_page.get_by_text(re.compile(re.escape(marker)))).to_have_count(0)


@pytest.mark.issue(16606)
def test_agent_cannot_open_system_updates_page(agent_page: Page):
    """Automates: 'Non-admin cannot run the update check' (step 1: open /admin/check-updates).
    Assumes the agent fixture has no admin panel access."""
    agent_page.goto("/admin/check-updates")

    # CheckRoleAdmin:vue_url redirects a user without admin_panel access away (to /403).
    expect(agent_page).not_to_have_url(re.compile(r"/admin/check-updates"))
    expect(agent_page.get_by_role("heading", name="Application Updates")).to_have_count(0)
    expect(agent_page.locator("#current_version_value")).to_have_count(0)


@pytest.mark.issue(16606)
def test_agent_cannot_call_check_updates_api(agent_page: Page):
    """Automates: 'Non-admin cannot run the update check' (step 2: GET api/check-updates).
    Assumes the agent fixture has no admin panel access."""
    response = agent_page.request.get("/api/check-updates", headers=AJAX_HEADERS)
    body = response.text()

    assert response.status in (401, 402, 403), (
        f"agent should be refused, got {response.status}: {body[:300]}"
    )
    payload = json.loads(body)
    assert isinstance(payload, dict)
    message = payload.get("message")
    assert not (isinstance(message, dict) and "current" in message), "version details leaked to agent"
    assert "latest" not in body and "filesystem_space" not in body and "backup_path" not in body
