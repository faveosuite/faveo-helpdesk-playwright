import re

import pytest
from playwright.sync_api import Page, expect

# Agent ticket inbox: agentRoutes 'tickets' under the '/panel' prefix (prefixRoutes.js).
INBOX_PATH = "/panel/tickets"
# TicketsIndex.vue loads the rows from this endpoint; the payload is data.tickets[].
TICKET_LIST_API = "/api/agent/ticket-list"
# TicketDetails.vue renders each ticket as <li role="listitem">.
ROW_SELECTOR = "li[role='listitem']"
# The due/overdue meta item uses <mat-icon icon="fa-regular fa-clock">, rendered as
# <svg class="m-icon m-clock"> (or the <i class="fa-regular fa-clock"> fallback).
CLOCK_SELECTOR = "svg.m-clock, i.fa-clock"
TOLERANCE_PX = 2
MAX_ROWS = 25
NARROWING_WIDTHS = (1024, 900, 820, 600, 390)

RESOLUTION_LABEL = re.compile(r"Resolution due in")
FIRST_RESPONSE_LABEL = re.compile(r"First response due in")
RESOLUTION_OVERDUE_LABEL = re.compile(r"Resolution Overdue")
NO_SLA_LABEL = re.compile(r"Due in\s*---")
ANY_DUE_LABEL = re.compile(r"Resolution due in|First response due in|Due in|Overdue")
SEPARATED_ITEM = re.compile(r"Created|Updated")

# Measures the meta line (source icon, requester, Created, Updated, due item) of one row.
# For every visible item it returns its box, where its first visible content starts
# (ignoring a '•' separator) and whether a separator is shown before it.
META_JS = """
(row) => {
  const clock = row.querySelector('svg.m-clock, i.fa-clock');
  if (!clock) return null;
  const container = clock.closest('div.flex-wrap');
  if (!container) return null;
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none' && parseFloat(s.opacity || '1') > 0;
  };
  const items = Array.from(container.children).filter(visible).map((item) => {
    const r = item.getBoundingClientRect();
    const children = Array.from(item.children);
    const bullet = children.find((c) => c.textContent.trim() === '\\u2022');
    const before = getComputedStyle(item, '::before').content || '';
    const bulletVisible = (bullet ? visible(bullet) : false) || before.includes('\\u2022');
    const content = children.find((c) => visible(c) && c.textContent.trim() !== '\\u2022');
    const contentLeft = content ? content.getBoundingClientRect().left : r.left;
    return {
      text: item.textContent.replace(/\\s+/g, ' ').trim(),
      left: r.left, right: r.right, top: r.top, bottom: r.bottom,
      contentLeft: contentLeft, bulletVisible: bulletVisible,
      hasClock: !!item.querySelector('svg.m-clock, i.fa-clock'),
    };
  });
  const noEl = row.querySelector('.ticket-no');
  const m = noEl ? noEl.textContent.match(/#([A-Za-z0-9-]+)/) : null;
  const rc = row.querySelector('.ticket-right-col');
  const cr = container.getBoundingClientRect();
  return {
    number: m ? m[1] : null,
    items: items,
    containerBottom: cr.bottom,
    rightColTop: rc ? rc.getBoundingClientRect().top : null,
  };
}
"""


def _open_inbox(page: Page, width: int):
    """Open the inbox and return the row locator plus the ticket-list API payload by ticket number."""
    page.set_viewport_size({"width": width, "height": 900})
    with page.expect_response(lambda r: TICKET_LIST_API in r.url and r.request.method == "GET", timeout=30000) as resp_info:
        page.goto(INBOX_PATH)
    response = resp_info.value
    assert response.ok, f"{TICKET_LIST_API} answered {response.status}"
    payload = response.json()
    tickets = (payload.get("data") or {}).get("tickets") or []
    by_number = {t.get("ticket_number"): t for t in tickets}
    rows = page.locator(ROW_SELECTOR).filter(has=page.locator(CLOCK_SELECTOR))
    expect(rows.first).to_be_visible(timeout=20000)
    return rows, by_number


def _collect(rows):
    infos = []
    for i in range(min(rows.count(), MAX_ROWS)):
        info = rows.nth(i).evaluate(META_JS)
        if info and info["items"]:
            infos.append(info)
    return infos


def _line_starts(info):
    items = info["items"]
    return [i == 0 or item["top"] >= items[i - 1]["bottom"] - 1 for i, item in enumerate(items)]


