import re

import pytest
from playwright.sync_api import Page, expect

DASHBOARD_PATH = "/panel/dashboard"
ACTIVE = re.compile(r"\bactive\b")

# Returns a fingerprint of the glyph a sidebar item draws: the SVG path data for
# Material icons (NavIcon.vue .nav-ico-line), or the class list for a Font Awesome fallback.
GLYPH_JS = """
el => {
    const svg = el.querySelector('svg.nav-ico-line, svg.nav-ico-thin, svg');
    if (svg) {
        return Array.from(svg.querySelectorAll('path')).map(p => p.getAttribute('d')).join('|');
    }
    const i = el.querySelector('i');
    return i ? i.className : '';
}
"""


def _open_rail(page: Page):
    page.goto(DASHBOARD_PATH)
    rail = page.locator("nav#sidebar")
    dashboard = rail.get_by_role("link", name="Dashboard", exact=True)
    expect(dashboard).to_be_visible()
    return rail, dashboard


def _rmm_item(rail):
    rmm = rail.locator("[aria-label='RMM']")
    if rmm.count() == 0:
        pytest.skip("RMM item not in the rail: plugin disabled or user lacks access_rmm")
    expect(rmm.first).to_be_visible()
    return rmm.first


def _glyph(locator):
    return locator.evaluate(GLYPH_JS)


def _nav_items(page: Page):
    response = page.request.get("/api/agent/navigation")
    assert response.ok, f"GET /api/agent/navigation returned {response.status}"
    categories = response.json()["data"]
    return categories, [nav for category in categories for nav in (category.get("navigations") or [])]


def _rail_clashes(rail, rmm_glyph):
    items = rail.locator(".sidebar-nav[aria-label]")
    clashes = []
    for index in range(items.count()):
        item = items.nth(index)
        name = item.get_attribute("aria-label")
        if name == "RMM":
            continue
        if _glyph(item) == rmm_glyph:
            clashes.append(name)
    return clashes


@pytest.mark.issue(16604)
def test_rmm_rail_icon_differs_from_dashboard(admin_page: Page):
    """Automates: RMM icon in the agent sidebar rail is different from the Dashboard icon."""
    rail, dashboard = _open_rail(admin_page)
    rmm = _rmm_item(rail)

    dashboard_glyph = _glyph(dashboard)
    rmm_glyph = _glyph(rmm)

    assert dashboard_glyph, "Dashboard rail item draws no icon"
    assert rmm_glyph, "RMM rail item draws no icon"
    assert rmm_glyph != dashboard_glyph, (
        "RMM rail item draws the same icon as Dashboard"
    )


@pytest.mark.issue(16604)
def test_dashboard_rail_item_name_and_icon_class(admin_page: Page):
    """Automates steps 2 and 5 of: RMM icon in the agent sidebar rail is different from the Dashboard icon."""
    rail, dashboard = _open_rail(admin_page)
    # the rail's tooltip and accessible name both come from navigation.name
    expect(dashboard).to_have_attribute("aria-label", "Dashboard")
    assert _glyph(dashboard), "Dashboard rail item draws no icon"

    _, items = _nav_items(admin_page)
    dashboard_items = [nav for nav in items if nav.get("name") == "Dashboard"]
    assert dashboard_items, "Dashboard navigation item missing from api/agent/navigation"
    assert dashboard_items[0].get("iconClass") == "fas fa-tachometer-alt"

    rmm_items = [nav for nav in items if nav.get("name") == "RMM"]
    if rmm_items:
        rmm = _rmm_item(rail)
        assert _glyph(rmm) != _glyph(dashboard), "RMM is drawn with the Dashboard glyph"


@pytest.mark.issue(16604)
def test_rmm_rail_icon_is_unique_in_rail(admin_page: Page):
    """Automates: RMM rail icon is not shared with any other rail item."""
    rail, _ = _open_rail(admin_page)
    rmm = _rmm_item(rail)
    rmm_glyph = _glyph(rmm)

    clashes = _rail_clashes(rail, rmm_glyph)
    assert clashes == [], f"RMM rail icon is also used by: {clashes}"


@pytest.mark.issue(16604)
def test_rmm_rail_icon_names_and_uniqueness_survive_reload(admin_page: Page):
    """Automates steps 2 and 4 of: RMM rail icon is not shared with any other rail item."""
    rail, _ = _open_rail(admin_page)
    rmm = _rmm_item(rail)
    before = _glyph(rmm)

    items = rail.locator(".sidebar-nav[aria-label]")
    for index in range(items.count()):
        name = (items.nth(index).get_attribute("aria-label") or "").strip()
        assert name, f"rail item {index} has no name for its tooltip"

    admin_page.reload()
    rail = admin_page.locator("nav#sidebar")
    expect(rail.get_by_role("link", name="Dashboard", exact=True)).to_be_visible()
    rmm_after = rail.locator("[aria-label='RMM']").first
    expect(rmm_after).to_be_visible()
    after = _glyph(rmm_after)

    assert after == before, "RMM rail icon changed after a reload"
    clashes = _rail_clashes(rail, after)
    assert clashes == [], f"After reload the RMM rail icon is also used by: {clashes}"


