import re

import pytest
from playwright.sync_api import Page, expect


# The agent panel is a Vue SPA served under /panel/ (see the Dusk Open Tickets tests).
INBOX_PATH = "/panel/tickets"
DESKTOP_VIEWPORT = {"width": 1400, "height": 900}
BULK_BUTTONS = ["Assign tickets", "Bulk Update Tickets", "Merge Ticket", "Change Status"]
RANGE_TEXT = re.compile(r"^\s*(\d+) - (\d+) of (\d+)\s*$")


def _open_inbox(page: Page, viewport=None):
    page.set_viewport_size(viewport or DESKTOP_VIEWPORT)
    page.goto(INBOX_PATH)
    toolbar = page.get_by_role("toolbar", name="Tickets")
    expect(toolbar).to_be_visible()
    # the master checkbox has id="all" (SelectAllTickets.vue); row checkboxes share its aria-label
    select_all = page.locator("#all")
    expect(select_all).to_be_visible()
    rows = page.locator('input[name="check-row"]')
    try:
        expect(rows.first).to_be_visible(timeout=15000)
    except AssertionError:
        pytest.skip("The inbox has no tickets; at least one open ticket is required.")
    return toolbar, select_all


def _row_centres(toolbar):
    """Distinct vertical centres of the visible toolbar controls (one value = one row)."""
    tops = toolbar.evaluate(
        """(el) => Array.from(el.querySelectorAll('button, input[type=checkbox]'))
              .filter(b => b.offsetParent !== null)
              .map(b => { const r = b.getBoundingClientRect(); return Math.round(r.top + r.height / 2); })"""
    )
    rows = []
    for t in sorted(tops):
        if not rows or abs(t - rows[-1]) > 10:
            rows.append(t)
    return rows


def _overlaps_and_clipping(toolbar):
    """Pairs of visible toolbar buttons that overlap, and buttons that stick out of the toolbar or viewport."""
    return toolbar.evaluate(
        """(el) => {
            const tb = el.getBoundingClientRect();
            const vw = document.documentElement.clientWidth;
            const btns = Array.from(el.querySelectorAll('button')).filter(b => b.offsetParent !== null);
            const rects = btns.map(b => ({ name: (b.getAttribute('aria-label') || b.textContent || '').trim(), r: b.getBoundingClientRect() }));
            const overlaps = [];
            for (let i = 0; i < rects.length; i++) {
              for (let j = i + 1; j < rects.length; j++) {
                const a = rects[i].r, b = rects[j].r;
                if (a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1) {
                  overlaps.push(rects[i].name + ' / ' + rects[j].name);
                }
              }
            }
            const clipped = rects.filter(x => x.r.left < tb.left - 1 || x.r.right > Math.min(tb.right, vw) + 1).map(x => x.name);
            return { overlaps, clipped };
        }"""
    )


def _assert_tooltip(page: Page, button, name: str):
    tips = page.get_by_text(name, exact=True).filter(visible=True)
    before = tips.count()
    button.hover()
    expect(tips).to_have_count(before + 1)
    page.mouse.move(1, 1)
    expect(tips).to_have_count(before)


def _range(toolbar):
    text_loc = toolbar.get_by_text(RANGE_TEXT)
    expect(text_loc).to_be_visible()
    m = RANGE_TEXT.match(text_loc.inner_text())
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


@pytest.mark.issue(16607)
def test_bulk_action_toolbar_stays_on_one_row(admin_page: Page):
    """Automates: Bulk-action buttons stay on one toolbar row on the Open Tickets inbox at a 1400px-wide window."""
    toolbar, select_all = _open_inbox(admin_page)

    select_all.check()
    expect(select_all).to_be_checked()

    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()
    expect(admin_page.get_by_role("button", name="Filter")).to_be_visible()

    rows = _row_centres(toolbar)
    assert len(rows) == 1, (
        "Inbox toolbar wraps onto %d rows at 1400px with tickets selected (row centres: %s)" % (len(rows), rows)
    )

    select_all.uncheck()
    expect(bulk_bar).to_be_hidden()


