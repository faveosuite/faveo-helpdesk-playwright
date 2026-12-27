import json
import re

import pytest
from playwright.sync_api import Page, expect

AUTO_UPDATE_NAME = re.compile(r"^\s*(Enable|Disable) auto-updates\s*$", re.I)
ENABLE_TEXT = re.compile(r"^\s*Enable auto-updates\s*$", re.I)
DISABLE_TEXT = re.compile(r"^\s*Disable auto-updates\s*$", re.I)
SUCCESS_TEXT = "The auto-update setting has been updated successfully."
ROW_BOX = "td input[type='checkbox'][aria-label='Select']"
ENABLED_ROW_BOX = "td input[type='checkbox'][aria-label='Select']:not([disabled])"
DISABLED_ROW_BOX = "td input[type='checkbox'][aria-label='Select'][disabled]"
# Buttons (or role=button links) that are NOT inside a table cell, i.e. not the per-row links.
OUTSIDE_ROW_BUTTONS = "xpath=//*[(self::button or @role='button') and not(ancestor::td)]"


def _open_plugin_list(page: Page):
    page.goto("/admin/plugins")
    table = page.locator("#plugins_list")
    row_boxes = table.locator(ROW_BOX)
    expect(row_boxes.first).to_be_attached(timeout=30000)
    return table, row_boxes


def _row_for(table, path: str):
    return table.locator("tr").filter(has=table.locator(f"td input[type='checkbox'][value='{path}']")).first


def _plugin_state(page: Page, path: str) -> dict:
    response = page.request.get("/getplugin", params={"limit": 100})
    assert response.ok, f"GET /getplugin returned {response.status}"
    plugins = (response.json().get("data") or {}).get("plugin") or []
    for plugin in plugins:
        if plugin.get("path") == path:
            return plugin
    pytest.fail(f"Plugin {path} not returned by /getplugin")


def _open_check_updates(page: Page):
    page.goto("/admin/check-updates")
    select_all = page.locator("#selectAllPlugins")
    empty = page.get_by_text("No Plugin update available")
    expect(select_all.or_(empty).first).to_be_visible(timeout=60000)
    if not select_all.is_visible():
        pytest.skip("No plugin update is available on this system")
    return select_all


@pytest.mark.issue(16605)
def test_plugin_list_offers_bulk_auto_update_action(admin_page: Page):
    """Automates: Plugin list offers a bulk Enable/Disable auto-updates action for selected plugins."""
    table, row_boxes = _open_plugin_list(admin_page)

    enabled_boxes = table.locator(ENABLED_ROW_BOX)
    if enabled_boxes.count() > 0:
        enabled_boxes.first.check()
        expect(enabled_boxes.first).to_be_checked()

    row_count = row_boxes.count()
    auto_update_controls = admin_page.get_by_role("button", name=AUTO_UPDATE_NAME)
    # One link per row exists today; a bulk action adds at least one more control.
    expect(auto_update_controls).not_to_have_count(row_count)
    assert auto_update_controls.count() > row_count, (
        "Only per-row auto-update links exist; no bulk enable/disable auto-updates action is offered"
    )

    if enabled_boxes.count() > 0 and enabled_boxes.first.is_checked():
        enabled_boxes.first.uncheck()


