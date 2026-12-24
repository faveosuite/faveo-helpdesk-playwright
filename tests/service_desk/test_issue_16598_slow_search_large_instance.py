"""Issue 16598: slow searches on large instances (Agents list, Changes list, global search).

The timing checks only show the fault on an instance with a data set as large as the
reporter's (about 1.8M tickets). On a small instance they pass either way. The
functional checks (the searched record is found) run anywhere.
"""
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

# "Each search returns the correct results within a couple of seconds."
MAX_SECONDS = 3.0
SEARCH_PLACEHOLDER = "Type and press enter to search..."
UI_TIMEOUT_MS = int(MAX_SECONDS * 1000) + 5_000


def _data(payload):
    return payload.get("data", payload) if isinstance(payload, dict) else payload


def _rows(payload):
    """Return the list of records from a successResponse payload, whatever the nesting."""
    data = _data(payload)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "users", "tickets", "changes", "problems", "assets"):
            value = data.get(key)
            if isinstance(value, list):
                return value
            if isinstance(value, dict) and isinstance(value.get("data"), list):
                return value["data"]
    return []


def _timed_get(page: Page, url: str, params=None):
    start = time.monotonic()
    response = page.request.get(url, params=params, timeout=120_000)
    return response, time.monotonic() - start


def _csrf(page: Page) -> str:
    page.goto("/panel")
    token = page.locator('meta[name="csrf-token"]').get_attribute("content")
    assert token, "no csrf-token meta on the agent panel"
    return token


def _search_filters(page: Page):
    response = page.request.get("/agent/search-preferences")
    assert response.ok, response.status
    return _data(response.json())


def _save_search_filters(page: Page, token: str, ids):
    response = page.request.post(
        "/agent/search-preferences",
        data={"filter-ids": list(ids)},
        headers={"X-CSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest"},
    )
    assert response.ok, response.status


def _global_ticket_rows(page: Page, term: str):
    response, elapsed = _timed_get(page, "/search-all", {"search-query": term, "category[]": "tickets"})
    assert response.ok, response.status
    return response.json()["data"]["tickets"]["data"]["data"], elapsed


def _any_ticket_number(page: Page) -> str:
    listing = page.request.get("/api/agent/ticket-list", params={"limit": 10, "page": 1})
    assert listing.ok, listing.status
    tickets = [t for t in _rows(listing.json()) if isinstance(t, dict) and t.get("ticket_number")]
    if not tickets:
        pytest.skip("no ticket visible to this agent")
    return tickets[0]["ticket_number"]


# ---------------------------------------------------------------- Agents


@pytest.mark.issue(16598)
def test_agents_search_by_name_is_fast_and_finds_agent(admin_page: Page):
    """Automates: Agents list search by name returns within a couple of seconds on a large instance."""
    listing = admin_page.request.get("/api/admin/get-users-list?active=1&limit=10")
    assert listing.ok, listing.status
    agents = [a for a in _rows(listing.json()) if isinstance(a, dict) and a.get("user_name")]
    if not agents:
        pytest.skip("no active agent to search for")
    term = agents[0]["user_name"]

    response, elapsed = _timed_get(admin_page, "/api/admin/get-users-list", {"active": 1, "search-query": term})
    assert response.ok, response.status
    found = [a.get("user_name") for a in _rows(response.json()) if isinstance(a, dict)]
    assert term in found, f"agent {term!r} not returned by the search"
    assert elapsed < MAX_SECONDS, f"Agents search took {elapsed:.1f}s"

    admin_page.goto("/admin/agent/list")
    box = admin_page.get_by_placeholder(SEARCH_PLACEHOLDER)
    expect(box).to_be_visible(timeout=30_000)
    box.fill(term)
    box.press("Enter")
    expect(admin_page.get_by_role("row").filter(has_text=term).first).to_be_visible(timeout=UI_TIMEOUT_MS)


