import re
import uuid
import pytest
from playwright.sync_api import Page, expect

RANGE = re.compile(r"\d+\s*-\s*\d+\s+of\s+\d+")
FILTER_KEY = "faveo-filter-panel:/tickets"
NEW_EDITOR_IFRAME = "iframe[id*='mini_tinymce_editor_ticket_thread_reply']"
ONE_PIXEL_PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="


def _wide(page: Page):
    page.set_viewport_size({"width": 1440, "height": 900})


def _view_mode(page: Page) -> str:
    res = page.request.get("/ticket-datatable-settings")
    assert res.ok, res.status
    return res.json()["data"]["view"]


def _inbox(page: Page, params: str = "") -> dict:
    res = page.request.get("/api/agent/ticket-list?category=inbox" + params)
    assert res.ok, res.status
    return res.json()["data"]


def _ticket_ids(page: Page) -> list:
    return [t["id"] for t in _inbox(page).get("tickets", [])]


def _stored_filter(page: Page):
    return page.evaluate("(k) => localStorage.getItem(k)", FILTER_KEY)


def _restore_filter(page: Page, value):
    if value is None:
        page.evaluate("(k) => localStorage.removeItem(k)", FILTER_KEY)
    else:
        page.evaluate("([k, v]) => localStorage.setItem(k, v)", [FILTER_KEY, value])


def _set_layout(page: Page, label: str):
    """label is 'List view' or 'Table view' as the Layout menu shows it."""
    page.goto("/tickets")
    trigger = page.locator("#layout-control button[aria-haspopup='menu']")
    expect(trigger).to_be_visible()
    if label in trigger.inner_text():
        return
    trigger.click()
    page.locator("#layout-dropdown").get_by_role("menuitem", name=label).click()
    expect(page.locator("#layout-control button[aria-haspopup='menu']")).to_contain_text(label)


def _open_reply(page: Page, ticket_id):
    page.goto(f"/thread/{ticket_id}")
    switch = page.locator('[data-test-id="replybox-editor-trigger"]').first
    if not switch.is_visible():
        page.get_by_role("button", name="Reply", exact=True).first.click()
    return switch


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _strings(v)


@pytest.mark.issue(16545)
def test_filter_panel_open_state_survives_navigation(agent_page: Page):
    """Automates: Filter panel open on the ticket list stays open after visiting another page (regression)."""
    _wide(agent_page)
    ids = _ticket_ids(agent_page)
    if not ids:
        pytest.skip("needs at least one ticket in the inbox")
    agent_page.goto("/tickets")
    toggle = agent_page.locator("#btn-toggle-filters")
    expect(toggle).to_be_visible()
    was_open = toggle.get_attribute("aria-expanded") == "true"
    if was_open:
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "false")

    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(agent_page.locator("#filter-aside")).to_be_visible()

    agent_page.goto(f"/thread/{ids[0]}")
    agent_page.goto("/tickets")
    expect(agent_page.locator("#btn-toggle-filters")).to_have_attribute("aria-expanded", "true")
    expect(agent_page.locator("#filter-aside")).to_be_visible()

    agent_page.locator("#btn-toggle-filters").click()
    agent_page.reload()
    expect(agent_page.locator("#btn-toggle-filters")).to_have_attribute("aria-expanded", "false")
    expect(agent_page.locator("#filter-aside")).to_be_hidden()

    if was_open:
        agent_page.locator("#btn-toggle-filters").click()
        expect(agent_page.locator("#btn-toggle-filters")).to_have_attribute("aria-expanded", "true")


@pytest.mark.issue(16545)
def test_filter_panel_choice_is_saved_in_local_storage(agent_page: Page):
    """Automates: Filter panel open on the ticket list stays open after visiting another page (steps 4-5, stored value)."""
    _wide(agent_page)
    agent_page.goto("/tickets")
    original = _stored_filter(agent_page)
    toggle = agent_page.locator("#btn-toggle-filters")
    try:
        if toggle.get_attribute("aria-expanded") == "true":
            toggle.click()
            expect(toggle).to_have_attribute("aria-expanded", "false")
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "true")
        assert _stored_filter(agent_page) == "open"

        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        agent_page.reload()
        expect(agent_page.locator("#btn-toggle-filters")).to_have_attribute("aria-expanded", "false")
        assert _stored_filter(agent_page) == "closed"
    finally:
        _restore_filter(agent_page, original)