@pytest.mark.issue(16605)
def test_bulk_auto_update_enable_then_disable_on_plugin_list(admin_page: Page):
    """Automates: Plugin list offers a bulk Enable/Disable auto-updates action for selected plugins (steps 2-6: bulk enable, then bulk disable, checking each row and the saved setting)."""
    table, _ = _open_plugin_list(admin_page)
    enabled_boxes = table.locator(ENABLED_ROW_BOX)
    if enabled_boxes.count() < 2:
        pytest.skip("At least two selectable plugins are needed")

    paths = [enabled_boxes.nth(i).get_attribute("value") for i in range(2)]
    originals = {p: bool(_plugin_state(admin_page, p).get("background_update")) for p in paths}

    def select_rows():
        for p in paths:
            box = table.locator(f"td input[type='checkbox'][value='{p}']")
            box.check()
            expect(box).to_be_checked()

    try:
        select_rows()
        bulk_enable = admin_page.locator(OUTSIDE_ROW_BUTTONS).filter(has_text=ENABLE_TEXT).first
        expect(bulk_enable).to_be_visible()
        bulk_enable.click()
        expect(admin_page.get_by_text(SUCCESS_TEXT).first).to_be_visible()
        for p in paths:
            expect(_row_for(table, p).get_by_role("button", name=AUTO_UPDATE_NAME)).to_have_text(DISABLE_TEXT)
            assert bool(_plugin_state(admin_page, p).get("background_update")) is True

        select_rows()
        bulk_disable = admin_page.locator(OUTSIDE_ROW_BUTTONS).filter(has_text=DISABLE_TEXT).first
        expect(bulk_disable).to_be_visible()
        bulk_disable.click()
        expect(admin_page.get_by_text(SUCCESS_TEXT).first).to_be_visible()
        for p in paths:
            expect(_row_for(table, p).get_by_role("button", name=AUTO_UPDATE_NAME)).to_have_text(ENABLE_TEXT)
            assert bool(_plugin_state(admin_page, p).get("background_update")) is False
    finally:
        # Put each plugin back the way it was, through its own row link.
        for p, was_on in originals.items():
            if bool(_plugin_state(admin_page, p).get("background_update")) != was_on:
                link = _row_for(table, p).get_by_role("button", name=AUTO_UPDATE_NAME)
                link.click()
                expect(link).to_have_text(DISABLE_TEXT if was_on else ENABLE_TEXT)


@pytest.mark.issue(16605)
def test_check_updates_page_offers_bulk_auto_update_action(admin_page: Page):
    """Automates: Bulk auto-update action is also available on the System Updates page."""
    select_all = _open_check_updates(admin_page)

    select_all.check()
    expect(admin_page.get_by_label("Deselect All")).to_be_checked()
    update_button = admin_page.get_by_role("button", name="Update Plugin", exact=True)
    expect(update_button).to_be_visible()

    try:
        # This page has no per-row auto-update links, so any such control here is a bulk one.
        expect(admin_page.get_by_role("button", name=AUTO_UPDATE_NAME).first).to_be_visible()
    finally:
        select_all.uncheck()
        expect(admin_page.get_by_label("Select All")).not_to_be_checked()
        expect(update_button).to_have_count(0)


@pytest.mark.issue(16605)
def test_bulk_update_failure_message_fits_scrolls_and_closes(admin_page: Page):
    """Automates: Bulk update result message is readable when several plugins are not updated (fit, scroll and close part; the server answer is replaced by one shaped like the reported message so that no plugin is really updated)."""
    table, _ = _open_plugin_list(admin_page)
    enabled_boxes = table.locator(ENABLED_ROW_BOX)
    if enabled_boxes.count() == 0:
        pytest.skip("No selectable plugin on this system")

    names = [f"Plugin {i:02d}" for i in range(1, 16)]
    message = " ".join(
        f"{n} was not updated. No update is available for it. Check for updates to refresh the list, then try again."
        for n in names
    )
    captured = {}

    def handle(route):
        captured["payload"] = route.request.post_data_json
        route.fulfill(status=400, content_type="application/json",
                      body=json.dumps({"success": False, "message": message}))

    admin_page.route("**/plugin/all/update", handle)
    try:
        enabled_boxes.first.check()
        update_all = admin_page.get_by_role("button", name="Update All Plugins")
        expect(update_all).to_be_visible()
        update_all.click()

        alert = admin_page.locator("#alert")
        expect(alert).to_be_visible()
        assert captured.get("payload", {}).get("plugin"), "No plugin paths were sent"

        box = alert.bounding_box()
        viewport_height = admin_page.evaluate("() => window.innerHeight")
        assert box is not None and box["y"] + box["height"] <= viewport_height, (
            "The notification runs past the bottom of the screen"
        )

        message_box = admin_page.locator("#alert-message")
        message_box.evaluate("el => { el.scrollTop = el.scrollHeight; }")
        reached_end = message_box.evaluate("el => el.scrollTop + el.clientHeight >= el.scrollHeight - 1")
        assert reached_end, "The end of the notification cannot be reached"
        expect(message_box).to_contain_text(names[-1])

        close = admin_page.get_by_role("button", name="Dismiss notification")
        expect(close).to_be_visible()
        close.click()
        expect(alert).to_have_count(0)
    finally:
        admin_page.unroute("**/plugin/all/update")
        if enabled_boxes.first.is_checked():
            enabled_boxes.first.uncheck()


