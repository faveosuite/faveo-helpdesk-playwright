import os
import json
import time

import pytest
from playwright.sync_api import Page, expect


FETCH_JS = """
async ([method, path, body]) => {
    const m = document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]+)/);
    const headers = {'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest',
                     'Content-Type': 'application/json'};
    if (m) { headers['X-XSRF-TOKEN'] = decodeURIComponent(m[1]); }
    const opts = {method: method, headers: headers, credentials: 'same-origin'};
    if (body !== null) { opts.body = JSON.stringify(body); }
    const t0 = performance.now();
    const r = await fetch(path, opts);
    const text = await r.text();
    return {status: r.status, body: text, ms: performance.now() - t0};
}
"""


def call(page: Page, method: str, path: str, body=None) -> dict:
    """Calls the API from inside the signed-in browser so the session and XSRF cookie are used."""
    return page.evaluate(FETCH_JS, [method, path, body])


def unread_count(page: Page, refresh: bool = False) -> int:
    res = call(page, "GET", "/api/in-app/auth/notifications" + ("?refresh=1" if refresh else ""))
    assert res["status"] == 200, res["body"][:300]
    return int(json.loads(res["body"])["unread_count"])


@pytest.mark.issue(16559)
def test_unread_count_is_fast_and_consistent(agent_page: Page):
    """Automates: 'The notification bell's unread count is fast and stays correct after read and delete actions' (steps 1 and 5)."""
    agent_page.goto("/")
    expect(agent_page.get_by_role("button", name="Notifications").first).to_be_visible()

    first = call(agent_page, "GET", "/api/in-app/auth/notifications")
    assert first["status"] == 200
    # On a large inapp_notify table this call took up to 31 seconds while the bug exists.
    assert first["ms"] < 2000, f"unread count took {first['ms']:.0f} ms"

    count_a = int(json.loads(first["body"])["unread_count"])
    count_b = unread_count(agent_page)
    count_refreshed = unread_count(agent_page, refresh=True)
    assert count_a == count_b == count_refreshed
    assert "SQLSTATE" not in first["body"]


@pytest.mark.issue(16559)
def test_mark_all_read_drops_unread_count_at_once(agent_page: Page):
    """Automates: 'The notification bell's unread count ... stays correct' (step 3: mark all as read lowers it at once)."""
    agent_page.goto("/")
    expect(agent_page.get_by_role("button", name="Notifications").first).to_be_visible()

    res = call(agent_page, "PATCH", "/api/in-app/auth/mark-read")
    assert res["status"] == 200, res["body"][:300]
    assert unread_count(agent_page) == 0
    # A second visit with no change must still give the same, correct number
    assert unread_count(agent_page) == 0


@pytest.mark.issue(16559)
def test_request_feedback_is_fast_and_shows_plain_message(agent_page: Page):
    """Automates: 'The Request feedback action on a ticket still works' and the timing part of 'A status change that sends a rating request takes under a second'."""
    ticket_id = os.environ.get("FAVEO_TEST_TICKET_ID")
    if not ticket_id:
        pytest.skip("FAVEO_TEST_TICKET_ID is not set; a ticket visible to the agent is needed")

    agent_page.goto(f"/thread/{ticket_id}")
    agent_page.get_by_role("button", name="More Actions").first.click()
    with agent_page.expect_response(lambda r: f"/api/request/rating/{ticket_id}" in r.url) as info:
        agent_page.get_by_role("menuitem", name="Request feedback").click()
    response = info.value
    body = response.text()

    assert response.ok, body[:300]
    assert "SQLSTATE" not in body
    expect(agent_page.get_by_text("Client's feedback requested.").first).to_be_visible()

    # With many earlier requests the feedback number lookup read every row (13 s+).
    timed = call(agent_page, "POST", f"/api/request/rating/{ticket_id}")
    assert timed["status"] == 200, timed["body"][:300]
    assert timed["ms"] < 1500, f"rating request took {timed['ms']:.0f} ms"


@pytest.mark.issue(16559)
def test_error_responses_never_expose_sql(agent_page: Page):
    """Automates: 'A database failure shows Sorry, something went wrong instead of SQLSTATE text' (no technical text in an error response)."""
    agent_page.goto("/")
    expect(agent_page.get_by_role("button", name="Notifications").first).to_be_visible()

    missing_ticket = 2_000_000_000 + int(time.time()) % 1000
    res = call(agent_page, "POST", f"/api/request/rating/{missing_ticket}")
    assert res["status"] >= 400
    for marker in ("SQLSTATE", "Connection:", "select ", "insert into"):
        assert marker not in res["body"], f"technical text '{marker}' leaked: {res['body'][:300]}"