@pytest.mark.issue(16545)
def test_filter_panel_narrow_screen_choice_not_carried_over(agent_page: Page):
    """Automates: Filter panel state on a narrow screen is not carried to the next visit."""
    _wide(agent_page)
    agent_page.goto("/tickets")
    original = _stored_filter(agent_page)
    try:
        _restore_filter(agent_page, "open")
        agent_page.set_viewport_size({"width": 900, "height": 900})
        agent_page.reload()
        toggle = agent_page.locator("#btn-toggle-filters")
        expect(toggle).to_have_attribute("aria-expanded", "false")
        expect(agent_page.locator("#filter-aside")).to_be_hidden()

        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "true")
        expect(agent_page.locator("#filter-aside")).to_be_visible()
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        assert _stored_filter(agent_page) == "open"

        _wide(agent_page)
        agent_page.reload()
        expect(agent_page.locator("#btn-toggle-filters")).to_have_attribute("aria-expanded", "true")
        expect(agent_page.locator("#filter-aside")).to_be_visible()

        origin = re.match(r"^(https?://[^/]+)", agent_page.url).group(1)
        state = agent_page.context.storage_state()
        fresh = agent_page.context.browser.new_context(
            base_url=origin,
            storage_state={"cookies": state["cookies"], "origins": []},
            viewport={"width": 1440, "height": 900},
        )
        try:
            other = fresh.new_page()
            other.goto("/tickets")
            expect(other.locator("#btn-toggle-filters")).to_have_attribute("aria-expanded", "false")
            expect(other.locator("#filter-aside")).to_be_hidden()
        finally:
            fresh.close()
    finally:
        _restore_filter(agent_page, original)


@pytest.mark.issue(16545)
def test_list_view_page_kept_after_viewing_a_ticket(agent_page: Page):
    """Automates: Returning from a ticket brings the list view back to the same page."""
    _wide(agent_page)
    if _view_mode(agent_page) != "list":
        pytest.skip("agent's ticket layout is not List view")
    ids = _ticket_ids(agent_page)
    if not ids:
        pytest.skip("needs tickets in the inbox")
    agent_page.goto("/tickets")
    next_btn = agent_page.get_by_role("button", name="Next", exact=True)
    expect(next_btn).to_be_visible()
    if next_btn.is_disabled():
        pytest.skip("needs more than one page of tickets")
    range_text = agent_page.get_by_text(RANGE).first
    expect(range_text).to_be_visible()
    first_page = range_text.inner_text().strip()

    next_btn.click()
    expect(range_text).not_to_have_text(first_page)
    second_page = range_text.inner_text().strip()

    agent_page.goto(f"/thread/{ids[0]}")
    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/tickets"))
    expect(agent_page.get_by_text(RANGE).first).to_have_text(second_page)


@pytest.mark.issue(16545)
def test_list_view_page_kept_after_row_click_reload_and_reset_by_per_page(agent_page: Page):
    """Automates: Returning from a ticket brings the list view back to the same page (row click, reload, per-page reset)."""
    _wide(agent_page)
    if _view_mode(agent_page) != "list":
        pytest.skip("agent's ticket layout is not List view")
    agent_page.goto("/tickets")
    next_btn = agent_page.get_by_role("button", name="Next", exact=True)
    expect(next_btn).to_be_visible()
    if next_btn.is_disabled():
        pytest.skip("needs more than one page of tickets")
    range_text = agent_page.get_by_text(RANGE).first
    first_page = range_text.inner_text().strip()
    next_btn.click()
    expect(range_text).not_to_have_text(first_page)
    second_page = range_text.inner_text().strip()

    agent_page.locator("#tickets-expanded .inbox-pop > a").first.click()
    expect(agent_page).to_have_url(re.compile(r"/thread/\d+"))
    agent_page.go_back()
    expect(agent_page.get_by_text(RANGE).first).to_have_text(second_page)

    agent_page.reload()
    expect(agent_page.get_by_text(RANGE).first).to_have_text(second_page)

    per_page = agent_page.locator("#ticket-count > button")
    original_count = per_page.inner_text().strip()
    per_page.click()
    other = "25" if original_count != "25" else "10"
    agent_page.locator("#ticket-count").get_by_role("menuitem", name=other, exact=True).click()
    expect(agent_page.get_by_text(RANGE).first).to_have_text(re.compile(r"^\s*1\s*-"))

    agent_page.locator("#ticket-count > button").click()
    agent_page.locator("#ticket-count").get_by_role("menuitem", name=original_count, exact=True).click()
    expect(agent_page.locator("#ticket-count > button")).to_contain_text(original_count)