def _offset(info, index):
    return round(info["items"][index]["contentLeft"] - info["items"][0]["left"], 1)


def _misaligned(info):
    """Wrapped meta items whose visible content does not start at the first line's left edge."""
    starts = _line_starts(info)
    bad = []
    for i in range(1, len(info["items"])):
        if starts[i] and abs(_offset(info, i)) > TOLERANCE_PX:
            bad.append((info["number"], info["items"][i]["text"][:40], _offset(info, i)))
    return bad


def _find_wrapped_due(page: Page, rows, label, widths=NARROWING_WIDTHS):
    """Resize step by step until rows whose due item (matching label) wrapped onto its own line show up."""
    for width in widths:
        page.set_viewport_size({"width": width, "height": 900})
        expect(rows.first).to_be_visible()
        found = []
        for info in _collect(rows):
            starts = _line_starts(info)
            for i, item in enumerate(info["items"]):
                if i > 0 and starts[i] and item["hasClock"] and label.search(item["text"]):
                    found.append((info, _offset(info, i)))
        if found:
            return found
    return []


def _assert_aligned(found, what):
    bad = [(info["number"], off) for info, off in found if abs(off) > TOLERANCE_PX]
    assert not bad, f"Wrapped {what} line is not left-aligned with the requester line (ticket, px offset): {bad}"


@pytest.mark.issue(16618)
def test_wrapped_resolution_due_line_aligns_with_requester(agent_page: Page):
    """Automates: Wrapped 'Resolution due in' countdown lines up with the requester line in the ticket inbox (steps 1-3)."""
    rows, _ = _open_inbox(agent_page, 1024)
    found = _find_wrapped_due(agent_page, rows, RESOLUTION_LABEL, (1024, 900, 820))
    if not found:
        pytest.skip("No ticket row with a wrapped 'Resolution due in' line at the tested widths")
    _assert_aligned(found, "'Resolution due in'")


@pytest.mark.issue(16618)
def test_resolution_due_countdown_ticks_and_matches_api(agent_page: Page):
    """Automates: Wrapped 'Resolution due in' countdown lines up with the requester line in the ticket inbox (steps 4-5: countdown keeps ticking; ticket-list API has a resolution_due_by that is not overdue)."""
    rows, api = _open_inbox(agent_page, 1440)
    target_row = None
    target_item = None
    initial = ""
    for i in range(min(rows.count(), MAX_ROWS)):
        row = rows.nth(i)
        item = row.locator(CLOCK_SELECTOR).first.locator("xpath=..")
        text = item.inner_text()
        if RESOLUTION_LABEL.search(text) and "---" not in text:
            target_row, target_item, initial = row, item, text
            break
    if target_row is None:
        pytest.skip("No ticket row with a running 'Resolution due in' countdown")
    number = target_row.evaluate(META_JS)["number"]
    ticket = api.get(number)
    assert ticket is not None, f"Ticket {number} shown on the page is missing from {TICKET_LIST_API}"
    assert ticket.get("resolution_due_by"), f"Ticket {number} shows 'Resolution due in' but has no resolution_due_by"
    assert not ticket.get("is_resolution_overdue"), f"Ticket {number} shows a resolution countdown but the API reports it overdue"
    expect(target_item).not_to_have_text(initial, timeout=5000)


@pytest.mark.issue(16618)
def test_wrapped_first_response_due_line_aligns(agent_page: Page):
    """Automates: Wrapped 'First response due in' countdown lines up with the requester line."""
    rows, api = _open_inbox(agent_page, 1440)
    found = _find_wrapped_due(agent_page, rows, FIRST_RESPONSE_LABEL)
    if not found:
        pytest.skip("No ticket row with a wrapped 'First response due in' line at the tested widths")
    for info, _ in found:
        ticket = api.get(info["number"])
        assert ticket is not None, f"Ticket {info['number']} is missing from {TICKET_LIST_API}"
        assert ticket.get("response_due_by"), f"Ticket {info['number']} shows 'First response due in' but has no response_due_by"
        assert not ticket.get("is_response_overdue"), f"Ticket {info['number']} is reported response-overdue by the API"
    _assert_aligned(found, "'First response due in'")