@pytest.mark.issue(16604)
def test_rmm_expanded_panel_row_icon_differs_from_dashboard(admin_page: Page):
    """Automates: RMM row in the expanded sidebar panel shows a different icon from Dashboard."""
    rail, _ = _open_rail(admin_page)
    rail_rmm_glyph = _glyph(_rmm_item(rail))

    admin_page.get_by_role("button", name="Open navigation menu").click()
    panel = admin_page.locator("nav#sidebar-expanded")
    expect(panel).to_be_visible()

    dashboard_row = panel.get_by_role("link", name="Dashboard", exact=True)
    rmm_row = panel.get_by_role("link", name="RMM", exact=True)
    expect(dashboard_row).to_be_visible()
    expect(rmm_row).to_be_visible()

    dashboard_glyph = _glyph(dashboard_row)
    rmm_glyph = _glyph(rmm_row)
    assert rmm_glyph, "RMM row draws no icon"
    assert rmm_glyph != dashboard_glyph, "RMM row in the expanded panel uses the Dashboard icon"
    assert rmm_glyph == rail_rmm_glyph, "RMM row icon does not match the RMM rail icon"

    viewport = admin_page.viewport_size or {"width": 1280, "height": 720}
    admin_page.mouse.click(viewport["width"] - 40, viewport["height"] - 40)
    expect(panel).to_be_hidden()


@pytest.mark.issue(16604)
def test_agent_without_rmm_access_has_no_rmm_item(agent_page: Page):
    """Automates: Agent without RMM access sees no RMM item, and the Dashboard icon is unchanged."""
    _, items = _nav_items(agent_page)
    if any(nav.get("name") == "RMM" for nav in items):
        pytest.skip("The test agent has RMM access; this case needs an agent without access_rmm")

    dashboard_items = [nav for nav in items if nav.get("name") == "Dashboard"]
    assert dashboard_items, "Dashboard navigation item missing"
    assert dashboard_items[0].get("iconClass") == "fas fa-tachometer-alt"

    rail, dashboard = _open_rail(agent_page)
    assert _glyph(dashboard), "Dashboard rail item draws no icon"
    expect(rail.locator("[aria-label='RMM']")).to_have_count(0)


@pytest.mark.issue(16604)
def test_rmm_navigation_api_has_icon_and_children(admin_page: Page):
    """Automates the API step of: RMM rail item still opens the Devices view (navigation data intact)."""
    _, items = _nav_items(admin_page)
    rmm = [nav for nav in items if nav.get("name") == "RMM"]
    if not rmm:
        pytest.skip("RMM navigation not returned: plugin disabled or user lacks access_rmm")
    dashboard = [nav for nav in items if nav.get("name") == "Dashboard"]
    assert dashboard, "Dashboard navigation item missing"

    rmm_icon = rmm[0].get("iconClass") or ""
    assert rmm_icon.strip(), "RMM navigation item has no icon class"
    assert rmm_icon != dashboard[0].get("iconClass"), "RMM uses the Dashboard icon class"

    child_names = [child.get("name") for child in (rmm[0].get("children") or [])]
    for expected in ("All Devices", "Pending Approval", "Alert Center"):
        assert expected in child_names, f"RMM child '{expected}' missing: {child_names}"


@pytest.mark.issue(16604)
def test_rmm_rail_link_opens_devices(admin_page: Page):
    """Automates: RMM rail item still opens the Devices view and highlights correctly."""
    rail, dashboard = _open_rail(admin_page)
    rmm = _rmm_item(rail)

    rmm.click()
    expect(admin_page).to_have_url(re.compile(r"/rmm/devices"))
    expect(rail.locator("[aria-label='RMM']").first).to_have_class(ACTIVE)

    rail.get_by_role("link", name="Dashboard", exact=True).click()
    expect(admin_page).to_have_url(re.compile(r"/dashboard"))


@pytest.mark.issue(16604)
def test_rmm_rail_highlight_across_rmm_views(admin_page: Page):
    """Automates steps 2-4 of: RMM rail item still opens the Devices view and highlights correctly."""
    rail, _ = _open_rail(admin_page)
    _rmm_item(rail).click()
    expect(admin_page).to_have_url(re.compile(r"/rmm/devices"))

    rmm = rail.locator("[aria-label='RMM']").first
    dashboard = rail.get_by_role("link", name="Dashboard", exact=True)
    expect(rmm).to_have_class(ACTIVE)
    expect(dashboard).not_to_have_class(ACTIVE)

    for path in ("/rmm/devices/pending", "/rmm/monitoring/alerts"):
        admin_page.goto(path)
        expect(admin_page).to_have_url(re.compile(re.escape(path)))
        rmm = admin_page.locator("nav#sidebar [aria-label='RMM']").first
        expect(rmm).to_be_visible()
        expect(rmm).to_have_class(ACTIVE)

    rail = admin_page.locator("nav#sidebar")
    rail.get_by_role("link", name="Dashboard", exact=True).click()
    expect(admin_page).to_have_url(re.compile(r"/dashboard"))
    dashboard = rail.get_by_role("link", name="Dashboard", exact=True)
    expect(dashboard).to_have_class(ACTIVE)
    rmm = rail.locator("[aria-label='RMM']").first
    expect(rmm).not_to_have_class(ACTIVE)
    assert _glyph(rmm) != _glyph(dashboard), "RMM icon matches the Dashboard icon"
