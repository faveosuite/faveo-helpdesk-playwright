import os
import re

import pytest
from playwright.sync_api import Page, expect

ADMIN_HOME = "/admin/home"


def _toggle(page: Page):
    # #btn-mobile-menu is the single sidebar toggle in the top bar (AgentNavbar.vue)
    return page.locator("#btn-mobile-menu")


def _expanded_panel(page: Page):
    # labelled panel, v-show="sidebarExpanded" (NavigationLayout.vue)
    return page.locator("#sidebar-expanded")


def _rail(page: Page):
    # always-visible icon rail on desktop (NavigationLayout.vue)
    return page.locator("nav#sidebar")


def _open_admin_home(page: Page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(ADMIN_HOME)
    expect(_rail(page)).to_be_visible()
    expect(_toggle(page)).to_be_visible()


def _ensure_collapsed(page: Page):
    if _expanded_panel(page).is_visible():
        _toggle(page).click()
    expect(_expanded_panel(page)).to_be_hidden()


def _home_tiles(page: Page):
    # Admin Panel home: one <section id="section-..."> per group, each card is a router-link (AdminSettings.vue)
    return page.locator("#main-content section[id^='section-'] a[href]")


def _install_base(page: Page) -> str:
    # the address the suite is configured with, read back from the page itself
    return page.url.split(ADMIN_HOME)[0]


def _login_admin(page: Page):
    # ids from the standard login form used by the existing browser tests (tests/Browser/Auth/TwoFactorLoginTest.php)
    page.goto("/auth/login")
    page.locator("#login_form_user_name").fill(os.environ["FAVEO_ADMIN_USERNAME"])
    page.locator("#login_form_password").fill(os.environ["FAVEO_ADMIN_PASSWORD"])
    page.locator("#default-login-button").click()
    expect(page).not_to_have_url(re.compile(r"/auth/login"))


@pytest.mark.issue(16566)
def test_toggle_opens_and_closes_expanded_sidebar(admin_page: Page):
    """Automates: The menu (☰) button in the top bar opens and closes the full-label sidebar on the Admin Panel."""
    _open_admin_home(admin_page)
    toggle = _toggle(admin_page)
    panel = _expanded_panel(admin_page)

    expect(panel).to_be_hidden()
    expect(toggle).to_have_attribute("aria-label", "Open navigation menu")
    expect(toggle).to_have_attribute("aria-expanded", "false")

    toggle.click()
    expect(panel).to_be_visible()
    expect(toggle).to_have_attribute("aria-label", "Collapse navigation sidebar")
    expect(toggle).to_have_attribute("aria-expanded", "true")

    toggle.click()
    expect(panel).to_be_hidden()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(_rail(admin_page)).to_be_visible()


@pytest.mark.issue(16566)
def test_toggle_panel_layout_overlay_and_outside_click(admin_page: Page):
    """Automates: The menu (☰) button in the top bar opens and closes the full-label sidebar on the Admin Panel (title, width, headings, labels, content not moved, outside click)."""
    _open_admin_home(admin_page)
    _ensure_collapsed(admin_page)
    expect(admin_page.get_by_text("Admin Panel").first).to_be_visible()

    main = admin_page.locator("#main-content")
    before = main.bounding_box()
    assert before is not None

    _toggle(admin_page).click()
    panel = _expanded_panel(admin_page)
    expect(panel).to_be_visible()

    box = panel.bounding_box()
    assert box is not None
    assert 250 <= box["width"] <= 296, box

    # group headings are printed in capitals
    heading = panel.locator("p").first
    expect(heading).to_be_visible()
    heading_text = heading.inner_text().strip()
    assert heading_text and heading_text == heading_text.upper()

    # entries carry a visible label
    entry = panel.locator("a[href]").first
    expect(entry).to_be_visible()
    expect(entry).to_have_text(re.compile(r"\S"))

    # the panel overlays: the content column has not moved
    after = main.bounding_box()
    assert after is not None
    assert abs(after["x"] - before["x"]) < 1 and abs(after["width"] - before["width"]) < 1

    _toggle(admin_page).click()
    expect(panel).to_be_hidden()
    expect(admin_page).to_have_url(re.compile(r"/admin/home"))

    # a click outside the panel closes it
    _toggle(admin_page).click()
    expect(panel).to_be_visible()
    admin_page.get_by_placeholder("Search settings").click()
    expect(panel).to_be_hidden()


@pytest.mark.issue(16566)
def test_expanded_state_is_remembered_after_reload(admin_page: Page):
    """Automates: Enhancement: the expanded or collapsed state is remembered after a page reload and in a new session (reload part)."""
    _open_admin_home(admin_page)
    toggle = _toggle(admin_page)
    panel = _expanded_panel(admin_page)

    toggle.click()
    expect(panel).to_be_visible()

    try:
        admin_page.reload()
        expect(_rail(admin_page)).to_be_visible()
        # requested behaviour: the chosen expanded state survives a reload
        expect(_expanded_panel(admin_page)).to_be_visible()
        expect(_toggle(admin_page)).to_have_attribute("aria-expanded", "true")
    finally:
        # leave the sidebar collapsed, as it was found
        if _expanded_panel(admin_page).is_visible():
            _toggle(admin_page).click()
            expect(_expanded_panel(admin_page)).to_be_hidden()


@pytest.mark.issue(16566)
def test_collapsed_state_is_remembered_after_reload(admin_page: Page):
    """Automates: Enhancement: the expanded or collapsed state is remembered after a page reload (collapsed part)."""
    _open_admin_home(admin_page)
    toggle = _toggle(admin_page)

    # make sure the panel is collapsed, whatever state was stored before
    if _expanded_panel(admin_page).is_visible():
        toggle.click()
    expect(_expanded_panel(admin_page)).to_be_hidden()

    admin_page.reload()
    expect(_rail(admin_page)).to_be_visible()
    expect(_expanded_panel(admin_page)).to_be_hidden()


@pytest.mark.issue(16566)
def test_expanded_state_is_remembered_after_sign_out_and_sign_in(admin_page: Page):
    """Automates: Enhancement: the expanded or collapsed state is remembered after a page reload and in a new session (sign out and sign in again)."""
    _open_admin_home(admin_page)
    base = _install_base(admin_page)

    # a separate browser session, so signing out does not end the shared admin fixture's session
    context = admin_page.context.browser.new_context(base_url=base)
    page = context.new_page()
    try:
        page.set_viewport_size({"width": 1440, "height": 900})
        _login_admin(page)
        page.goto(ADMIN_HOME)
        expect(_toggle(page)).to_be_visible()
        _ensure_collapsed(page)

        _toggle(page).click()
        expect(_expanded_panel(page)).to_be_visible()

        # sign out from the profile menu in the top bar
        page.get_by_role("button", name="User profile").click()
        page.get_by_role("button", name="Logout").click()
        expect(page).not_to_have_url(re.compile(r"/admin/"))

        _login_admin(page)
        page.goto(ADMIN_HOME)
        expect(_rail(page)).to_be_visible()
        # requested behaviour: the last chosen state (expanded) is restored in the new session
        expect(_expanded_panel(page)).to_be_visible()
        expect(_toggle(page)).to_have_attribute("aria-expanded", "true")

        # put it back to collapsed
        _toggle(page).click()
        expect(_expanded_panel(page)).to_be_hidden()
    finally:
        context.close()


@pytest.mark.issue(16566)
def test_expanded_state_kept_when_navigating_between_sections(admin_page: Page):
    """Automates: Enhancement: the expanded sidebar stays open while moving between Admin Panel sections."""
    _open_admin_home(admin_page)
    toggle = _toggle(admin_page)
    panel = _expanded_panel(admin_page)

    toggle.click()
    expect(panel).to_be_visible()

    start_url = admin_page.url
    # a labelled entry in the panel that navigates inside the app (router-link, same tab)
    entry = panel.locator("a[href]:not([target='_blank'])").filter(has_not_text=re.compile(r"^\s*$")).first
    expect(entry).to_be_visible()
    entry.click()

    try:
        expect(admin_page).not_to_have_url(start_url)
        # requested behaviour: the panel stays open after a section is opened
        expect(_expanded_panel(admin_page)).to_be_visible()
    finally:
        if _expanded_panel(admin_page).is_visible():
            _toggle(admin_page).click()
            expect(_expanded_panel(admin_page)).to_be_hidden()


@pytest.mark.issue(16566)
def test_sidebar_state_kept_across_home_tiles_back_and_collapsed(admin_page: Page):
    """Automates: Enhancement: the expanded sidebar stays open while moving between Admin Panel sections (home tile, Back, collapsed over two pages)."""
    _open_admin_home(admin_page)
    _ensure_collapsed(admin_page)
    home_url = admin_page.url

    try:
        _toggle(admin_page).click()
        expect(_expanded_panel(admin_page)).to_be_visible()

        # a tile on the Admin Panel home page
        tile = _home_tiles(admin_page).first
        expect(tile).to_be_visible()
        tile.click()
        expect(admin_page).not_to_have_url(home_url)
        expect(_expanded_panel(admin_page)).to_be_visible()

        # browser Back keeps the state
        admin_page.go_back()
        expect(admin_page).to_have_url(home_url)
        expect(_expanded_panel(admin_page)).to_be_visible()

        # collapse, then open two more admin pages
        _toggle(admin_page).click()
        expect(_expanded_panel(admin_page)).to_be_hidden()

        for index in (1, 2):
            expect(admin_page).to_have_url(home_url)
            next_tile = _home_tiles(admin_page).nth(index)
            expect(next_tile).to_be_visible()
            next_tile.click()
            expect(admin_page).not_to_have_url(home_url)
            expect(_rail(admin_page)).to_be_visible()
            expect(_expanded_panel(admin_page)).to_be_hidden()
            admin_page.go_back()
    finally:
        admin_page.goto(ADMIN_HOME)
        _ensure_collapsed(admin_page)


@pytest.mark.issue(16566)
def test_collapsed_rail_icons_have_names(admin_page: Page):
    """Automates: Collapsed sidebar: each icon can be identified by tooltip or flyout (accessible-name part)."""
    _open_admin_home(admin_page)
    expect(_expanded_panel(admin_page)).to_be_hidden()

    icons = _rail(admin_page).locator(".sidebar-nav")
    expect(icons.first).to_be_visible()
    count = icons.count()
    assert count > 0
    for index in range(count):
        expect(icons.nth(index)).to_have_attribute("aria-label", re.compile(r"\S"))


@pytest.mark.issue(16566)
def test_collapsed_rail_tooltip_flyout_and_keyboard(admin_page: Page):
    """Automates: Collapsed sidebar: each icon can be identified by tooltip or flyout (tooltip, flyout, focus, flyout click)."""
    _open_admin_home(admin_page)
    _ensure_collapsed(admin_page)
    rail = _rail(admin_page)

    # a leaf icon (no sub-items) shows its name in a tooltip (v-tooltip, floating-vue)
    leaf = rail.locator("a.sidebar-nav").first
    expect(leaf).to_be_visible()
    leaf_name = leaf.get_attribute("aria-label")
    assert leaf_name
    leaf.hover()
    tooltip = admin_page.locator(".v-popper--theme-tooltip .v-popper__inner").filter(has_text=leaf_name)
    expect(tooltip.first).to_be_visible()

    # a parent icon opens a flyout on hover
    parent = rail.locator("button[data-rail-parent]").first
    expect(parent).to_be_visible()
    parent.hover()
    flyout = admin_page.locator(".nav-submenu-panel").first
    expect(flyout).to_be_visible()
    expect(flyout.locator("a[href]").first).to_be_visible()

    # move away, then reach the parent by keyboard focus: the flyout opens on focus
    admin_page.get_by_placeholder("Search settings").hover()
    expect(admin_page.locator(".nav-submenu-panel")).to_have_count(0)
    parent.focus()
    expect(parent).to_be_focused()
    flyout = admin_page.locator(".nav-submenu-panel").first
    expect(flyout).to_be_visible()

    # clicking an entry in the flyout opens that page and closes the flyout
    start_url = admin_page.url
    target = flyout.locator("a[href]").first
    expect(target).to_be_visible()
    target.click()
    expect(admin_page).not_to_have_url(start_url)
    expect(admin_page.locator(".nav-submenu-panel")).to_have_count(0)


@pytest.mark.issue(16566)
def test_small_screen_sidebar_is_a_drawer(admin_page: Page):
    """Automates: Small screen: the sidebar works as a drawer and does not cover content permanently."""
    admin_page.set_viewport_size({"width": 375, "height": 800})
    admin_page.goto(ADMIN_HOME)
    toggle = _toggle(admin_page)
    expect(toggle).to_be_visible()
    expect(_rail(admin_page)).to_be_hidden()

    if _expanded_panel(admin_page).is_visible():
        toggle.click()
    expect(_expanded_panel(admin_page)).to_be_hidden()

    toggle.click()
    expect(_expanded_panel(admin_page)).to_be_visible()

    toggle.click()
    expect(_expanded_panel(admin_page)).to_be_hidden()


@pytest.mark.issue(16566)
def test_small_screen_drawer_width_item_outside_and_widen(admin_page: Page):
    """Automates: Small screen: the sidebar works as a drawer and does not cover content permanently (width, item tap, outside tap, widening)."""
    admin_page.set_viewport_size({"width": 375, "height": 800})
    admin_page.goto(ADMIN_HOME)
    toggle = _toggle(admin_page)
    expect(toggle).to_be_visible()
    _ensure_collapsed(admin_page)
    panel = _expanded_panel(admin_page)

    toggle.click()
    expect(panel).to_be_visible()
    box = panel.bounding_box()
    assert box is not None
    assert box["width"] <= 375 * 0.85 + 1, box

    # tapping an item opens the page and closes the drawer
    start_url = admin_page.url
    entry = panel.locator("a[href]:not([target='_blank'])").filter(has_not_text=re.compile(r"^\s*$")).first
    expect(entry).to_be_visible()
    entry.click()
    expect(admin_page).not_to_have_url(start_url)
    expect(panel).to_be_hidden()

    # tapping outside closes it, and the content underneath is usable again
    toggle.click()
    expect(panel).to_be_visible()
    admin_page.mouse.click(370, 400)
    expect(panel).to_be_hidden()
    expect(admin_page.locator("#main-content")).to_be_visible()

    # widening past 768px brings the icon rail back without overlapping the content
    admin_page.set_viewport_size({"width": 1024, "height": 800})
    expect(_rail(admin_page)).to_be_visible()
    rail_box = _rail(admin_page).bounding_box()
    main_box = admin_page.locator("#main-content").bounding_box()
    assert rail_box is not None and main_box is not None
    assert main_box["x"] >= rail_box["x"] + rail_box["width"] - 1, (rail_box, main_box)


@pytest.mark.issue(16566)
def test_agent_panel_toggle_still_works(agent_page: Page):
    """Automates: Agent without admin rights: the sidebar toggle works in the Agent Panel (toggle part)."""
    agent_page.set_viewport_size({"width": 1440, "height": 900})
    agent_page.goto("/panel/dashboard")
    toggle = _toggle(agent_page)
    expect(toggle).to_be_visible()

    if _expanded_panel(agent_page).is_visible():
        toggle.click()
    expect(_expanded_panel(agent_page)).to_be_hidden()

    toggle.click()
    expect(_expanded_panel(agent_page)).to_be_visible()
    toggle.click()
    expect(_expanded_panel(agent_page)).to_be_hidden()


@pytest.mark.issue(16566)
def test_agent_rail_and_admin_navigation_denied(agent_page: Page):
    """Automates: Agent without admin rights: the sidebar toggle works in the Agent Panel and admin navigation is not served (rail, API denial, /admin/home refused)."""
    agent_page.set_viewport_size({"width": 1440, "height": 900})
    agent_page.goto("/panel/dashboard")
    expect(_rail(agent_page)).to_be_visible()
    expect(_rail(agent_page).locator(".sidebar-nav").first).to_be_visible()

    _ensure_collapsed(agent_page)
    _toggle(agent_page).click()
    expect(_expanded_panel(agent_page).locator("a[href]").first).to_be_visible()
    _toggle(agent_page).click()
    expect(_expanded_panel(agent_page)).to_be_hidden()

    # CheckRoleAdmin answers 403 to a signed-in user without the admin panel
    response = agent_page.request.get("/api/admin/navigation", headers={"Accept": "application/json"})
    assert response.status == 403, response.status

    # guardAdmin sends the agent away from the admin panel with an error
    agent_page.goto(ADMIN_HOME)
    expect(agent_page).not_to_have_url(re.compile(r"/admin/home"))
    expect(agent_page).to_have_url(re.compile(r"error="))


@pytest.mark.issue(16566)
def test_admin_navigation_and_tiles_unchanged(admin_page: Page):
    """Automates: Regression: admin menu structure, links and the Admin Panel tiles are unchanged."""
    response = admin_page.request.get("/api/admin/navigation")
    assert response.status == 200
    body = response.json()
    assert isinstance(body.get("data"), list)
    assert len(body["data"]) > 0

    _open_admin_home(admin_page)
    expect(admin_page.get_by_text("Admin Panel").first).to_be_visible()

    _toggle(admin_page).click()
    panel = _expanded_panel(admin_page)
    expect(panel).to_be_visible()
    expect(panel.locator("a[href]").first).to_be_visible()
    _toggle(admin_page).click()
    expect(panel).to_be_hidden()


@pytest.mark.issue(16566)
def test_admin_navigation_groups_tiles_and_rail_match_panel(admin_page: Page):
    """Automates: Regression: admin menu structure, links and the Admin Panel tiles are unchanged (groups hold navigations, tile groups, rail and panel match, no sign-out)."""
    response = admin_page.request.get("/api/admin/navigation")
    assert response.status == 200
    groups = response.json()["data"]
    assert groups
    for group in groups:
        assert isinstance(group.get("navigations"), list), group

    _open_admin_home(admin_page)
    _ensure_collapsed(admin_page)

    # the home page still shows its groups of settings
    section_headings = admin_page.locator("#main-content section[id^='section-'] h2")
    expect(section_headings.first).to_be_visible()
    assert section_headings.count() > 0
    expect(_home_tiles(admin_page).first).to_be_visible()

    # every rail entry is also listed in the labelled panel (labels are cut at 22 characters there)
    rail_names = [
        name for name in _rail(admin_page).locator(".sidebar-nav").evaluate_all(
            "els => els.map(e => e.getAttribute('aria-label') || '')"
        ) if name.strip()
    ]
    assert rail_names

    _toggle(admin_page).click()
    panel = _expanded_panel(admin_page)
    expect(panel).to_be_visible()
    for name in rail_names:
        expect(panel.get_by_text(name.strip()[:20]).first).to_be_attached()

    # sign-out lives in the profile menu, not in the sidebar
    expect(panel.get_by_text("Logout", exact=True)).to_have_count(0)
    expect(panel.get_by_text("Sign Out", exact=True)).to_have_count(0)
    expect(_rail(admin_page).locator("[aria-label='Logout'], [aria-label='Sign Out']")).to_have_count(0)

    _toggle(admin_page).click()
    expect(panel).to_be_hidden()