@pytest.mark.issue(16605)
def test_update_plugin_button_is_next_to_select_all(admin_page: Page):
    """Automates: 'Update Plugin' button sits on the same row as the Select/Deselect All checkbox."""
    select_all = _open_check_updates(admin_page)

    select_all.check()
    expect(admin_page.get_by_label("Deselect All")).to_be_checked()
    update_button = admin_page.get_by_role("button", name="Update Plugin", exact=True)
    expect(update_button).to_be_visible()

    button_box = update_button.bounding_box()
    checkbox_box = select_all.bounding_box()
    assert button_box is not None and checkbox_box is not None
    button_centre = button_box["y"] + button_box["height"] / 2
    checkbox_centre = checkbox_box["y"] + checkbox_box["height"] / 2
    try:
        assert abs(button_centre - checkbox_centre) <= button_box["height"] / 2, (
            "'Update Plugin' is not on the same line as the Select/Deselect All checkbox"
        )
    finally:
        select_all.uncheck()
        expect(update_button).to_have_count(0)


@pytest.mark.issue(16605)
def test_plugin_updates_list_does_not_jump_when_deselecting(admin_page: Page):
    """Automates: 'Update Plugin' button sits on the same row as the Select/Deselect All checkbox (step 4: unticking Deselect All does not make the layout jump)."""
    select_all = _open_check_updates(admin_page)
    first_plugin = admin_page.locator("label[for^='plugin-check-']").first

    select_all.check()
    update_button = admin_page.get_by_role("button", name="Update Plugin", exact=True)
    expect(update_button).to_be_visible()
    before = first_plugin.bounding_box()

    select_all.uncheck()
    expect(update_button).to_have_count(0)
    after = first_plugin.bounding_box()

    assert before is not None and after is not None
    assert abs(before["y"] - after["y"]) <= 1, (
        f"The plugin list moved by {before['y'] - after['y']:.0f}px when the Update Plugin button disappeared"
    )