@pytest.mark.issue(16598)
def test_agents_search_by_department_team_email_and_empty(admin_page: Page):
    """Automates: Agents search still finds agents by department name, team name, role and email."""
    listing = admin_page.request.get("/api/admin/get-users-list", params={"active": 1, "limit": 10})
    assert listing.ok, listing.status
    agents = [a for a in _rows(listing.json()) if isinstance(a, dict) and a.get("id")]
    if not agents:
        pytest.skip("no active agent")

    def ids_for(term):
        response, elapsed = _timed_get(
            admin_page, "/api/admin/get-users-list", {"active": 1, "search-query": term, "limit": 100}
        )
        assert response.ok, response.status
        assert elapsed < MAX_SECONDS, f"Agents search for {term!r} took {elapsed:.1f}s"
        return {a.get("id") for a in _rows(response.json()) if isinstance(a, dict)}

    checked = 0
    for agent in agents:
        for relation in ("departments", "teams"):
            names = [d.get("name") for d in (agent.get(relation) or []) if isinstance(d, dict) and d.get("name")]
            if names:
                assert agent["id"] in ids_for(names[0]), f"agent not found by {relation} name {names[0]!r}"
                checked += 1
        if agent.get("email"):
            assert agent["id"] in ids_for(agent["email"]), "agent not found by email"
            checked += 1
        if checked:
            break
    if not checked:
        pytest.skip("agent rows carry no department, team or email to search by")

    # Empty search gives back the same first page as no search at all.
    plain = admin_page.request.get("/api/admin/get-users-list", params={"active": 1, "limit": 10})
    empty = admin_page.request.get("/api/admin/get-users-list", params={"active": 1, "limit": 10, "search-query": ""})
    assert plain.ok and empty.ok
    assert [a.get("id") for a in _rows(empty.json())] == [a.get("id") for a in _rows(plain.json())]


# ---------------------------------------------------------------- Changes


def _first_change(page: Page):
    listing = page.request.get("/service-desk/api/change-list", params={"limit": 10, "page": 1})
    assert listing.ok, listing.status
    changes = [c for c in _rows(listing.json()) if isinstance(c, dict) and c.get("identifier")]
    if not changes:
        pytest.skip("no change with an identifier on this instance")
    return changes


@pytest.mark.issue(16598)
def test_changes_search_by_change_id_is_fast_and_finds_change(agent_page: Page):
    """Automates: Changes list search by change ID returns quickly and finds that change."""
    identifier = _first_change(agent_page)[0]["identifier"]

    response, elapsed = _timed_get(
        agent_page, "/service-desk/api/change-list", {"search-query": identifier, "limit": 10, "page": 1}
    )
    assert response.ok, response.status
    found = [c.get("identifier") for c in _rows(response.json()) if isinstance(c, dict)]
    assert identifier in found, f"change {identifier!r} not returned by the search"
    assert elapsed < MAX_SECONDS, f"Changes search by ID took {elapsed:.1f}s"

    agent_page.goto("/panel/service-desk/changes/list")
    expect(agent_page.locator("#changes-list")).to_be_visible(timeout=30_000)
    box = agent_page.get_by_placeholder(SEARCH_PLACEHOLDER)
    box.fill(identifier)
    box.press("Enter")
    expect(agent_page.get_by_role("row").filter(has_text=identifier).first).to_be_visible(timeout=UI_TIMEOUT_MS)


@pytest.mark.issue(16598)
def test_changes_search_by_change_id_total_counts_only_matches_and_clear_restores(agent_page: Page):
    """Automates: Changes list search by change ID - heading, 'total' of matches only, clearing restores the list."""
    changes = _first_change(agent_page)
    identifier = changes[0]["identifier"]

    response, elapsed = _timed_get(
        agent_page, "/service-desk/api/change-list", {"search-query": identifier, "limit": 100, "page": 1}
    )
    assert response.ok, response.status
    assert elapsed < MAX_SECONDS, f"Changes search by ID took {elapsed:.1f}s"
    body = _data(response.json())
    rows = _rows(response.json())
    # Every returned change must really match the typed ID, so 'total' cannot hold unrelated changes.
    unrelated = [
        c.get("identifier") for c in rows
        if identifier.lower() not in str(c.get("identifier", "")).lower()
        and identifier.lower() not in str(c.get("subject", "")).lower()
    ]
    assert not unrelated, f"search for {identifier!r} returned unrelated changes: {unrelated[:10]}"
    assert body["total"] == len(rows), f"total {body['total']} does not match the {len(rows)} matching changes"

    agent_page.goto("/panel/service-desk/changes/list")
    expect(agent_page.locator("#changes-list")).to_have_text("List of Changes", timeout=30_000)
    box = agent_page.get_by_placeholder(SEARCH_PLACEHOLDER)
    box.fill(identifier)
    box.press("Enter")
    expect(agent_page.get_by_role("row").filter(has_text=identifier).first).to_be_visible(timeout=UI_TIMEOUT_MS)

    box.fill("")
    box.press("Enter")
    others = [c["identifier"] for c in changes if c["identifier"] != identifier and identifier not in c["identifier"]]
    if others:
        expect(agent_page.get_by_role("row").filter(has_text=others[0]).first).to_be_visible(timeout=UI_TIMEOUT_MS)


