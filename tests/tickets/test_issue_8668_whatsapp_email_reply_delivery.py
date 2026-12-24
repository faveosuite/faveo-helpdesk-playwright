import re
import uuid

import pytest
from playwright.sync_api import Page, expect


POSTED_AS_AGENT = "Posted as Agent"
POSTED_AS_NOTE = "Posted as Internal Note"


def _json(response):
    assert response.ok, f"{response.url} returned {response.status}"
    return response.json()


def _source_id(page: Page, name: str):
    """Return the id of the ticket source with the given name, or None."""
    body = _json(page.request.get(f"/api/dependency/sources?search-query={name}"))
    data = body.get("data", {})
    sources = data.get("sources", data) if isinstance(data, dict) else data
    if isinstance(sources, dict):
        sources = sources.get("data", [])
    for source in sources or []:
        if str(source.get("name", "")).lower() == name.lower():
            return source.get("id")
    return None


def _tickets_with_source(page: Page, source_id, category="all"):
    body = _json(page.request.get(
        f"/api/agent/ticket-list?category={category}&limit=25&source-ids[]={source_id}"
    ))
    tickets = body.get("data", {}).get("tickets", [])
    if isinstance(tickets, dict):
        tickets = tickets.get("data", [])
    return tickets


def _threads(page: Page, ticket_id):
    body = _json(page.request.get(
        f"/api/agent/ticket-threads/{ticket_id}?limit=100&sort-order=desc&sort_order=desc"
    ))
    data = body.get("data", {})
    return data.get("data", []) if isinstance(data, dict) else []


def _agent_reply_threads(threads):
    return [
        t for t in threads
        if t.get("thread_type_text") == POSTED_AS_AGENT
        and not t.get("is_internal")
        and not t.get("is_description")
    ]


def _has_external_id(thread):
    return any(e.get("external_id") for e in (thread.get("thread_externals") or []))


def _assert_agent_replies_pushed(page: Page, source_name: str):
    source_id = _source_id(page, source_name)
    if source_id is None:
        pytest.skip(f"No '{source_name}' ticket source on this instance")
    checked = 0
    missing = []
    for ticket in _tickets_with_source(page, source_id):
        for thread in _agent_reply_threads(_threads(page, ticket["id"])):
            checked += 1
            if not _has_external_id(thread):
                missing.append((ticket["id"], thread["id"]))
    if checked == 0:
        pytest.skip(
            f"No {source_name} ticket with an agent reply exists; create one by "
            "replying to its notification email (see test case 1)"
        )
    assert not missing, (
        f"Agent replies on {source_name} tickets with no outbound message id "
        f"(ticket id, thread id): {missing}"
    )


def _xsrf_headers(page: Page):
    """Headers the agent panel's axios calls send, built from the signed-in session."""
    headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = re.sub(
                r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"]
            )
    return headers


def _post_reply(page: Page, ticket_id, content: str, internal_note: bool):
    response = page.request.post(
        f"/api/thread/reply/{ticket_id}",
        form={"content": content, "is_internal_note": "1" if internal_note else "0"},
        headers=_xsrf_headers(page),
    )
    body = _json(response)
    assert body.get("success") is not False, f"Reply rejected: {body}"


def _thread_with_text(page: Page, ticket_id, marker: str):
    for thread in _threads(page, ticket_id):
        if marker in str(thread.get("original_body") or thread.get("body") or ""):
            return thread
    return None


@pytest.mark.issue(8668)
def test_agent_replies_on_whatsapp_tickets_are_pushed_to_whatsapp(agent_page: Page):
    """Automates test cases 1 and 2 (server side): every agent reply on a WhatsApp
    ticket, including one that arrived by email, carries the outbound WhatsApp
    message id in thread_externals. Needs a WhatsApp ticket with an agent email
    reply to exist; skips otherwise."""
    _assert_agent_replies_pushed(agent_page, "Whatsapp")


@pytest.mark.issue(8668)
def test_agent_replies_on_facebook_tickets_are_pushed_to_facebook(agent_page: Page):
    """Automates test case 4 (server side): every agent reply on a Facebook ticket,
    including one that arrived by email, carries the outbound message id in
    thread_externals. Skips when no such ticket exists."""
    _assert_agent_replies_pushed(agent_page, "Facebook")


@pytest.mark.issue(8668)
def test_whatsapp_ticket_timeline_shows_agent_reply(agent_page: Page):
    """Automates test case 6 (surrounding feature): a WhatsApp ticket opens in the
    agent panel with the 'Reply' action available, and its agent replies show in
    the timeline as 'Posted as Agent'."""
    source_id = _source_id(agent_page, "Whatsapp")
    if source_id is None:
        pytest.skip("No 'Whatsapp' ticket source on this instance")
    target = None
    for ticket in _tickets_with_source(agent_page, source_id):
        if _agent_reply_threads(_threads(agent_page, ticket["id"])):
            target = ticket
            break
    if target is None:
        pytest.skip("No WhatsApp ticket with an agent reply exists")
    agent_page.goto(f"/thread/{target['id']}")
    expect(agent_page.get_by_role("button", name=re.compile(r"^\s*Reply\s*$")).first).to_be_visible()
    expect(agent_page.get_by_text(POSTED_AS_AGENT).first).to_be_visible()


@pytest.mark.issue(8668)
def test_panel_reply_on_whatsapp_ticket_is_pushed_and_internal_note_is_not(agent_page: Page):
    """Automates test case 'Regression: agent-panel reply on a WhatsApp ticket is still
    delivered, and an internal note is not sent'. Posts a reply and an internal note on
    an open WhatsApp ticket the way the agent panel does (POST api/thread/reply/{ticket}),
    then checks the timeline labels and thread_externals through
    GET api/agent/ticket-threads/{ticketId}, and that both show on the ticket page."""
    source_id = _source_id(agent_page, "Whatsapp")
    if source_id is None:
        pytest.skip("No 'Whatsapp' ticket source on this instance")
    tickets = _tickets_with_source(agent_page, source_id, category="inbox")
    if not tickets:
        pytest.skip("No open WhatsApp ticket to reply on")
    ticket_id = tickets[0]["id"]

    # load the ticket page first so the session's XSRF cookie is current
    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_role("button", name=re.compile(r"^\s*Reply\s*$")).first).to_be_visible()

    suffix = uuid.uuid4().hex[:8]
    reply_text = f"Panel reply test {suffix}"
    note_text = f"Internal only {suffix}"

    _post_reply(agent_page, ticket_id, reply_text, internal_note=False)
    reply = _thread_with_text(agent_page, ticket_id, reply_text)
    assert reply is not None, "The panel reply was not added to the ticket"
    assert reply.get("thread_type_text") == POSTED_AS_AGENT
    assert _has_external_id(reply), (
        "The panel reply on a WhatsApp ticket has no outbound WhatsApp message id "
        "in thread_externals, so it was not sent to the user"
    )

    _post_reply(agent_page, ticket_id, note_text, internal_note=True)
    note = _thread_with_text(agent_page, ticket_id, note_text)
    assert note is not None, "The internal note was not added to the ticket"
    assert note.get("thread_type_text") == POSTED_AS_NOTE
    assert not _has_external_id(note), "The internal note was sent out to WhatsApp"

    agent_page.reload()
    expect(agent_page.get_by_text(reply_text).first).to_be_visible()
    expect(agent_page.get_by_text(note_text).first).to_be_visible()
