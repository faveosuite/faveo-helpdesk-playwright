import re
import uuid

import pytest
from playwright.sync_api import Page, expect

CONVERSATION_API = "/api/agent/ticket-conversation/"
ACTIVITY_API = "/api/agent/ticket-activity-log/"
THREAD_ENTRIES = '#inbox-thread-body [id^="thread_desc_"]'
ACTIVITY_ENTRIES = "#activity_scroll .activity-body"
NO_VISIBILITY = "You are not authorized to perform any actions or view this ticket"


# ---------------------------------------------------------------- helpers

def _ticket_ids(page: Page, max_tickets: int = 60):
    ids = []
    for pg in range(1, 4):
        resp = page.request.get("/api/agent/ticket-list", params={"page": pg, "limit": 25})
        assert resp.ok, f"ticket list failed with {resp.status}"
        rows = (resp.json().get("data") or {}).get("data") or []
        if not rows:
            break
        ids.extend(row["id"] for row in rows if isinstance(row, dict) and "id" in row)
        if len(ids) >= max_tickets:
            break
    return ids[:max_tickets]


def _total(page: Page, prefix: str, ticket_id) -> int:
    resp = page.request.get(f"{prefix}{ticket_id}", params={"page": 1, "limit": 1})
    if not resp.ok:
        return 0
    data = resp.json().get("data")
    if not isinstance(data, dict):
        return 0
    return int(data.get("total") or 0)


def _find_ticket(page: Page, prefix: str, minimum: int):
    for ticket_id in _ticket_ids(page):
        total = _total(page, prefix, ticket_id)
        if total >= minimum:
            return ticket_id, total
    pytest.skip(f"no visible ticket with at least {minimum} entries from {prefix}")


def _rows(page: Page, prefix: str, ticket_id, limit: int):
    resp = page.request.get(f"{prefix}{ticket_id}", params={"page": 1, "limit": max(limit, 1)})
    assert resp.ok, f"{prefix} failed with {resp.status}"
    return resp.json()["data"]["data"]


def _pill(page: Page, count: int, noun: str):
    return page.get_by_text(re.compile(rf"^\s*\+{count}\s+{noun}s?\s*$", re.I))


def _any_pill(page: Page, noun: str):
    return page.get_by_text(re.compile(rf"^\s*\+\d+\s+{noun}s?\s*$", re.I))


def _text_pattern(html: str):
    words = re.sub(r"<[^>]+>", " ", html or "").split()
    words = [w for w in words[:4] if re.fullmatch(r"[A-Za-z0-9]+", w)]
    if not words:
        return None
    return re.compile(r"\W+".join(re.escape(w) for w in words[:1]) if len(words) < 2 else r"\W+".join(re.escape(w) for w in words[:2]))


def _xsrf_headers(page: Page):
    headers = {"Accept": "application/json"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return headers


def _add_note(page: Page, ticket_id, text: str) -> bool:
    resp = page.request.post(
        f"/api/thread/reply/{ticket_id}",
        form={"content": f"<p>{text}</p>", "is_internal_note": "1"},
        headers=_xsrf_headers(page),
    )
    if not resp.ok:
        return False
    try:
        return resp.json().get("success", True) is not False
    except Exception:
        return False


def _inbox_ids(page: Page):
    page.goto("/tickets")
    expect(page.locator("span.ticket-no").first).to_be_visible()
    return [a for a in page.locator("span.ticket-no").evaluate_all("els => els.map(e => e.getAttribute('data-pjax'))") if a]


def _open_from_inbox(page: Page, ticket_id):
    back = page.get_by_role("link", name="Back to inbox")
    if back.count():
        back.click()
    expect(page.locator("span.ticket-no").first).to_be_visible()
    target = page.locator(f'span.ticket-no[data-pjax="{ticket_id}"]')
    if target.count() == 0:
        pytest.skip(f"ticket {ticket_id} is not on the inbox page")
    target.first.click()
    expect(page).to_have_url(re.compile(rf"/thread/{ticket_id}(\?|$)"))
    expect(page.get_by_role("button", name="Conversation", exact=True)).to_be_visible()


def _request_log(page: Page):
    seen = []
    page.on("request", lambda req: seen.append(req.url))
    return seen


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16567)
def test_conversation_shows_first_plus_newest_three_with_pill(agent_page: Page):
    """Automates: Conversation tab shows the first message plus the newest 3, with a "+N conversations" pill."""
    ticket_id, total = _find_ticket(agent_page, CONVERSATION_API, 6)
    hidden = total - 4

    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_role("button", name="Conversation", exact=True)).to_be_visible()

    pill = _pill(agent_page, hidden, "conversation")
    expect(pill).to_be_visible()

    pill.click()
    if hidden > 50:
        expect(_pill(agent_page, hidden - 50, "conversation")).to_be_visible()
    else:
        expect(_any_pill(agent_page, "conversation")).to_have_count(0)


