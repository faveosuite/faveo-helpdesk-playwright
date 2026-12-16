import re

import pytest
from playwright.sync_api import Page, expect


LOGS_PATH = "/admin/smart-bonding/logs"


def _logs(page: Page):
    response = page.request.get("/smart-bonding/logs")
    expect(page.locator("body")).to_be_visible()
    assert response.status == 200, response.text()
    body = response.json()
    data = body.get("data", {})
    return data.get("data", []) if isinstance(data, dict) else data


@pytest.mark.issue(16532)
def test_detailed_log_payload_is_readable(admin_page: Page):
    """Automates: Detailed Log popup shows the Smart Bonding payload in readable text."""
    rows = _logs(admin_page)
    if not any(isinstance(r, dict) and r.get("payload") for r in rows):
        pytest.skip("No Smart Bonding log with a payload exists on this instance")

    admin_page.goto(LOGS_PATH)
    badge = admin_page.get_by_role("button", name=re.compile(r"^\s*(accepted|blocked)\s*$", re.I)).first
    expect(badge).to_be_visible()
    badge.click()

    expect(admin_page.get_by_role("heading", name="Detailed Log")).to_be_visible()
    payload = admin_page.locator("dl dd pre").first
    expect(payload).to_be_attached()
    expect(payload).not_to_have_text("")
    # While the bug exists the payload is drawn white on the white popup.
    expect(payload).not_to_have_css("color", "rgb(255, 255, 255)")


@pytest.mark.issue(16532)
def test_detailed_log_payload_bottom_reachable(admin_page: Page):
    """Automates: Detailed Log popup fits the screen and its whole payload can be reached."""
    rows = _logs(admin_page)
    if not any(isinstance(r, dict) and r.get("payload") for r in rows):
        pytest.skip("No Smart Bonding log with a payload exists on this instance")

    admin_page.goto(LOGS_PATH)
    badge = admin_page.get_by_role("button", name=re.compile(r"^\s*(accepted|blocked)\s*$", re.I)).first
    expect(badge).to_be_visible()
    badge.click()

    heading = admin_page.get_by_role("heading", name="Detailed Log")
    expect(heading).to_be_visible()
    expect(heading).to_be_in_viewport()
    payload = admin_page.locator("dl dd pre").first
    payload.scroll_into_view_if_needed()
    expect(payload).to_be_in_viewport()


@pytest.mark.issue(16532)
def test_recurring_clone_relationships_exclude_attachment(admin_page: Page):
    """Automates: Clone popup of a recurring ticket does not offer Attachment (API step)."""
    response = admin_page.request.get("/cloner/getRelationships/recurring")
    assert response.status == 200, response.text()
    names = [item.get("name") for item in response.json().get("message", [])]
    assert "Content" in names, names
    assert "Attachment" not in names, names


@pytest.mark.issue(16532)
def test_recurring_clone_popup_has_no_attachment_option(agent_page: Page):
    """Automates: Clone popup of a recurring ticket does not offer Attachment (UI steps)."""
    agent_page.goto("/panel/agent/recur/list")
    clone = agent_page.get_by_role("link", name="Clone").first
    if clone.count() == 0:
        pytest.skip("The agent has no recurring ticket to clone")
    clone.click()

    expect(agent_page.get_by_role("heading", name="Clone")).to_be_visible()
    expect(agent_page.get_by_role("checkbox", name="Content")).to_be_visible()
    expect(agent_page.get_by_role("checkbox", name="Attachment")).to_have_count(0)
    agent_page.get_by_role("button", name=re.compile("Close")).first.click()


@pytest.mark.issue(16532)
def test_smart_bonding_logs_refused_to_agent(agent_page: Page):
    """Automates: Smart Bonding logs are refused to an agent without the plugin permission."""
    for path in ("/smart-bonding/logs", "/smart-bonding/mappings/get"):
        response = agent_page.request.get(path)
        assert response.status in (401, 403), f"{path}: {response.status}"