@pytest.mark.issue(16545)
def test_table_view_page_kept_after_viewing_a_ticket(agent_page: Page):
    """Automates: Returning from a ticket brings the table view back to the same page."""
    _wide(agent_page)
    original_mode = _view_mode(agent_page)
    ids = _ticket_ids(agent_page)
    if not ids:
        pytest.skip("needs tickets in the inbox")
    try:
        _set_layout(agent_page, "Table view")
        range_text = agent_page.get_by_text(RANGE).first
        expect(range_text).to_be_visible()
        next_btn = agent_page.get_by_role("button", name="Next", exact=True)
        if next_btn.is_disabled():
            pytest.skip("needs more than one page of tickets")
        for _ in range(50):
            if next_btn.is_disabled():
                break
            before = range_text.inner_text().strip()
            next_btn.click()
            expect(range_text).not_to_have_text(before)
        expect(next_btn).to_be_disabled()
        last_page = range_text.inner_text().strip()

        agent_page.goto(f"/thread/{ids[0]}")
        agent_page.go_back()
        expect(agent_page).to_have_url(re.compile(r"/tickets"))
        expect(agent_page.get_by_text(RANGE).first).to_have_text(last_page)

        agent_page.get_by_role("button", name=re.compile(r"refresh", re.I)).first.click()
        expect(agent_page.get_by_text(RANGE).first).to_have_text(last_page)
    finally:
        _set_layout(agent_page, "Table view" if original_mode == "datatable" else "List view")


@pytest.mark.issue(16545)
def test_table_view_sort_is_remembered(agent_page: Page):
    """Automates: Sort order chosen in Table view is kept after a page refresh (API level, plus the wrong-column fallback)."""
    _wide(agent_page)
    original_mode = _view_mode(agent_page)
    try:
        _set_layout(agent_page, "Table view")
        original = _inbox(agent_page)["sort_preferences"]
        try:
            chosen = _inbox(agent_page, "&sort-field=helptopic.name&sort-order=desc")["sort_preferences"]
            assert chosen == {"sort_field": "helptopic.name", "sort_order": "desc"}
            after_refresh = _inbox(agent_page)["sort_preferences"]
            assert after_refresh == {"sort_field": "helptopic.name", "sort_order": "desc"}, after_refresh

            wrong = _inbox(agent_page, "&sort-field=test_wrong_column&sort-order=desc")["sort_preferences"]
            assert wrong["sort_field"] == "updated_at"
        finally:
            _inbox(agent_page, f"&sort-field={original['sort_field']}&sort-order={original['sort_order']}")
    finally:
        _set_layout(agent_page, "Table view" if original_mode == "datatable" else "List view")


@pytest.mark.issue(16545)
def test_list_view_sort_by_kept_after_refresh(agent_page: Page):
    """Automates: Sort By chosen in List view is kept after refresh (regression)."""
    _wide(agent_page)
    if _view_mode(agent_page) != "list":
        pytest.skip("agent's ticket layout is not List view")
    original = _inbox(agent_page)["sort_preferences"]
    try:
        agent_page.goto("/tickets")
        trigger = agent_page.locator("#ticket-sort > button")
        expect(trigger).to_be_visible()
        trigger.click()
        agent_page.locator("#sort-dropdown").get_by_role("menuitem", name="Ticket number").click()
        expect(trigger).to_contain_text("Ticket number")

        agent_page.reload()
        expect(agent_page.locator("#ticket-sort > button")).to_contain_text("Ticket number")
        assert _inbox(agent_page)["sort_preferences"]["sort_field"] == "ticket_number"
    finally:
        _inbox(agent_page, f"&sort-field={original['sort_field']}&sort-order={original['sort_order']}")


