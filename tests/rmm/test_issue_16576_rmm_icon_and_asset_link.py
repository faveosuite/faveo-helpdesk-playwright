import re
import uuid

import pytest
from playwright.sync_api import Page, expect


# Returns what the sidebar actually draws for one entry: the Material SVG path data
# when the icon is mapped (NavIcon.vue), otherwise the Font Awesome class list.
ICON_SIGNATURE_JS = """
el => {
  const svg = el.querySelector('svg.nav-ico-line') || el.querySelector('svg');
  if (svg) {
    return Array.from(svg.querySelectorAll('path')).map(p => p.getAttribute('d')).join('|');
  }
  const i = el.querySelector('i');
  return i ? i.className : '';
}
"""

JSON_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


def _sidebar_entry(page: Page, name: str):
    return page.get_by_role("link", name=name, exact=True).or_(
        page.get_by_role("button", name=name, exact=True)
    ).first


def _rail_entry(page: Page, name: str):
    # Rail items are .sidebar-nav elements carrying aria-label (Navigation.vue / NavigationLayout.vue);
    # the expanded overlay is nav#sidebar-expanded and the topnav hamburger is #btn-mobile-menu.
    return page.locator(
        f'nav:not(#sidebar-expanded) .sidebar-nav[aria-label="{name}"]:not(#btn-mobile-menu)'
    ).first


def _expanded_entry(page: Page, name: str):
    panel = page.locator("#sidebar-expanded")
    return panel.get_by_role("link", name=name, exact=True).or_(
        panel.get_by_role("button", name=name, exact=True)
    ).first


def _csrf(page: Page) -> str:
    return page.locator('meta[name="csrf-token"]').first.get_attribute("content") or ""


def _post_headers(page: Page) -> dict:
    headers = dict(JSON_HEADERS)
    headers["X-CSRF-TOKEN"] = _csrf(page)
    return headers


@pytest.mark.issue(16576)
def test_rmm_menu_icon_differs_from_dashboard_icon(admin_page: Page):
    """Automates: RMM sidebar icon is different from the Dashboard icon in the agent panel."""
    admin_page.goto("/panel/dashboard")

    dashboard = _sidebar_entry(admin_page, "Dashboard")
    rmm = _sidebar_entry(admin_page, "RMM")
    expect(dashboard).to_be_visible()
    expect(rmm).to_be_visible()

    dashboard_icon = dashboard.evaluate(ICON_SIGNATURE_JS)
    rmm_icon = rmm.evaluate(ICON_SIGNATURE_JS)

    assert dashboard_icon, "Dashboard entry renders no icon"
    assert rmm_icon, "RMM entry renders no icon"
    assert dashboard_icon != rmm_icon, (
        "RMM menu icon is identical to the Dashboard icon "
        "(fa-gauge-high and fa-tachometer-alt both map to the same 'speed' glyph)"
    )


@pytest.mark.issue(16576)
def test_rmm_and_dashboard_navigation_highlight(admin_page: Page):
    """Automates: RMM sidebar icon is different from the Dashboard icon in the agent panel (steps 3-4: click RMM, then Dashboard)."""
    admin_page.goto("/panel/dashboard")

    rmm = _rail_entry(admin_page, "RMM")
    dashboard = _rail_entry(admin_page, "Dashboard")
    expect(rmm).to_be_visible()
    expect(dashboard).to_be_visible()

    rmm.click()
    expect(admin_page).to_have_url(re.compile(r"/rmm/devices"))
    expect(rmm).to_have_class(re.compile(r"\bactive\b"))
    expect(dashboard).not_to_have_class(re.compile(r"\bactive\b"))

    dashboard.click()
    expect(admin_page).to_have_url(re.compile(r"/dashboard"))
    expect(dashboard).to_have_class(re.compile(r"\bactive\b"))
    expect(rmm).not_to_have_class(re.compile(r"\bactive\b"))

    assert dashboard.evaluate(ICON_SIGNATURE_JS) != rmm.evaluate(ICON_SIGNATURE_JS), (
        "After navigating back, the RMM and Dashboard icons are still identical"
    )


@pytest.mark.issue(16576)
def test_icons_differ_in_expanded_and_collapsed_sidebar(admin_page: Page):
    """Automates: RMM sidebar icon is different from the Dashboard icon in the agent panel (step 5: expand and collapse the sidebar)."""
    admin_page.goto("/panel/dashboard")

    admin_page.get_by_role("button", name="Open navigation menu").click()
    expanded = admin_page.locator("#sidebar-expanded")
    expect(expanded).to_be_visible()

    exp_dashboard = _expanded_entry(admin_page, "Dashboard")
    exp_rmm = _expanded_entry(admin_page, "RMM")
    expect(exp_dashboard).to_be_visible()
    expect(exp_rmm).to_be_visible()
    assert exp_dashboard.evaluate(ICON_SIGNATURE_JS) != exp_rmm.evaluate(ICON_SIGNATURE_JS), (
        "In the expanded sidebar the RMM icon is identical to the Dashboard icon"
    )

    admin_page.get_by_role("button", name="Collapse navigation sidebar").click()
    expect(expanded).to_be_hidden()

    rail_dashboard = _rail_entry(admin_page, "Dashboard")
    rail_rmm = _rail_entry(admin_page, "RMM")
    expect(rail_dashboard).to_be_visible()
    expect(rail_rmm).to_be_visible()
    assert rail_dashboard.evaluate(ICON_SIGNATURE_JS) != rail_rmm.evaluate(ICON_SIGNATURE_JS), (
        "In the collapsed (icon-only) sidebar the RMM icon is identical to the Dashboard icon"
    )