@pytest.mark.issue(16567)
def test_conversation_first_and_newest_three_entries_survive_sort(agent_page: Page):
    """Automates: Conversation tab shows the first message plus the newest 3, with a "+N conversations" pill (entries, sort toggle, count after loading all)."""
    ticket_id, total = _find_ticket(agent_page, CONVERSATION_API, 6)
    if total > 54:
        pytest.skip("keep the full-load check to one batch of 50")
    ids = sorted(row["id"] for row in _rows(agent_page, CONVERSATION_API, ticket_id, total))
    expected = [ids[0]] + ids[-3:]
    hidden = total - 4

    agent_page.goto(f"/thread/{ticket_id}")
    entries = agent_page.locator(THREAD_ENTRIES)
    for thread_id in expected:
        expect(agent_page.locator(f"#thread_desc_{thread_id}")).to_be_visible()
    expect(entries).to_have_count(4)
    expect(_pill(agent_page, hidden, "conversation")).to_be_visible()

    sort_button = agent_page.get_by_role("button", name=re.compile(r"^(Oldest first|Newest first)$"))
    current = sort_button.inner_text().strip()
    other = "Newest first" if current == "Oldest first" else "Oldest first"
    sort_button.click()
    agent_page.get_by_role("menu").get_by_text(other, exact=True).click()
    expect(agent_page.get_by_role("button", name=other, exact=True)).to_be_visible()

    for thread_id in expected:
        expect(agent_page.locator(f"#thread_desc_{thread_id}")).to_be_visible()
    expect(entries).to_have_count(4)
    expect(_pill(agent_page, hidden, "conversation")).to_be_visible()

    _pill(agent_page, hidden, "conversation").click()
    expect(entries).to_have_count(total)
    shown = entries.evaluate_all("els => els.map(e => e.id)")
    assert len(shown) == len(set(shown)), "an entry appears twice"

    # put the agent's sort preference back
    agent_page.get_by_role("button", name=other, exact=True).click()
    agent_page.get_by_role("menu").get_by_text(current, exact=True).click()
    expect(agent_page.get_by_role("button", name=current, exact=True)).to_be_visible()


@pytest.mark.issue(16567)
def test_conversation_pill_boundaries_4_5_54(agent_page: Page):
    """Automates: Conversation pill boundaries: 4, 5 and 54 entries (entries added as internal notes; they stay on the ticket)."""
    marker = f"qa-16567-{uuid.uuid4().hex[:8]}"
    ticket_id, total = None, 0
    for candidate in _ticket_ids(agent_page):
        count = _total(agent_page, CONVERSATION_API, candidate)
        if 1 <= count <= 4 and _add_note(agent_page, candidate, f"{marker} probe"):
            ticket_id, total = candidate, count + 1
            break
    if ticket_id is None:
        pytest.skip("no ticket with at most 4 entries that accepts internal notes")

    def fill_to(target):
        nonlocal total
        while total < target:
            assert _add_note(agent_page, ticket_id, f"{marker} note {total + 1}"), "note was refused"
            total += 1
        assert _total(agent_page, CONVERSATION_API, ticket_id) == target

    entries = agent_page.locator(THREAD_ENTRIES)

    fill_to(4)
    agent_page.goto(f"/thread/{ticket_id}")
    expect(entries).to_have_count(4)
    expect(_any_pill(agent_page, "conversation")).to_have_count(0)

    fill_to(5)
    agent_page.reload()
    expect(entries).to_have_count(4)
    pill = _pill(agent_page, 1, "conversation")
    expect(pill).to_be_visible()
    pill.click()
    expect(entries).to_have_count(5)
    expect(_any_pill(agent_page, "conversation")).to_have_count(0)

    fill_to(54)
    agent_page.reload()
    expect(entries).to_have_count(4)
    pill = _pill(agent_page, 50, "conversation")
    expect(pill).to_be_visible()
    pill.click()
    expect(entries).to_have_count(54)
    expect(_any_pill(agent_page, "conversation")).to_have_count(0)
    shown = entries.evaluate_all("els => els.map(e => e.id)")
    assert len(shown) == len(set(shown)), "an entry appears twice"