@pytest.mark.issue(16607)
def test_bulk_action_buttons_keep_accessible_names(admin_page: Page):
    """Automates: Icon-only bulk-action buttons keep an accessible name and tooltip (step 1 and the button names)."""
    toolbar, select_all = _open_inbox(admin_page)

    select_all.check()
    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()

    for name in BULK_BUTTONS:
        expect(bulk_bar.get_by_role("button", name=name)).to_be_visible()

    select_all.uncheck()
    expect(bulk_bar).to_be_hidden()


@pytest.mark.issue(16607)
def test_pagination_controls_first_page_state(admin_page: Page):
    """Automates: Pagination controls in the inbox toolbar still work (regression), step 1."""
    toolbar, _ = _open_inbox(admin_page)

    previous = admin_page.get_by_role("button", name="Previous")
    nxt = admin_page.get_by_role("button", name="Next")
    expect(previous).to_be_visible()
    expect(nxt).to_be_visible()
    expect(previous).to_be_disabled()
    expect(toolbar.get_by_text(re.compile(r"^\s*1 - \d+ of \d+\s*$"))).to_be_visible()


@pytest.mark.issue(16607)
def test_change_status_menu_opens_from_bulk_bar(admin_page: Page):
    """Automates: Bulk Change Status still works from the reworked toolbar (regression), steps 1-2 (no status is changed)."""
    toolbar, select_all = _open_inbox(admin_page)

    select_all.check()
    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()

    bulk_bar.locator("#status").click()
    menu = admin_page.get_by_role("menu", name="Change Status")
    expect(menu).to_be_visible()
    expect(menu.get_by_role("menuitem").first).to_be_visible()

    bulk_bar.locator("#status").click()
    expect(menu).to_be_hidden()
    select_all.uncheck()
    expect(bulk_bar).to_be_hidden()


@pytest.mark.issue(16607)
def test_full_toolbar_controls_tooltips_and_restore(admin_page: Page):
    """Automates: Bulk-action buttons stay on one toolbar row on the Open Tickets inbox at a 1400px-wide window, steps 1, 2, 4 and 5."""
    toolbar, select_all = _open_inbox(admin_page)

    # Step 1: initial toolbar controls
    expect(toolbar.get_by_role("button", name="Tickets")).to_be_visible()
    expect(toolbar.get_by_text("Sort By:")).to_be_visible()
    expect(toolbar.get_by_placeholder(re.compile(".+"))).to_be_visible()
    expect(toolbar.locator("#ticket-count button")).to_be_visible()
    expect(toolbar.get_by_text(RANGE_TEXT)).to_be_visible()
    expect(toolbar.get_by_role("button", name="Previous")).to_be_visible()
    expect(toolbar.get_by_role("button", name="Next")).to_be_visible()
    expect(toolbar.get_by_role("button", name="Filter")).to_be_visible()

    # Step 2: bulk bar replaces the sort control
    select_all.check()
    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()
    expect(toolbar.get_by_text("Sort By:")).to_be_hidden()
    for name in BULK_BUTTONS:
        expect(bulk_bar.get_by_role("button", name=name)).to_be_visible()

    # Step 4: every bulk button shows a tooltip with its action name
    for name in BULK_BUTTONS:
        _assert_tooltip(admin_page, bulk_bar.get_by_role("button", name=name), name)

    # Step 5: untick -> bulk bar gone, sort back, toolbar on one row
    select_all.uncheck()
    expect(bulk_bar).to_be_hidden()
    expect(toolbar.get_by_text("Sort By:")).to_be_visible()
    rows = _row_centres(toolbar)
    assert len(rows) == 1, "Toolbar without selection wraps onto %d rows at 1400px (%s)" % (len(rows), rows)