@pytest.mark.issue(16576)
def test_link_asset_rejects_non_integer_asset_id(admin_page: Page):
    """Automates: link-asset rejects an invalid or missing asset_id (non-integer and missing cases)."""
    admin_page.goto("/panel/rmm/devices")
    headers = _post_headers(admin_page)
    device_uuid = str(uuid.uuid4())

    bad = admin_page.request.post(
        f"/api/rmm/devices/{device_uuid}/link-asset",
        data={"asset_id": "abc"},
        headers=headers,
    )
    assert bad.status == 422, bad.text()
    assert "asset_id" in bad.text()

    missing = admin_page.request.post(
        f"/api/rmm/devices/{device_uuid}/link-asset",
        data={},
        headers=headers,
    )
    assert missing.status == 422, missing.text()
    assert "asset_id" in missing.text()


@pytest.mark.issue(16576)
def test_link_asset_rejects_unknown_asset(admin_page: Page):
    """Automates: link-asset rejects an invalid or missing asset_id (asset that does not exist)."""
    admin_page.goto("/panel/rmm/devices")
    resp = admin_page.request.post(
        f"/api/rmm/devices/{uuid.uuid4()}/link-asset",
        data={"asset_id": 999999999},
        headers=_post_headers(admin_page),
    )
    assert resp.status == 422, resp.text()
    assert "asset_id" in resp.text()


@pytest.mark.issue(16576)
def test_link_asset_unknown_device_returns_device_not_found(admin_page: Page):
    """Automates: link-asset rejects an invalid or missing asset_id (valid asset, unknown device uuid)."""
    admin_page.goto("/panel/rmm/devices")

    search = admin_page.request.get("/api/rmm/assets", params={"q": ""}, headers=JSON_HEADERS)
    assert search.status == 200, search.text()
    body = search.json()
    payload = body.get("data", body) if isinstance(body, dict) else {}
    assets = payload.get("assets", []) if isinstance(payload, dict) else []
    if not assets:
        pytest.skip("No ServiceDesk asset exists to use as a valid asset_id")
    asset_id = assets[0]["id"]

    unknown_uuid = str(uuid.uuid4())
    resp = admin_page.request.post(
        f"/api/rmm/devices/{unknown_uuid}/link-asset",
        data={"asset_id": asset_id},
        headers=_post_headers(admin_page),
    )
    assert resp.status >= 400, resp.text()
    assert "Device not found." in resp.text()


@pytest.mark.issue(16576)
def test_rmm_overview_requires_sign_in(page: Page):
    """Automates: RMM menu is hidden for an agent without access_rmm (API step: unauthenticated call is refused)."""
    resp = page.request.get(
        "/api/rmm/overview",
        headers=JSON_HEADERS,
        max_redirects=0,
    )
    assert resp.status != 200, "RMM overview must not be served to a visitor who is not signed in"


@pytest.mark.issue(16576)
def test_rmm_devices_and_overview_still_work(admin_page: Page):
    """Automates: Dashboard widgets for RMM and Live Chat (regression: RMM overview and device list still load)."""
    resp = admin_page.request.get("/api/rmm/overview", headers=JSON_HEADERS)
    assert resp.status == 200, resp.text()

    admin_page.goto("/panel/rmm/devices")
    expect(admin_page).to_have_url(re.compile(r"/rmm/devices"))
    expect(_sidebar_entry(admin_page, "RMM")).to_be_visible()


@pytest.mark.issue(16576)
def test_dashboard_loads_and_rmm_overview_has_fleet_data(admin_page: Page):
    """Automates: Dashboard widgets for RMM and Live Chat (steps 1 and 4: dashboard loads, overview returns fleet data)."""
    admin_page.goto("/panel/dashboard")
    expect(admin_page).to_have_url(re.compile(r"/dashboard"))
    expect(_sidebar_entry(admin_page, "Dashboard")).to_be_visible()

    resp = admin_page.request.get("/api/rmm/overview", headers=JSON_HEADERS)
    assert resp.status == 200, resp.text()
    body = resp.json()
    data = body.get("data", body)
    for key in ("total", "online", "offline", "pending", "active_alerts",
                "patch_compliance", "health_distribution", "unhealthy_devices"):
        assert key in data, f"overview response is missing '{key}'"
    assert isinstance(data["total"], int)
    assert data["active_alerts"] == data["crit_alerts"] + data["warn_alerts"]
    for bucket in ("healthy", "good", "fair", "poor", "critical"):
        assert bucket in data["health_distribution"]
    assert 0 <= data["patch_compliance"]["pct"] <= 100