@pytest.mark.issue(16545)
def test_list_view_sort_menu_options_and_ascending_order(agent_page: Page):
    """Automates: Sort By chosen in List view is kept after refresh (menu options, Ascending, list order, API)."""
    _wide(agent_page)
    if _view_mode(agent_page) != "list":
        pytest.skip("agent's ticket layout is not List view")
    original = _inbox(agent_page)["sort_preferences"]
    try:
        agent_page.goto("/tickets")
        trigger = agent_page.locator("#ticket-sort > button")
        trigger.click()
        menu = agent_page.locator("#sort-dropdown")
        expect(menu.locator("[data-sort-group='field'] [role='menuitem']")).to_have_count(3)
        expect(menu.locator("[data-sort-group='answered'] [role='menuitem']")).to_have_count(2)
        expect(menu.locator("[data-sort-group='direction'] [role='menuitem']")).to_have_count(2)
        menu.get_by_role("menuitem", name="Ticket number").click()
        expect(trigger).to_contain_text("Ticket number")

        trigger.click()
        agent_page.locator("#sort-dropdown").get_by_role("menuitem", name="Ascending").click()
        expect(trigger).to_contain_text("Ticket number")

        agent_page.reload()
        expect(agent_page.locator("#ticket-sort > button")).to_contain_text("Ticket number")
        data = _inbox(agent_page)
        assert data["sort_preferences"] == {"sort_field": "ticket_number", "sort_order": "asc"}
        numbers = [str(t.get("ticket_number", "")) for t in data.get("tickets", [])]
        assert numbers == sorted(numbers, key=str.casefold), numbers
    finally:
        _inbox(agent_page, f"&sort-field={original['sort_field']}&sort-order={original['sort_order']}")


@pytest.mark.issue(16545)
def test_reply_editor_choice_remembered_on_next_ticket(agent_page: Page):
    """Automates: The reply editor chosen (New or Classic) is remembered for the next ticket."""
    _wide(agent_page)
    ids = _ticket_ids(agent_page)
    if len(ids) < 2:
        pytest.skip("needs at least two tickets in the inbox")

    switch = _open_reply(agent_page, ids[0])
    if not switch.is_visible():
        pytest.skip("reply box configuration does not show the New/Classic switch")
    classic = agent_page.locator("#classic_reply")
    started_classic = classic.count() > 0

    switch.click()
    expect(classic).to_have_count(0 if started_classic else 1)

    switch_b = _open_reply(agent_page, ids[1])
    expect(switch_b).to_be_visible()
    expect(agent_page.locator("#classic_reply")).to_have_count(0 if started_classic else 1)

    switch_b.click()
    expect(agent_page.locator("#classic_reply")).to_have_count(1 if started_classic else 0)


@pytest.mark.issue(16545)
def test_reply_editor_choice_not_applied_to_another_agent(agent_page: Page, admin_page: Page):
    """Automates: The reply editor chosen (New or Classic) is remembered for the next ticket (step 5, a different agent)."""
    _wide(agent_page)
    _wide(admin_page)
    ids = _ticket_ids(agent_page)
    if not ids:
        pytest.skip("needs a ticket the agent can see")

    admin_switch = _open_reply(admin_page, ids[0])
    if not admin_switch.is_visible():
        pytest.skip("reply box configuration does not show the New/Classic switch")
    admin_baseline = admin_page.locator("#classic_reply").count()

    switch = _open_reply(agent_page, ids[0])
    expect(switch).to_be_visible()
    agent_started = agent_page.locator("#classic_reply").count()
    switch.click()
    expect(agent_page.locator("#classic_reply")).to_have_count(0 if agent_started else 1)
    try:
        _open_reply(admin_page, ids[0])
        expect(admin_page.locator('[data-test-id="replybox-editor-trigger"]').first).to_be_visible()
        expect(admin_page.locator("#classic_reply")).to_have_count(admin_baseline)
    finally:
        restore = _open_reply(agent_page, ids[0])
        if agent_page.locator("#classic_reply").count() != agent_started:
            restore.click()
            expect(agent_page.locator("#classic_reply")).to_have_count(agent_started)