@pytest.mark.issue(16567)
def test_activity_tab_shows_newest_twenty_with_pill(agent_page: Page):
    """Automates: Activity tab shows the newest 20 with a "+N activities" pill, 20 more per press."""
    ticket_id, total = _find_ticket(agent_page, ACTIVITY_API, 21)
    hidden = total - 20

    agent_page.goto(f"/thread/{ticket_id}")
    agent_page.get_by_role("button", name="Activity", exact=True).click()

    pill = _pill(agent_page, hidden, "activit(?:y|ie)")
    expect(pill).to_be_visible()

    pill.click()
    if hidden > 20:
        expect(_pill(agent_page, hidden - 20, "activit(?:y|ie)")).to_be_visible()
    else:
        expect(_any_pill(agent_page, "activit(?:y|ie)")).to_have_count(0)


@pytest.mark.issue(16567)
def test_activity_tab_pages_until_all_loaded(agent_page: Page):
    """Automates: Activity tab shows the newest 20 with a "+N activities" pill, 20 more per press (order, full load, count)."""
    ticket_id, total = _find_ticket(agent_page, ACTIVITY_API, 21)
    if total > 200:
        pytest.skip("ticket has too many activities for a full load in one test")
    newest = _rows(agent_page, ACTIVITY_API, ticket_id, 1)[0]

    agent_page.goto(f"/thread/{ticket_id}")
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    entries = agent_page.locator(ACTIVITY_ENTRIES)
    expect(entries).to_have_count(20)
    pattern = _text_pattern(newest.get("text", ""))
    if pattern:
        expect(entries.first).to_contain_text(pattern)

    loaded = 20
    while loaded < total:
        remaining = total - loaded
        pill = _pill(agent_page, remaining, "activit(?:y|ie)")
        expect(pill).to_be_visible()
        pill.click()
        loaded = min(total, loaded + 20)
        expect(entries).to_have_count(loaded)

    expect(_any_pill(agent_page, "activit(?:y|ie)")).to_have_count(0)
    expect(entries).to_have_count(total)


@pytest.mark.issue(16567)
def test_activity_tab_with_exactly_twenty_has_no_pill(agent_page: Page):
    """Automates: Activity tab shows the newest 20 with a "+N activities" pill (last step, ticket with exactly 20 activities)."""
    ticket_id = None
    for candidate in _ticket_ids(agent_page):
        if _total(agent_page, ACTIVITY_API, candidate) == 20:
            ticket_id = candidate
            break
    if ticket_id is None:
        pytest.skip("no visible ticket with exactly 20 activities")

    agent_page.goto(f"/thread/{ticket_id}")
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    expect(agent_page.locator(ACTIVITY_ENTRIES)).to_have_count(20)
    expect(_any_pill(agent_page, "activit(?:y|ie)")).to_have_count(0)


@pytest.mark.issue(16567)
def test_reopening_unchanged_ticket_makes_no_new_requests(agent_page: Page):
    """Automates: Reopening an unchanged ticket uses the saved copy without new requests."""
    ticket_id, _ = _find_ticket(agent_page, CONVERSATION_API, 1)
    conversation_url = f"{CONVERSATION_API}{ticket_id}"
    activity_url = f"{ACTIVITY_API}{ticket_id}"

    with agent_page.expect_response(lambda r: conversation_url in r.url):
        agent_page.goto(f"/thread/{ticket_id}")
    with agent_page.expect_response(lambda r: activity_url in r.url):
        agent_page.get_by_role("button", name="Activity", exact=True).click()
    agent_page.get_by_role("button", name="Conversation", exact=True).click()

    agent_page.get_by_role("link", name="Back to inbox").click()
    expect(agent_page).not_to_have_url(re.compile(rf"/thread/{ticket_id}(\?|$)"))
    agent_page.wait_for_load_state("networkidle")

    seen = []
    agent_page.on("request", lambda req: seen.append(req.url))

    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(rf"/thread/{ticket_id}(\?|$)"))
    expect(agent_page.get_by_role("button", name="Conversation", exact=True)).to_be_visible()
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    agent_page.wait_for_load_state("networkidle")

    assert not [u for u in seen if conversation_url in u], "conversation was fetched again for an unchanged ticket"
    assert not [u for u in seen if activity_url in u], "activity log was fetched again for an unchanged ticket"


