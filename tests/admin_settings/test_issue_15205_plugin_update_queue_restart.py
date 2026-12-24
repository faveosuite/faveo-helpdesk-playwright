"""Issue 15205: queue workers are not restarted when a plugin is updated.

The worker restart itself happens on the server (queue:work / horizon processes)
and cannot be seen from a browser, so it is tested by hand. These tests cover
the browser-checkable parts around it: who may trigger a plugin update, and
that the Plugins page and its update check still work.
"""
import re

import pytest
from playwright.sync_api import Page, expect

PLUGINS_PATH = "/admin/plugins"
CHECK_UPDATES_LABEL = "Click to check for the latest plugin updates"
# rowClassCallback in PluginsPage.vue gives every plugin row one of these classes
PLUGIN_ROWS = "#plugins_list tr.plugin-activated, #plugins_list tr.plugin-inactive, #plugins_list tr.plugin-not-installed"


def _is_plugin_list_call(response) -> bool:
    return re.search(r"/getplugin(\?|$)", response.url) is not None and response.request.method == "GET"


def _xsrf_headers(page: Page) -> dict:
    """Build the X-XSRF-TOKEN header Laravel expects from the XSRF-TOKEN cookie."""
    token = ""
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = cookie["value"]
    token = token.replace("%3D", "=").replace("%2B", "+").replace("%2F", "/")
    return {"X-XSRF-TOKEN": token, "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


@pytest.mark.issue(15205)
def test_check_plugin_updates_still_works(admin_page: Page):
    """Automates: The check for plugin updates on the Plugins page still works (click the refresh icon, POST plugin/all/check/update succeeds)."""
    admin_page.goto(PLUGINS_PATH)
    button = admin_page.get_by_role("button", name=CHECK_UPDATES_LABEL)
    expect(button).to_be_visible()
    with admin_page.expect_response(
        lambda r: re.search(r"/plugin/all/check/update$", r.url) is not None
        and r.request.method == "POST"
    ) as response_info:
        button.click()
    assert response_info.value.ok, f"update check failed with HTTP {response_info.value.status}"


@pytest.mark.issue(15205)
def test_plugins_page_shows_columns_and_refreshes_after_check(admin_page: Page):
    """Automates: The check for plugin updates on the Plugins page still works (Plugin, Description and Action columns; list refreshes after the check)."""
    with admin_page.expect_response(_is_plugin_list_call) as first_load:
        admin_page.goto(PLUGINS_PATH)
    assert first_load.value.ok, f"plugin list failed to load (HTTP {first_load.value.status})"

    for heading in ("Plugin", "Description", "Action"):
        expect(admin_page.get_by_role("columnheader", name=heading, exact=True)).to_be_visible()
    expect(admin_page.locator(PLUGIN_ROWS).first).to_be_visible()

    button = admin_page.get_by_role("button", name=CHECK_UPDATES_LABEL)
    with admin_page.expect_response(
        lambda r: re.search(r"/plugin/all/check/update$", r.url) is not None
        and r.request.method == "POST"
    ) as check_info:
        with admin_page.expect_response(_is_plugin_list_call) as reload_info:
            button.click()
    assert check_info.value.ok, f"update check failed with HTTP {check_info.value.status}"
    assert reload_info.value.ok, f"plugin list did not reload after the check (HTTP {reload_info.value.status})"
    expect(admin_page.locator(PLUGIN_ROWS).first).to_be_visible()


@pytest.mark.issue(15205)
def test_agent_does_not_see_plugins_list(agent_page: Page):
    """Automates: An agent without the plugin management permission cannot trigger a plugin update (opening /admin/plugins does not show the list)."""
    list_responses = []
    agent_page.on("response", lambda r: list_responses.append(r) if _is_plugin_list_call(r) else None)

    agent_page.goto(PLUGINS_PATH)
    agent_page.wait_for_load_state("networkidle")

    expect(agent_page.locator(PLUGIN_ROWS)).to_have_count(0)
    assert not any(r.ok for r in list_responses), "the plugin list endpoint answered the agent successfully"

    direct = agent_page.request.get("/getplugin", headers={"Accept": "application/json"}, max_redirects=0)
    assert not direct.ok, f"agent was allowed to read the plugin list (HTTP {direct.status})"


@pytest.mark.issue(15205)
def test_agent_cannot_trigger_single_plugin_update(agent_page: Page):
    """Automates: An agent without the plugin management permission cannot trigger a plugin update (POST plugin/update)."""
    agent_page.goto("/")
    response = agent_page.request.post(
        "/plugin/update",
        data={"plugin": "NotARealPlugin"},
        headers=_xsrf_headers(agent_page),
        max_redirects=0,
    )
    assert not response.ok, f"agent was allowed to call plugin/update (HTTP {response.status})"


@pytest.mark.issue(15205)
def test_agent_cannot_trigger_bulk_plugin_update(agent_page: Page):
    """Automates: An agent without the plugin management permission cannot trigger a plugin update (POST plugin/all/update)."""
    agent_page.goto("/")
    response = agent_page.request.post(
        "/plugin/all/update",
        data={"plugin": ["NotARealPlugin"]},
        headers=_xsrf_headers(agent_page),
        max_redirects=0,
    )
    assert not response.ok, f"agent was allowed to call plugin/all/update (HTTP {response.status})"