@pytest.mark.issue(16598)
def test_changes_search_with_unknown_text_returns_empty_quickly(agent_page: Page):
    """Automates: Changes list search by planning text, with filter and sorting (last step: an unknown word gives no rows, no error)."""
    term = f"nomatch-{uuid.uuid4().hex[:12]}"
    response, elapsed = _timed_get(
        agent_page, "/service-desk/api/change-list", {"search-query": term, "limit": 10, "page": 1}
    )
    assert response.ok, response.status
    assert _rows(response.json()) == []
    assert elapsed < MAX_SECONDS, f"Changes search took {elapsed:.1f}s"


@pytest.mark.issue(16598)
@pytest.mark.parametrize("term", ["%", "x" * 255, "'"], ids=["percent", "255-chars", "quote"])
def test_changes_search_special_characters_no_server_error(agent_page: Page, term: str):
    """Automates: Changes search with special characters and an agent without access (steps 1-3)."""
    response, elapsed = _timed_get(
        agent_page, "/service-desk/api/change-list", {"search-query": term, "limit": 10, "page": 1}
    )
    assert response.status < 500, f"server error {response.status} for search {term[:20]!r}"
    assert elapsed < MAX_SECONDS, f"Changes search for {term[:20]!r} took {elapsed:.1f}s"
    if term == "x" * 255:
        assert response.ok and _rows(response.json()) == []


# ---------------------------------------------------------------- Problems and Assets


@pytest.mark.issue(16598)
@pytest.mark.parametrize(
    "endpoint,field",
    [("/service-desk/api/problem-list", "subject"), ("/service-desk/api/asset-list", "name")],
    ids=["problems", "assets"],
)
def test_problems_and_assets_search_by_name_word_and_clear(agent_page: Page, endpoint: str, field: str):
    """Automates: Problems and Assets list search by linked ticket number (steps 3-4: name words, clear search)."""
    plain = agent_page.request.get(endpoint, params={"limit": 10, "page": 1})
    assert plain.ok, plain.status
    records = [r for r in _rows(plain.json()) if isinstance(r, dict) and r.get(field) and r.get("id")]
    if not records:
        pytest.skip(f"no record with a {field} at {endpoint}")
    word = max(str(records[0][field]).split(), key=len)

    response, elapsed = _timed_get(agent_page, endpoint, {"search-query": word, "limit": 100, "page": 1})
    assert response.ok, response.status
    assert records[0]["id"] in [r.get("id") for r in _rows(response.json())], f"record not found by {word!r}"
    assert elapsed < MAX_SECONDS, f"search at {endpoint} took {elapsed:.1f}s"

    cleared = agent_page.request.get(endpoint, params={"limit": 10, "page": 1, "search-query": ""})
    assert cleared.ok, cleared.status
    assert [r.get("id") for r in _rows(cleared.json())] == [r.get("id") for r in _rows(plain.json())]


# ---------------------------------------------------------------- Global search


