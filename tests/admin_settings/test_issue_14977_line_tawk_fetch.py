"""Issue 14977: Line text messages not fetched into tickets; Tawk images shown only as file names.

The faulty paths themselves (LINE webhook signed with the channel secret, Tawk webhook
signed with the Tawk secret, and the line:fetch / tawk:fetch console commands) cannot be
driven from a browser, so they are covered by the manual cases. This file automates the
browser-checkable surroundings of the Line integration.
"""
import re

import pytest
from playwright.sync_api import Page, expect


def _skip_if_line_plugin_off(response):
    if response.status == 404:
        pytest.skip("Line plugin is not enabled on this instance")


@pytest.mark.issue(14977)
def test_admin_sees_line_settings_page(admin_page: Page):
    """Automates 'Line settings are reachable only by an admin with the Line plugin permission', step 1."""
    probe = admin_page.request.get("/line/api/lineApiList")
    _skip_if_line_plugin_off(probe)

    admin_page.goto("/line/settings")
    expect(admin_page.get_by_role("heading", name="Line", exact=True)).to_be_visible()
    expect(admin_page.get_by_text("Webhook URL", exact=True).first).to_be_visible()
    expect(admin_page.get_by_role("button", name="Add Line Account")).to_be_visible()
    expect(admin_page.locator("#webhook_url")).to_have_value(re.compile(r"/line-webhook$"))


@pytest.mark.issue(14977)
def test_admin_can_list_line_accounts_via_api(admin_page: Page):
    """Automates 'Line settings are reachable only by an admin with the Line plugin permission', step 2."""
    response = admin_page.request.get("/line/api/lineApiList")
    _skip_if_line_plugin_off(response)
    assert response.status == 200, response.text()
    body = response.json()
    assert isinstance(body, dict)


@pytest.mark.issue(14977)
def test_agent_cannot_list_line_accounts_via_api(agent_page: Page, admin_page: Page):
    """Automates 'Line settings are reachable only by an admin with the Line plugin permission', step 3."""
    _skip_if_line_plugin_off(admin_page.request.get("/line/api/lineApiList"))

    response = agent_page.request.get(
        "/line/api/lineApiList",
        headers={"Accept": "application/json"},
        max_redirects=0,
    )
    assert response.status in (301, 302, 401, 403), (
        f"agent should be refused, got {response.status}"
    )


@pytest.mark.issue(14977)
def test_agent_cannot_open_line_settings_page(agent_page: Page, admin_page: Page):
    """Automates 'Line settings are reachable only by an admin with the Line plugin permission', step 4."""
    _skip_if_line_plugin_off(admin_page.request.get("/line/api/lineApiList"))

    agent_page.goto("/line/settings")
    agent_page.wait_for_load_state("networkidle")

    # None of the settings page's own controls may be rendered for an agent.
    expect(agent_page.get_by_role("heading", name="Line", exact=True)).to_have_count(0)
    expect(agent_page.get_by_role("button", name="Add Line Account")).to_have_count(0)
    expect(agent_page.locator("#webhook_url")).to_have_count(0)