@pytest.mark.issue(16545)
def test_pasted_image_shows_inline_in_new_editor_and_in_reply(agent_page: Page):
    """Automates: An image pasted from the clipboard shows inline in the New reply editor (steps 1-4)."""
    _wide(agent_page)
    ids = _ticket_ids(agent_page)
    if not ids:
        pytest.skip("needs a ticket in the inbox")
    ticket_id = ids[0]
    switch = _open_reply(agent_page, ticket_id)
    if switch.is_visible() and agent_page.locator("#classic_reply").count() > 0:
        switch.click()
        expect(agent_page.locator("#classic_reply")).to_have_count(0)
    iframe = agent_page.locator(NEW_EDITOR_IFRAME).first
    expect(iframe).to_be_visible()
    if agent_page.get_by_role("button", name=re.compile(r"image", re.I)).count() == 0:
        pytest.skip("this ticket's reply toolbar has no image tool; use an email ticket")

    frame = iframe.element_handle().content_frame()
    editor = agent_page.frame_locator(NEW_EDITOR_IFRAME).first
    editor.locator("body").click()
    frame.evaluate(
        """(b64) => {
            const bin = atob(b64);
            const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const dt = new DataTransfer();
            dt.items.add(new File([bytes], 'pasted.png', { type: 'image/png' }));
            document.body.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }));
        }""",
        ONE_PIXEL_PNG,
    )
    expect(editor.locator("body img").first).to_be_attached()

    marker = f"paste-check-{uuid.uuid4().hex[:8]}"
    editor.locator("body").press("End")
    agent_page.keyboard.type(" " + marker)
    with agent_page.expect_response(lambda r: r.request.method == "POST" and "reply" in r.url) as posted:
        agent_page.get_by_role("button", name=re.compile(r"^\s*Send\s*$")).first.click()
    assert posted.value.ok, posted.value.status

    res = agent_page.request.get(f"/api/agent/ticket-conversation/{ticket_id}")
    assert res.ok, res.status
    bodies = [s for s in _strings(res.json()) if marker in s]
    assert bodies, "the posted reply was not found in the conversation"
    assert any("<img" in b for b in bodies), bodies


@pytest.mark.issue(16545)
def test_left_menu_state_kept_across_pages(agent_page: Page):
    """Automates: The left menu's expanded or collapsed state is kept across pages."""
    _wide(agent_page)
    agent_page.goto("/tickets")
    toggle = agent_page.locator("#btn-mobile-menu")
    expect(toggle).to_be_visible()
    original = toggle.get_attribute("aria-expanded")
    flipped = "false" if original == "true" else "true"
    try:
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", flipped)

        agent_page.goto("/user")
        expect(agent_page.locator("#btn-mobile-menu")).to_have_attribute("aria-expanded", flipped)
        agent_page.goto("/tickets")
        expect(agent_page.locator("#btn-mobile-menu")).to_have_attribute("aria-expanded", flipped)

        agent_page.reload()
        expect(agent_page.locator("#btn-mobile-menu")).to_have_attribute("aria-expanded", flipped)

        agent_page.set_viewport_size({"width": 390, "height": 844})
        agent_page.reload()
        expect(agent_page.locator("#btn-mobile-menu")).to_have_attribute("aria-expanded", "false")
    finally:
        _wide(agent_page)
        agent_page.goto("/tickets")
        restore = agent_page.locator("#btn-mobile-menu")
        if restore.get_attribute("aria-expanded") != original:
            restore.click()
            expect(restore).to_have_attribute("aria-expanded", original)