@pytest.mark.issue(16607)
def test_bulk_buttons_tooltips_keyboard_and_assign_modal(admin_page: Page):
    """Automates: Icon-only bulk-action buttons keep an accessible name and tooltip, steps 1-4."""
    toolbar, _ = _open_inbox(admin_page)

    # Step 1: tick one ticket
    first_row = admin_page.locator('input[name="check-row"]').first
    first_row.check()
    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()

    # Step 2: tooltip per button
    for name in BULK_BUTTONS:
        _assert_tooltip(admin_page, bulk_bar.get_by_role("button", name=name), name)

    # Step 3: keyboard focus moves through named buttons
    assign = bulk_bar.get_by_role("button", name="Assign tickets")
    assign.focus()
    expect(assign).to_be_focused()
    admin_page.keyboard.press("Tab")
    expect(bulk_bar.get_by_role("button", name="Bulk Update Tickets")).to_be_focused()
    admin_page.keyboard.press("Tab")
    expect(bulk_bar.get_by_role("button", name="Merge Ticket")).to_be_focused()

    # Step 4: Enter on Assign tickets opens the assign modal; close without saving
    assign.focus()
    admin_page.keyboard.press("Enter")
    dialog = admin_page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("heading", name="Ticket(s) Assigned")).to_be_visible()
    close_btn = dialog.get_by_role("button", name="Close")
    if close_btn.count() > 0:
        close_btn.first.click()
    else:
        admin_page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()

    first_row.uncheck()
    expect(bulk_bar).to_be_hidden()


@pytest.mark.issue(16607)
@pytest.mark.parametrize("width", [1280, 1024])
def test_toolbar_no_overlap_at_narrow_widths(admin_page: Page, width):
    """Automates: Toolbar layout at narrow widths and on the Trash page, steps 1-2 (1280px and 1024px)."""
    toolbar, select_all = _open_inbox(admin_page, {"width": width, "height": 900})

    select_all.check()
    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()

    expect(toolbar.locator("#ticket-count button")).to_be_visible()
    expect(toolbar.get_by_role("button", name="Previous")).to_be_visible()
    expect(toolbar.get_by_role("button", name="Next")).to_be_visible()
    expect(toolbar.get_by_role("button", name="Filter")).to_be_visible()

    result = _overlaps_and_clipping(toolbar)
    assert result["overlaps"] == [], "Toolbar buttons overlap at %dpx: %s" % (width, result["overlaps"])
    assert result["clipped"] == [], "Toolbar buttons clipped at %dpx: %s" % (width, result["clipped"])

    # The Change Status menu opens fully inside the viewport
    bulk_bar.locator("#status").click()
    menu = admin_page.get_by_role("menu", name="Change Status")
    expect(menu).to_be_visible()
    expect(menu).to_be_in_viewport(ratio=1)
    bulk_bar.locator("#status").click()
    expect(menu).to_be_hidden()

    select_all.uncheck()
    expect(bulk_bar).to_be_hidden()