@pytest.mark.issue(16618)
def test_wrapped_resolution_overdue_line_aligns(agent_page: Page):
    """Automates: Wrapped overdue line ('Resolution Overdue') lines up with the requester line."""
    rows, api = _open_inbox(agent_page, 1440)
    found = _find_wrapped_due(agent_page, rows, RESOLUTION_OVERDUE_LABEL)
    if not found:
        pytest.skip("No ticket row with a wrapped 'Resolution Overdue' line at the tested widths")
    for info, _ in found:
        ticket = api.get(info["number"])
        assert ticket is not None, f"Ticket {info['number']} is missing from {TICKET_LIST_API}"
        assert ticket.get("is_resolution_overdue"), f"Ticket {info['number']} shows 'Resolution Overdue' but the API does not report it overdue"
        row = rows.filter(has_text=info["number"]).first
        expect(row.get_by_text("Resolution Overdue", exact=True).first).to_be_visible()
    _assert_aligned(found, "'Resolution Overdue'")


@pytest.mark.issue(16618)
def test_wrapped_no_sla_due_line_aligns(agent_page: Page):
    """Automates: Ticket without an SLA ('Due in ---') wraps aligned."""
    rows, api = _open_inbox(agent_page, 1440)
    found = _find_wrapped_due(agent_page, rows, NO_SLA_LABEL)
    if not found:
        pytest.skip("No ticket row with a wrapped 'Due in ---' line at the tested widths")
    for info, _ in found:
        ticket = api.get(info["number"])
        assert ticket is not None, f"Ticket {info['number']} is missing from {TICKET_LIST_API}"
        assert not ticket.get("duedate") and not ticket.get("resolution_due_by") and not ticket.get("response_due_by"), (
            f"Ticket {info['number']} shows 'Due in ---' but has a due date in the API"
        )
    _assert_aligned(found, "'Due in ---'")


@pytest.mark.issue(16618)
def test_wrapped_due_line_aligns_on_phone_width(agent_page: Page):
    """Automates: Alignment on tablet and phone widths (below 768 px) (wrapped due/overdue line at 390 px)."""
    rows, _ = _open_inbox(agent_page, 390)
    found = _find_wrapped_due(agent_page, rows, ANY_DUE_LABEL, (390,))
    if not found:
        pytest.skip("No ticket row with a wrapped due/overdue line at 390 px")
    _assert_aligned(found, "due/overdue")


@pytest.mark.issue(16618)
def test_phone_width_controls_move_under_and_all_wrapped_items_align(agent_page: Page):
    """Automates: Alignment on tablet and phone widths (below 768 px) (steps 1-2: controls under the ticket; every wrapped Created/Updated/due item aligned)."""
    rows, _ = _open_inbox(agent_page, 390)
    infos = _collect(rows)
    assert infos, "No ticket rows to measure"
    for info in infos:
        if info["rightColTop"] is not None:
            assert info["rightColTop"] >= info["containerBottom"] - 1, (
                f"Ticket {info['number']}: priority/assignee/status controls are not below the ticket at 390 px"
            )
    bad = [b for info in infos for b in _misaligned(info)]
    assert not bad, f"Wrapped meta items not aligned at 390 px (ticket, item, px offset): {bad}"


@pytest.mark.issue(16618)
def test_widening_keeps_separators_alignment_and_no_overlap(agent_page: Page):
    """Automates: Alignment on tablet and phone widths (below 768 px) (steps 3-4: widen step by step; separators between items on the same line, no overlap, wrapped lines aligned)."""
    rows, _ = _open_inbox(agent_page, 390)
    problems = []
    for width in (390, 600, 768, 1024, 1280, 1440):
        agent_page.set_viewport_size({"width": width, "height": 900})
        expect(rows.first).to_be_visible()
        for info in _collect(rows):
            items = info["items"]
            starts = _line_starts(info)
            for i in range(1, len(items)):
                item = items[i]
                if starts[i]:
                    if abs(_offset(info, i)) > TOLERANCE_PX:
                        problems.append((width, info["number"], item["text"][:30], "wrapped line not aligned", _offset(info, i)))
                    continue
                if (item["hasClock"] or SEPARATED_ITEM.search(item["text"])) and not item["bulletVisible"]:
                    problems.append((width, info["number"], item["text"][:30], "separator missing", None))
                if item["left"] < items[i - 1]["right"] - 1:
                    problems.append((width, info["number"], item["text"][:30], "overlaps previous item", None))
    assert not problems, f"Meta line layout problems (width, ticket, item, problem, px): {problems}"