@pytest.mark.issue(16567)
def test_reopening_from_inbox_shows_saved_copy_at_once(agent_page: Page):
    """Automates: Reopening an unchanged ticket uses the saved copy without new requests (reopened from the inbox list)."""
    ids = _inbox_ids(agent_page)
    if not ids:
        pytest.skip("inbox is empty")
    ticket_id = ids[0]
    conversation_url = f"{CONVERSATION_API}{ticket_id}"
    activity_url = f"{ACTIVITY_API}{ticket_id}"
    seen = _request_log(agent_page)

    _open_from_inbox(agent_page, ticket_id)
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    expect(agent_page.locator(ACTIVITY_ENTRIES).first).to_be_visible()
    agent_page.wait_for_load_state("networkidle")
    assert len([u for u in seen if conversation_url in u]) == 1, "first visit should fetch the conversation once"
    assert len([u for u in seen if activity_url in u]) == 1, "first visit should fetch the activity log once"

    seen.clear()
    _open_from_inbox(agent_page, ticket_id)
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible(timeout=1000)
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    expect(agent_page.locator(ACTIVITY_ENTRIES).first).to_be_visible(timeout=1000)
    agent_page.wait_for_load_state("networkidle")

    assert not [u for u in seen if conversation_url in u], "conversation was fetched again for an unchanged ticket"
    assert not [u for u in seen if activity_url in u], "activity log was fetched again for an unchanged ticket"


@pytest.mark.issue(16567)
def test_saved_copy_updates_after_note_added_elsewhere(agent_page: Page, admin_page: Page):
    """Automates: Saved copy updates when the ticket changes elsewhere (the admin adds the note; it stays on the ticket)."""
    ids = _inbox_ids(agent_page)
    if not ids:
        pytest.skip("inbox is empty")
    ticket_id = ids[0]
    note = f"qa-16567-note-{uuid.uuid4().hex[:10]}"

    _open_from_inbox(agent_page, ticket_id)
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    expect(agent_page.locator(ACTIVITY_ENTRIES).first).to_be_visible()
    agent_page.get_by_role("button", name="Conversation", exact=True).click()

    admin_page.goto(f"/thread/{ticket_id}")
    if not _add_note(admin_page, ticket_id, note):
        pytest.skip("the admin could not add a note to this ticket")

    _open_from_inbox(agent_page, ticket_id)
    expect(agent_page.locator("#inbox-thread-body").get_by_text(note)).to_be_visible()

    newest = _rows(agent_page, ACTIVITY_API, ticket_id, 1)[0]
    agent_page.get_by_role("button", name="Activity", exact=True).click()
    pattern = _text_pattern(newest.get("text", ""))
    expect(agent_page.locator(ACTIVITY_ENTRIES).first).to_be_visible()
    if pattern:
        expect(agent_page.locator(ACTIVITY_ENTRIES).first).to_contain_text(pattern)


@pytest.mark.issue(16567)
def test_saved_copies_limited_to_ten_and_memory_only(agent_page: Page):
    """Automates: Saved copies are limited to the last 10 tickets and are not kept after reload."""
    ids = _inbox_ids(agent_page)
    if len(ids) < 11:
        pytest.skip("fewer than 11 tickets on the inbox page")
    tickets = ids[:11]
    seen = _request_log(agent_page)

    for ticket_id in tickets:
        _open_from_inbox(agent_page, ticket_id)
        expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    agent_page.wait_for_load_state("networkidle")

    first, last = tickets[0], tickets[10]
    seen.clear()
    _open_from_inbox(agent_page, first)
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    agent_page.wait_for_load_state("networkidle")
    assert [u for u in seen if f"{CONVERSATION_API}{first}" in u], "the oldest of 11 tickets should be fetched again"

    seen.clear()
    _open_from_inbox(agent_page, last)
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    agent_page.wait_for_load_state("networkidle")
    assert not [u for u in seen if f"{CONVERSATION_API}{last}" in u], "a recent ticket should come from the saved copy"

    first_thread = _rows(agent_page, CONVERSATION_API, last, 1)[0]
    snippet = " ".join(re.sub(r"<[^>]+>", " ", first_thread.get("body", "")).split()[:4])

    seen.clear()
    agent_page.reload()
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    agent_page.wait_for_load_state("networkidle")
    assert [u for u in seen if f"{CONVERSATION_API}{last}" in u], "after a reload the conversation must be fetched again"

    storage = agent_page.evaluate("() => JSON.stringify([Object.entries(localStorage), Object.entries(sessionStorage)])")
    assert "ticket-conversation" not in storage
    if len(snippet) >= 12:
        assert snippet not in storage, "conversation content was written to web storage"