@pytest.mark.issue(16607)
def test_pagination_next_previous_api_and_page_size(admin_page: Page):
    """Automates: Pagination controls in the inbox toolbar still work (regression), steps 1-4 (page size instead of a filter for the single-page state)."""
    toolbar, _ = _open_inbox(admin_page)
    previous = toolbar.get_by_role("button", name="Previous")
    nxt = toolbar.get_by_role("button", name="Next")

    first, last, total = _range(toolbar)
    per_page = last - first + 1
    if total <= per_page:
        pytest.skip("Needs more inbox tickets than one page holds.")
    if total > 100:
        pytest.skip("Needs at most 100 inbox tickets so a single page can hold them all.")

    # Step 1
    assert first == 1
    expect(previous).to_be_disabled()
    expect(nxt).to_be_enabled()

    # Step 2
    nxt.click()
    expect(toolbar.get_by_text(re.compile(r"^\s*%d - \d+ of %d\s*$" % (per_page + 1, total)))).to_be_visible()
    expect(previous).to_be_enabled()
    if total <= 2 * per_page:
        expect(nxt).to_be_disabled()

    # Step 3
    resp = admin_page.request.get("/api/agent/ticket-list?category=inbox&page=2")
    assert resp.status == 200, "Page 2 of the inbox list returned %d" % resp.status

    previous.click()
    expect(toolbar.get_by_text(re.compile(r"^\s*1 - %d of %d\s*$" % (per_page, total)))).to_be_visible()

    # Step 4: a page size larger than the total -> single page, both buttons disabled
    size_button = toolbar.locator("#ticket-count button")
    size_button.click()
    admin_page.get_by_role("menuitem", name="100", exact=True).click()
    expect(toolbar.get_by_text(re.compile(r"^\s*1 - %d of %d\s*$" % (total, total)))).to_be_visible()
    expect(previous).to_be_disabled()
    expect(nxt).to_be_disabled()

    # restore the original page size
    size_button.click()
    admin_page.get_by_role("menuitem", name=str(per_page), exact=True).click()
    expect(toolbar.get_by_text(re.compile(r"^\s*1 - %d of %d\s*$" % (per_page, total)))).to_be_visible()


def _xsrf_header(page: Page):
    for c in page.context.cookies():
        if c["name"] == "XSRF-TOKEN":
            value = c["value"].replace("%3D", "=").replace("%2B", "+").replace("%2F", "/")
            return {"X-XSRF-TOKEN": value, "X-Requested-With": "XMLHttpRequest"}
    return {"X-Requested-With": "XMLHttpRequest"}


@pytest.mark.issue(16607)
def test_bulk_change_status_closes_ticket_and_restore(admin_page: Page):
    """Automates: Bulk Change Status still works from the reworked toolbar (regression), steps 1-3, with the ticket reopened afterwards."""
    toolbar, _ = _open_inbox(admin_page)

    # Step 1
    first_row = admin_page.locator('input[name="check-row"]').first
    ticket_id = first_row.get_attribute("id")
    first_row.check()
    bulk_bar = admin_page.locator("#bulk-actions")
    expect(bulk_bar).to_be_visible()

    # Step 2
    bulk_bar.locator("#status").click()
    menu = admin_page.get_by_role("menu", name="Change Status")
    expect(menu).to_be_visible()
    closed_item = menu.get_by_role("menuitem", name="Closed", exact=True)
    expect(menu.get_by_role("menuitem").first).to_be_visible()
    if closed_item.count() == 0:
        pytest.skip("No 'Closed' status is offered for this ticket.")

    # Remember the open status id so the ticket can be put back
    statuses_resp = admin_page.request.get(
        "/api/dependency/statuses", params={"meta": "true", "supplements[]": ticket_id, "limit": "all"}
    )
    assert statuses_resp.ok
    statuses = statuses_resp.json()["data"]["statuses"]
    open_ids = [s["id"] for s in statuses if str(s.get("name", "")).lower() == "open"]

    # Step 3
    closed_item.click()
    dialog = admin_page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Are you sure you want to set status to Closed?")).to_be_visible()
    dialog.get_by_role("button", name="Proceed").click()
    expect(dialog).to_be_hidden()
    expect(admin_page.locator('input[name="check-row"][id="%s"]' % ticket_id)).to_have_count(0)

    # Restore: reopen the ticket through the same endpoint the Change Status modal uses
    if open_ids:
        resp = admin_page.request.post(
            "/ticket/change-status/%s/%s" % (ticket_id, open_ids[0]),
            data={"comment": "", "as-reply": False, "uniqueKey": "restore-%s" % ticket_id},
            headers=_xsrf_header(admin_page),
        )
        assert resp.ok, "Could not reopen ticket %s (HTTP %d)" % (ticket_id, resp.status)
        admin_page.reload()
        expect(admin_page.locator('input[name="check-row"][id="%s"]' % ticket_id)).to_have_count(1)