@pytest.mark.issue(16618)
def test_long_requester_row_wraps_aligned_and_hover_cards_open(agent_page: Page):
    """Automates: Long requester or organisation name forces the wrap; alignment still holds."""
    rows, _ = _open_inbox(agent_page, 1440)
    wrapped = [info for info in _collect(rows) if any(_line_starts(info)[1:])]
    if not wrapped:
        pytest.skip("No row whose meta line wraps at full desktop width (no long requester/organisation name in the data)")
    bad = [b for info in wrapped for b in _misaligned(info)]
    assert not bad, f"Wrapped meta items not aligned at 1440 px (ticket, item, px offset): {bad}"
    row = rows.filter(has_text=wrapped[0]["number"]).first
    user_link = row.locator("a.user_name").first
    if row.locator("a.user_name").count():
        user_link.hover()
        expect(agent_page.get_by_role("link", name="View tickets").first).to_be_visible()
        agent_page.mouse.move(0, 0)
    org_link = row.locator("span.inbox-info a:not(.user_name)")
    if org_link.count():
        org_link.first.hover()
        expect(agent_page.get_by_role("link", name="View organization").first).to_be_visible()
        agent_page.mouse.move(0, 0)


@pytest.mark.issue(16618)
def test_admin_sees_same_aligned_layout(admin_page: Page):
    """Automates: Agent who may not view the requester profile sees the same aligned layout (step 4: repeat signed in as an admin)."""
    rows, _ = _open_inbox(admin_page, 1024)
    found = _find_wrapped_due(admin_page, rows, ANY_DUE_LABEL)
    if not found:
        pytest.skip("No ticket row with a wrapped due/overdue line for the admin at the tested widths")
    _assert_aligned(found, "due/overdue")


@pytest.mark.issue(16618)
def test_inbox_row_meta_line_still_complete(agent_page: Page):
    """Automates: Regression: inbox row still shows and behaves as before after the alignment fix (meta line content and row checkbox)."""
    rows, _ = _open_inbox(agent_page, 1440)
    first_row = rows.first
    expect(first_row.get_by_text("Created", exact=True)).to_be_visible()
    expect(first_row.get_by_text(ANY_DUE_LABEL).first).to_be_visible()
    checkbox = first_row.locator("input[name='check-row']")
    expect(checkbox).to_be_visible()
    checkbox.check()
    expect(checkbox).to_be_checked()
    checkbox.uncheck()
    expect(checkbox).not_to_be_checked()


@pytest.mark.issue(16618)
def test_regression_rows_match_api_controls_bulk_actions_and_timeline(agent_page: Page):
    """Automates: Regression: inbox row still shows and behaves as before after the alignment fix (badges/subject/Updated against the API, bulk actions, row controls, timeline)."""
    rows, api = _open_inbox(agent_page, 1440)
    infos = _collect(rows)
    assert infos, "No ticket rows shown"
    shown = [info["number"] for info in infos]
    missing = [n for n in shown if n not in api]
    assert not missing, f"Rows shown on the page but missing from {TICKET_LIST_API}: {missing}"

    for info in infos[:10]:
        ticket = api[info["number"]]
        row = rows.filter(has_text=info["number"]).first
        expect(row.locator(".ticket-no").first).to_contain_text("#" + info["number"])
        if ticket.get("updated_at"):
            expect(row.get_by_text("Updated", exact=True)).to_be_visible()
        if ticket.get("is_resolution_overdue") and not ticket.get("is_response_overdue"):
            expect(row.get_by_text("Resolution Overdue", exact=True).first).to_be_visible()

    first_row = rows.first
    layout_control = agent_page.locator("#layout-control")
    expect(layout_control).to_be_visible()
    checkbox = first_row.locator("input[name='check-row']")
    checkbox.check()
    expect(layout_control).to_have_count(0)
    checkbox.uncheck()
    expect(layout_control).to_be_visible()

    priority_btn = first_row.locator("button.priority-btn")
    if priority_btn.count():
        priority_btn.first.click()
        menu = agent_page.get_by_role("menu")
        expect(menu.first).to_be_visible()
        expect(menu.first.get_by_role("menuitem").first).to_be_visible()
        agent_page.mouse.click(5, 5)

    status_btn = first_row.locator("button.status-btn")
    if status_btn.count():
        status_btn.first.click()
        menu = agent_page.get_by_role("menu")
        expect(menu.first).to_be_visible()
        expect(menu.first.get_by_role("menuitem").first).to_be_visible()
        agent_page.mouse.click(5, 5)

    first_row.locator(".ticket-no").first.click()
    expect(agent_page).to_have_url(re.compile(r"/thread/\d+"))
