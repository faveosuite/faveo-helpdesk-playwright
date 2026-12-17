import json
import re

import pytest
from playwright.sync_api import Page, expect

OLD_HOSTS = ("billing.faveohelpdesk.com", "license.faveohelpdesk.com")
STORE_HOST = "store.faveohelpdesk.com"
# Store and old billing/license hosts are stubbed so clicking never leaves the test environment.
FAVEO_REMOTE_HOSTS = re.compile(r"^https?://(store|billing|license)\.faveohelpdesk\.com(/.*)?$")


def _assert_no_old_hosts(text: str, where: str) -> None:
    for host in OLD_HOSTS:
        assert host not in text, f"{where} still references {host}"


def _assert_faveo_links_point_to_store(page: Page) -> None:
    links = page.locator("a[href*='faveohelpdesk.com']")
    for i in range(links.count()):
        href = links.nth(i).get_attribute("href") or ""
        _assert_no_old_hosts(href, f"link {href!r}")


def _stub_remote_hosts(page: Page) -> None:
    page.context.route(
        FAVEO_REMOTE_HOSTS,
        lambda route: route.fulfill(status=200, content_type="text/html", body="<html><body>stub</body></html>"),
    )


def _unstub_remote_hosts(page: Page) -> None:
    page.context.unroute(FAVEO_REMOTE_HOSTS)


@pytest.mark.issue(16171)
def test_admin_panel_source_uses_store_url(admin_page: Page):
    """Automates: Admin panel pages no longer reference billing.faveohelpdesk.com or license.faveohelpdesk.com."""
    response = admin_page.request.get("/check-updates")
    assert response.ok, f"/check-updates returned {response.status}"
    body = response.text()
    _assert_no_old_hosts(body, "/check-updates page source")
    assert STORE_HOST in body, "the panel should be given the store URL as billing-url"


@pytest.mark.issue(16171)
def test_check_updates_renew_link_points_to_store(admin_page: Page):
    """Automates: 'Click here to renew now!' on Check updates opens the Faveo Store (link target on the real page)."""
    admin_page.goto("/check-updates")
    admin_page.wait_for_load_state("networkidle")
    _assert_no_old_hosts(admin_page.content(), "rendered Check updates page")
    _assert_faveo_links_point_to_store(admin_page)

    renew = admin_page.get_by_role("link", name="Click here to renew now!")
    if renew.count() == 0:
        pytest.skip("License allows updates here, so the renew link is not shown")
    expect(renew.first).to_have_attribute("href", re.compile(r"^https://store\.faveohelpdesk\.com"))


@pytest.mark.issue(16171)
def test_check_updates_renew_now_opens_store_in_new_tab(admin_page: Page):
    """Automates: 'Click here to renew now!' on Check updates opens the Faveo Store.

    The expired-license precondition is reproduced by answering GET api/check-updates with
    status 'fails' (the shape AutoUpdatesPage.vue reads), so the notice and its link are rendered
    with the billing URL the server really hands to the panel.
    """
    fake_check = {
        "success": True,
        "message": {"latest": "0.0.0", "current": "0.0.0", "white_label": False, "version": []},
        "data": {"status": "fails", "message": "auto_update_updates_not_available"},
    }
    admin_page.route(
        "**/api/check-updates",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(fake_check)),
    )
    _stub_remote_hosts(admin_page)
    try:
        admin_page.goto("/check-updates")
        expect(admin_page.get_by_text("Updates Not Available").first).to_be_visible(timeout=30000)

        renew = admin_page.get_by_role("link", name="Click here to renew now!")
        expect(renew).to_be_visible()
        expect(renew).to_have_attribute("href", re.compile(r"^https://store\.faveohelpdesk\.com/?$"))

        with admin_page.context.expect_page() as new_tab_info:
            renew.click()
        new_tab = new_tab_info.value
        expect(new_tab).to_have_url(re.compile(r"^https://store\.faveohelpdesk\.com/?$"))
        _assert_no_old_hosts(new_tab.url, "renew tab URL")
        new_tab.close()
    finally:
        admin_page.unroute("**/api/check-updates")
        _unstub_remote_hosts(admin_page)


@pytest.mark.issue(16171)
def test_check_updates_api_has_no_old_hosts(admin_page: Page):
    """Automates: 'Click here to renew now!' on Check updates opens the Faveo Store (API step)."""
    response = admin_page.request.get("/api/check-updates")
    assert response.status < 500, f"api/check-updates returned {response.status}"
    _assert_no_old_hosts(response.text(), "GET api/check-updates response")


@pytest.mark.issue(16171)
def test_plugins_page_has_no_old_hosts(admin_page: Page):
    """Automates: Plugin Renew action opens my-orders on the Faveo Store (no old host anywhere on /plugins)."""
    response = admin_page.request.get("/plugins")
    assert response.ok, f"/plugins returned {response.status}"
    _assert_no_old_hosts(response.text(), "/plugins page source")

    admin_page.goto("/plugins")
    admin_page.wait_for_load_state("networkidle")
    _assert_no_old_hosts(admin_page.content(), "rendered Plugins page")
    _assert_faveo_links_point_to_store(admin_page)


def _plugin_rows(payload):
    """Return the list of plugin rows inside the GET getplugin response (paginated under data)."""
    node = payload.get("data") if isinstance(payload, dict) else None
    while isinstance(node, dict):
        if isinstance(node.get("data"), list):
            return node["data"]
        node = node.get("data")
    return node if isinstance(node, list) else None


@pytest.mark.issue(16171)
def test_plugin_renew_opens_store_my_orders(admin_page: Page):
    """Automates: Plugin Renew action opens my-orders on the Faveo Store.

    The expired-license precondition is reproduced by taking the real GET getplugin response and
    marking the first installed plugin license_status 0, which makes PluginsName.vue offer Renew.
    """
    state = {"name": None}

    def expire_first_plugin(route):
        real = route.fetch()
        payload = real.json()
        rows = _plugin_rows(payload)
        if rows:
            rows[0]["license_status"] = 0
            rows[0]["is_update"] = 0
            state["name"] = rows[0].get("display_name") or rows[0].get("name")
        route.fulfill(response=real, body=json.dumps(payload), content_type="application/json")

    admin_page.route("**/getplugin**", expire_first_plugin)
    _stub_remote_hosts(admin_page)
    try:
        admin_page.goto("/plugins")
        admin_page.wait_for_load_state("networkidle")
        if state["name"] is None:
            pytest.skip("No plugin is installed, so there is no plugin row to renew")

        expect(admin_page.get_by_text("License has expired for").first).to_be_visible(timeout=30000)
        renew = admin_page.get_by_role("link", name=re.compile(r"^\s*renew\s*$", re.IGNORECASE)).first
        expect(renew).to_be_visible()

        with admin_page.context.expect_page() as new_tab_info:
            renew.click()
        new_tab = new_tab_info.value
        expect(new_tab).to_have_url(re.compile(r"^https://store\.faveohelpdesk\.com/my-orders/?$"))
        _assert_no_old_hosts(new_tab.url, "plugin renew tab URL")
        new_tab.close()
    finally:
        admin_page.unroute("**/getplugin**")
        _unstub_remote_hosts(admin_page)


@pytest.mark.issue(16171)
def test_check_updates_still_loads(admin_page: Page):
    """Automates: Check updates still works after the URL change (regression)."""
    admin_page.goto("/check-updates")
    expect(admin_page.locator("#current_version_tile")).to_be_visible(timeout=30000)