@pytest.mark.issue(16598)
def test_global_search_by_full_ticket_number_is_fast(agent_page: Page):
    """Automates: Global search by full ticket number with every search option ticked.

    The agent's search preferences must have every option switched on for the slow path to run.
    """
    number = _any_ticket_number(agent_page)

    rows, elapsed = _global_ticket_rows(agent_page, number)
    assert number in [r.get("ticket_number") for r in rows], f"ticket {number} not found"
    assert elapsed < MAX_SECONDS, f"Global ticket search took {elapsed:.1f}s"

    agent_page.goto("/panel")
    agent_page.locator("#search-trigger").click()
    overlay = agent_page.locator("#search-overlay")
    box = overlay.get_by_placeholder("Search")
    expect(box).to_be_visible()
    box.fill(number)
    box.press("Enter")
    expect(overlay.get_by_text(f"#{number}").first).to_be_visible(timeout=UI_TIMEOUT_MS)


@pytest.mark.issue(16598)
def test_global_search_all_filters_on_ticket_first_then_ticket_id_only(agent_page: Page):
    """Automates: Global search by full ticket number with every search option ticked (all filters saved, ticket first, Ticket ID only)."""
    number = _any_ticket_number(agent_page)
    token = _csrf(agent_page)
    filters = _search_filters(agent_page)
    original = [f["id"] for f in filters if f.get("is_selected")]
    ticket_id_filter = [f["id"] for f in filters if f.get("label") == "Ticket ID"]
    try:
        _save_search_filters(agent_page, token, [f["id"] for f in filters])
        assert all(f.get("is_selected") for f in _search_filters(agent_page)), "not every option was saved"

        rows, elapsed = _global_ticket_rows(agent_page, number)
        assert rows, f"ticket {number} not found with every option on"
        assert rows[0].get("ticket_number") == number, "exact ticket is not the first result"
        assert elapsed < MAX_SECONDS, f"Global search with every option took {elapsed:.1f}s"

        if not ticket_id_filter:
            pytest.skip("no 'Ticket ID' search filter on this instance")
        _save_search_filters(agent_page, token, ticket_id_filter)
        rows, elapsed = _global_ticket_rows(agent_page, number)
        assert number in [r.get("ticket_number") for r in rows], "ticket not found with only Ticket ID on"
        assert elapsed < MAX_SECONDS, f"Global search with only Ticket ID took {elapsed:.1f}s"
    finally:
        _save_search_filters(agent_page, token, original)


@pytest.mark.issue(16598)
def test_global_search_finds_ticket_by_subject_only_when_subject_filter_on(agent_page: Page):
    """Automates: Global search still finds tickets by words in subject and message (subject part: on, off, on again)."""
    number = _any_ticket_number(agent_page)
    token = _csrf(agent_page)
    filters = _search_filters(agent_page)
    original = [f["id"] for f in filters if f.get("is_selected")]
    text_filters = {"Ticket Subject", "Ticket Content"}
    if not text_filters.issubset({f.get("label") for f in filters}):
        pytest.skip("Ticket Subject / Ticket Content filters not offered")
    ticket_id_only = [f["id"] for f in filters if f.get("label") == "Ticket ID"]
    try:
        _save_search_filters(agent_page, token, [f["id"] for f in filters])
        rows, _ = _global_ticket_rows(agent_page, number)
        match = [r for r in rows if r.get("ticket_number") == number]
        assert match, f"ticket {number} not found by its number"
        subject = str((match[0].get("first_thread") or {}).get("title") or "").strip()
        if len(subject) < 4 or number in subject:
            pytest.skip("ticket subject unusable as a search term")

        rows, elapsed = _global_ticket_rows(agent_page, subject)
        assert number in [r.get("ticket_number") for r in rows], "ticket not found by subject with the option on"
        assert elapsed < MAX_SECONDS, f"subject search took {elapsed:.1f}s"

        _save_search_filters(agent_page, token, ticket_id_only)
        rows, _ = _global_ticket_rows(agent_page, subject)
        assert number not in [r.get("ticket_number") for r in rows], "ticket still found by subject with the option off"

        _save_search_filters(agent_page, token, [f["id"] for f in filters])
        rows, _ = _global_ticket_rows(agent_page, subject)
        assert number in [r.get("ticket_number") for r in rows], "ticket not found by subject after switching back on"
    finally:
        _save_search_filters(agent_page, token, original)