@pytest.mark.issue(16605)
def test_agent_cannot_change_plugin_auto_update(agent_page: Page, admin_page: Page):
    """Automates: Agent without plugin permission cannot change plugin auto-update settings."""
    _, row_boxes = _open_plugin_list(admin_page)
    path = row_boxes.first.get_attribute("value")
    before = bool(_plugin_state(admin_page, path).get("background_update"))

    agent_page.goto("/admin/plugins")
    expect(agent_page).not_to_have_url(re.compile(r"/admin/plugins"))
    expect(agent_page.locator("#plugins_list")).to_have_count(0)

    agent_page.goto("/admin/check-updates")
    agent_page.wait_for_load_state("networkidle")
    expect(agent_page.locator("#selectAllPlugins")).to_have_count(0)
    expect(agent_page.get_by_role("button", name="Update Plugin", exact=True)).to_have_count(0)

    token = agent_page.locator("meta[name='csrf-token']").first.get_attribute("content")
    assert token, "No CSRF token on the agent's page"
    response = agent_page.request.post(
        "/plugin/auto-update-background",
        headers={"X-CSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
        data={"key": path, "enabled": not before},
    )
    assert response.status == 403, f"Expected 403 for an agent, got {response.status}"

    assert bool(_plugin_state(admin_page, path).get("background_update")) == before, (
        "The agent's request changed the plugin's auto-update setting"
    )


@pytest.mark.issue(16605)
def test_disabled_plugins_are_left_out_of_bulk_update(admin_page: Page):
    """Automates: Unlicensed or non-updatable plugins cannot be selected for bulk actions (the update request is intercepted so that nothing is really updated)."""
    table, _ = _open_plugin_list(admin_page)
    disabled_boxes = table.locator(DISABLED_ROW_BOX)
    enabled_boxes = table.locator(ENABLED_ROW_BOX)
    if disabled_boxes.count() == 0 or enabled_boxes.count() == 0:
        pytest.skip("Needs at least one disabled and one selectable plugin row")

    # An unlicensed row's link is greyed out and cannot be clicked, and its checkbox is disabled.
    greyed_links = table.locator("td a[role='button'][aria-disabled='true']")
    for i in range(greyed_links.count()):
        link = greyed_links.nth(i)
        expect(link).to_have_class(re.compile(r"pointer-events-none"))
        row = table.locator("tr").filter(has=link).first
        expect(row.locator(ROW_BOX)).to_be_disabled()

    disabled_paths = [disabled_boxes.nth(i).get_attribute("value") for i in range(disabled_boxes.count())]

    header_box = table.locator("th input[type='checkbox']").first
    header_box.check()
    for i in range(disabled_boxes.count()):
        expect(disabled_boxes.nth(i)).not_to_be_checked()
    expect(enabled_boxes.first).to_be_checked()

    captured = {}

    def handle(route):
        captured["payload"] = route.request.post_data_json
        route.fulfill(status=400, content_type="application/json",
                      body=json.dumps({"success": False, "message": "Intercepted by test"}))

    admin_page.route("**/plugin/all/update", handle)
    try:
        update_all = admin_page.get_by_role("button", name="Update All Plugins")
        expect(update_all).to_be_visible()
        update_all.click()
        expect(admin_page.get_by_text("Intercepted by test").first).to_be_visible()
        sent = (captured.get("payload") or {}).get("plugin") or []
        assert sent, "No plugin paths were sent"
        leaked = [p for p in disabled_paths if p in sent]
        assert not leaked, f"Disabled plugins were sent for update: {leaked}"
    finally:
        admin_page.unroute("**/plugin/all/update")
        if header_box.is_checked():
            header_box.uncheck()


@pytest.mark.issue(16605)
def test_single_plugin_auto_update_toggle_still_works(admin_page: Page):
    """Automates: Single-plugin auto-update toggle still works (regression)."""
    table, _ = _open_plugin_list(admin_page)
    links = table.locator("a[role='button'][aria-disabled='false']").filter(has_text=AUTO_UPDATE_NAME)
    if links.count() == 0:
        pytest.skip("No licensed plugin with an active auto-update link")

    first_row = table.locator("tr").filter(has=links.first).first
    path = first_row.locator(ROW_BOX).get_attribute("value")
    assert path, "Could not read the plugin path from the row"
    row = _row_for(table, path)
    link = row.get_by_role("button", name=AUTO_UPDATE_NAME)

    original = link.inner_text().strip()
    flipped = "Disable auto-updates" if original.lower().startswith("enable") else "Enable auto-updates"

    link.click()
    expect(admin_page.get_by_text(SUCCESS_TEXT).first).to_be_visible()
    expect(link).to_have_text(re.compile(re.escape(flipped), re.I))

    response = admin_page.request.get("/getplugin", params={"limit": 100})
    assert response.ok
    plugins = (response.json().get("data") or {}).get("plugin") or []
    match = [p for p in plugins if p.get("path") == path]
    if match:
        assert bool(match[0].get("background_update")) == flipped.lower().startswith("disable")

    link.click()
    expect(link).to_have_text(re.compile(re.escape(original), re.I))


@pytest.mark.issue(16605)
def test_single_plugin_auto_update_link_style_and_restore(admin_page: Page):
    """Automates: Single-plugin auto-update toggle still works (regression): brand-coloured link, and the saved setting returns to its original value after the second click."""
    table, _ = _open_plugin_list(admin_page)
    links = table.locator("a[role='button'][aria-disabled='false']").filter(has_text=AUTO_UPDATE_NAME)
    if links.count() == 0:
        pytest.skip("No licensed plugin with an active auto-update link")

    path = table.locator("tr").filter(has=links.first).first.locator(ROW_BOX).get_attribute("value")
    link = _row_for(table, path).get_by_role("button", name=AUTO_UPDATE_NAME)
    expect(link).to_have_class(re.compile(r"\btext-brand\b"))
    expect(link).to_have_attribute("aria-disabled", "false")

    original_state = bool(_plugin_state(admin_page, path).get("background_update"))
    original_text = link.inner_text().strip()

    link.click()
    expect(admin_page.get_by_text(SUCCESS_TEXT).first).to_be_visible()
    expect(link).not_to_have_text(re.compile(re.escape(original_text), re.I))
    assert bool(_plugin_state(admin_page, path).get("background_update")) != original_state

    link.click()
    expect(link).to_have_text(re.compile(re.escape(original_text), re.I))
    assert bool(_plugin_state(admin_page, path).get("background_update")) == original_state, (
        "The auto-update setting did not return to its original value"
    )