@pytest.mark.issue(16567)
def test_time_track_tab_stays_mounted(agent_page: Page):
    """Automates: Time Track tab stays mounted and other tabs keep working (steps 1-2, no new request on return)."""
    ticket_id, _ = _find_ticket(agent_page, CONVERSATION_API, 1)
    track_url = f"ticket/{ticket_id}/time-track"
    agent_page.goto(f"/thread/{ticket_id}")
    tab = agent_page.get_by_role("button", name=re.compile(r"^Time Track"))
    expect(agent_page.get_by_role("button", name="Conversation", exact=True)).to_be_visible()
    if tab.count() == 0:
        pytest.skip("time tracking is not enabled")

    with agent_page.expect_response(lambda r: track_url in r.url):
        tab.click()
    expect(agent_page.locator("#time-track-list")).to_be_visible()

    seen = _request_log(agent_page)
    agent_page.get_by_role("button", name="Conversation", exact=True).click()
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()
    tab.click()
    expect(agent_page.locator("#time-track-list")).to_be_visible(timeout=1000)
    agent_page.wait_for_load_state("networkidle")
    assert not [u for u in seen if track_url in u], "time track was fetched again after switching tabs"


@pytest.mark.issue(16567)
def test_client_cannot_read_agent_conversation(agent_page: Page, client_page: Page):
    """Automates: Access checks are unchanged (step 1, client calling the agent conversation route)."""
    ticket_id, _ = _find_ticket(agent_page, CONVERSATION_API, 1)
    resp = client_page.request.get(f"{CONVERSATION_API}{ticket_id}", max_redirects=0)
    leaked = False
    if resp.status == 200:
        try:
            data = resp.json().get("data")
            leaked = isinstance(data, dict) and isinstance(data.get("data"), list)
        except Exception:
            leaked = False
    assert not leaked, "a client received agent conversation data"


@pytest.mark.issue(16567)
def test_restricted_agent_sees_neither_ticket_nor_activity(agent_page: Page, admin_page: Page):
    """Automates: Access checks are unchanged (steps 2-3, agent without access to the ticket)."""
    agent_ids = set(_ticket_ids(agent_page, 75))
    restricted = None
    for candidate in _ticket_ids(admin_page, 75):
        if candidate in agent_ids:
            continue
        details = agent_page.request.get(f"/api/agent/ticket-details/{candidate}")
        if details.status != 200 or NO_VISIBILITY in details.text():
            restricted = candidate
            break
    if restricted is None:
        pytest.skip("the agent can see every ticket the admin sees")

    resp = agent_page.request.get(f"{ACTIVITY_API}{restricted}")
    assert NO_VISIBILITY in resp.text(), "activity log did not refuse an agent without access"
    assert '"total"' not in resp.text()

    agent_page.goto(f"/thread/{restricted}")
    expect(agent_page.get_by_text("No tickets found")).to_be_visible()
    expect(agent_page.locator(THREAD_ENTRIES)).to_have_count(0)


@pytest.mark.issue(16567)
def test_unknown_ticket_shows_not_found(agent_page: Page):
    """Automates: Access checks are unchanged (step 4, ticket id that does not exist)."""
    ticket_id, _ = _find_ticket(agent_page, CONVERSATION_API, 1)
    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.locator(THREAD_ENTRIES).first).to_be_visible()

    agent_page.goto("/thread/99999999")
    expect(agent_page.get_by_text("No tickets found")).to_be_visible()
    expect(agent_page.locator(THREAD_ENTRIES)).to_have_count(0)


@pytest.mark.issue(16567)
def test_ticket_page_tabs_and_sort_still_work(agent_page: Page):
    """Automates: Time Track tab stays mounted and other tabs keep working (regression of the ticket page)."""
    ticket_id, _ = _find_ticket(agent_page, CONVERSATION_API, 1)
    agent_page.goto(f"/thread/{ticket_id}")

    expect(agent_page.get_by_role("link", name="Back to inbox")).to_be_visible()
    expect(agent_page.get_by_role("button", name=re.compile(r"Oldest first|Newest first"))).to_be_visible()

    agent_page.get_by_role("button", name="Activity", exact=True).click()
    expect(agent_page.get_by_role("button", name=re.compile(r"Oldest first|Newest first"))).to_have_count(0)

    agent_page.get_by_role("button", name="Conversation", exact=True).click()
    expect(agent_page.get_by_role("button", name=re.compile(r"Oldest first|Newest first"))).to_be_visible()

    resp = agent_page.request.get(f"{CONVERSATION_API}{ticket_id}")
    assert resp.ok
    data = resp.json()["data"]
    assert "total" in data and "sort_order" in data
