import re
import uuid

import pytest
from playwright.sync_api import Page, expect

REPLY_PLACEHOLDER = "Type a reply to the requester..."
EDITOR_IFRAME = "iframe[id*='mini_tinymce_editor_ticket_thread_reply']"


def _csrf_headers(page: Page) -> dict:
    headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    meta = page.locator("meta[name='csrf-token']")
    if meta.count():
        token = meta.first.get_attribute("content")
        if token:
            headers["X-CSRF-TOKEN"] = token
    return headers


def _ticket_details(page: Page, ticket_id) -> dict:
    res = page.request.get(f"/api/agent/ticket-details/{ticket_id}")
    assert res.ok, f"ticket-details failed: {res.status}"
    return res.json()["data"]["ticket"]


def _list_from(payload: dict, key: str) -> list:
    data = payload.get("data", payload)
    items = data.get(key, data) if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = items.get("data", [])
    return items or []


def _ids(items) -> set:
    return {i.get("id") for i in (items or [])}


def _emails(items) -> set:
    return {str(i.get("email") or "").lower() for i in (items or [])}


def _add_collaborators(page: Page, ticket_id, user_ids) -> None:
    page.goto(f"/thread/{ticket_id}")
    res = page.request.post(
        "/api/ticket/collaborators",
        data={"collaborator-ids": list(user_ids), "ticket-id": ticket_id},
        headers=_csrf_headers(page),
    )
    assert res.ok, f"adding collaborators failed: {res.status}"


def _prepare_ticket_with_collaborator(page: Page):
    """Find an open, unmerged ticket and add one registered user to it as a Cc collaborator."""
    page.goto("/tickets")
    tickets = _list_from(page.request.get("/api/dependency/tickets?limit=20").json(), "tickets")
    users = _list_from(page.request.get("/api/dependency/users?limit=50").json(), "users")
    for t in tickets:
        details = _ticket_details(page, t["id"])
        if details.get("parent_id"):
            continue
        requester_id = (details.get("user") or {}).get("id")
        existing = {c.get("id") for c in details.get("collaborators") or []}
        candidate = next((u for u in users if u.get("id") not in existing and u.get("id") != requester_id), None)
        if not candidate:
            continue
        page.goto(f"/thread/{t['id']}")
        res = page.request.post(
            "/api/ticket/collaborators",
            data={"collaborator-ids": [candidate["id"]], "ticket-id": t["id"]},
            headers=_csrf_headers(page),
        )
        assert res.ok, f"adding collaborator failed: {res.status}"
        return t["id"], candidate["id"]
    pytest.skip("No open ticket and spare user available to set up collaborators")


def _prepare_ticket(page: Page, how_many: int = 1, predicate=None):
    """Find an unmerged ticket (optionally matching predicate) and add how_many spare users as Cc collaborators.
    Returns (ticket_id, list of user dicts that were added)."""
    page.goto("/tickets")
    users = _list_from(page.request.get("/api/dependency/users?limit=50").json(), "users")
    tickets = _list_from(page.request.get("/api/dependency/tickets?limit=30").json(), "tickets")
    for t in tickets:
        details = _ticket_details(page, t["id"])
        if details.get("parent_id"):
            continue
        if predicate and not predicate(details):
            continue
        requester_id = (details.get("user") or {}).get("id")
        taken = _ids(details.get("collaborators")) | _ids(details.get("bcc_recipients")) | _ids(details.get("to_recipients"))
        spare = [u for u in users if u.get("id") not in taken and u.get("id") != requester_id and u.get("name")]
        if len(spare) < how_many:
            continue
        chosen = spare[:how_many]
        if chosen:
            _add_collaborators(page, t["id"], [u["id"] for u in chosen])
        return t["id"], chosen
    pytest.skip("No suitable ticket and spare users available for this case")


def _send_reply_in_ui(page: Page, text: str) -> None:
    editor = page.frame_locator(EDITOR_IFRAME).locator("body")
    expect(editor).to_be_visible()
    editor.click()
    editor.type(text)
    send = page.get_by_role("button", name="Send", exact=True)
    expect(send).to_be_enabled()
    with page.expect_response(lambda r: "api/thread/reply/" in r.url and r.request.method == "POST") as info:
        send.click()
    assert info.value.ok, f"reply request failed: {info.value.status}"


def _cc_button(page: Page):
    return page.get_by_role("button", name=re.compile(r"^\s*Cc\b")).first


@pytest.mark.issue(16552)
def test_reply_box_shows_cc_count_for_existing_collaborators(agent_page: Page):
    """Automates: Reply box shows the Cc and Bcc counts for collaborators already on an email ticket."""
    ticket_id, _user_id = _prepare_ticket_with_collaborator(agent_page)
    cc_count = len(_ticket_details(agent_page, ticket_id).get("collaborators") or [])
    assert cc_count >= 1

    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_placeholder("Type a reply to the requester...")).to_be_visible()
    cc_button = agent_page.get_by_role("button", name=re.compile(r"^\s*Cc\b")).first
    expect(cc_button).to_be_visible()
    expect(cc_button).to_have_text(re.compile(rf"Cc\s*{cc_count}\b"))


@pytest.mark.issue(16552)
def test_agent_reply_keeps_existing_collaborators(agent_page: Page):
    """Automates: Agent reply without touching Cc/Bcc keeps the ticket's existing collaborators."""
    ticket_id, user_id = _prepare_ticket_with_collaborator(agent_page)
    agent_page.goto(f"/thread/{ticket_id}")

    editor = agent_page.frame_locator("iframe[id*='mini_tinymce_editor_ticket_thread_reply']").locator("body")
    expect(editor).to_be_visible()
    editor.click()
    editor.type(f"QA reply 16552 {uuid.uuid4().hex[:8]}")

    send = agent_page.get_by_role("button", name="Send", exact=True)
    expect(send).to_be_enabled()
    with agent_page.expect_response(lambda r: "api/thread/reply/" in r.url and r.request.method == "POST") as info:
        send.click()
    assert info.value.ok

    collaborator_ids = {c.get("id") for c in _ticket_details(agent_page, ticket_id).get("collaborators") or []}
    assert user_id in collaborator_ids, "Collaborator was removed by a reply that did not change Cc"


@pytest.mark.issue(16552)
def test_reply_box_cc_list_has_existing_collaborators_ticked(agent_page: Page):
    """Automates: Reply box shows the Cc and Bcc counts for collaborators already on an email ticket (step 3: Cc list has every collaborator ticked)."""
    ticket_id, _chosen = _prepare_ticket(agent_page, how_many=2)
    cc_count = len(_ticket_details(agent_page, ticket_id).get("collaborators") or [])
    assert cc_count >= 2

    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_placeholder(REPLY_PLACEHOLDER)).to_be_visible()
    _cc_button(agent_page).click()
    menu = agent_page.locator("ul.replybox-menu")
    expect(menu).to_be_visible()
    expect(menu.locator("li.replybox-item.active")).to_have_count(cc_count)


@pytest.mark.issue(16552)
def test_reply_box_shows_bcc_count_on_email_conversation(agent_page: Page):
    """Automates: Reply box shows the Cc and Bcc counts for collaborators already on an email ticket (step 5: Bcc count on an email conversation)."""
    agent_page.goto("/tickets")
    tickets = _list_from(agent_page.request.get("/api/dependency/tickets?limit=50").json(), "tickets")
    target = None
    for t in tickets:
        details = _ticket_details(agent_page, t["id"])
        if details.get("is_email_ticket") and details.get("bcc_recipients") and not details.get("parent_id"):
            target = (t["id"], len(details["bcc_recipients"]))
            break
    if not target:
        pytest.skip("No email conversation with a Bcc recipient exists")
    ticket_id, bcc_count = target

    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_placeholder(REPLY_PLACEHOLDER)).to_be_visible()
    bcc_button = agent_page.get_by_role("button", name=re.compile(r"^\s*Bcc\b")).first
    expect(bcc_button).to_be_visible()
    expect(bcc_button).to_have_text(re.compile(rf"Bcc\s*{bcc_count}\b"))


@pytest.mark.issue(16552)
def test_agent_reply_appears_and_collaborators_survive_reload(agent_page: Page):
    """Automates: Agent reply without touching Cc/Bcc keeps the ticket's existing collaborators (reply shown in Conversation, both collaborators kept after reload)."""
    ticket_id, chosen = _prepare_ticket(agent_page, how_many=2)
    agent_page.goto(f"/thread/{ticket_id}")
    text = f"QA reply 16552 {uuid.uuid4().hex[:8]}"
    _send_reply_in_ui(agent_page, text)
    expect(agent_page.get_by_text(text).first).to_be_visible()

    agent_page.reload()
    expect(agent_page.get_by_placeholder(REPLY_PLACEHOLDER)).to_be_visible()
    collaborator_ids = _ids(_ticket_details(agent_page, ticket_id).get("collaborators"))
    for user in chosen:
        assert user["id"] in collaborator_ids, f"Collaborator {user['id']} was removed by the reply"


@pytest.mark.issue(16552)
def test_unregistered_bcc_address_is_dropped(agent_page: Page):
    """Automates: Bcc typed for an address that is not a registered user is dropped (server side, through the reply endpoint)."""
    ticket_id, _chosen = _prepare_ticket(agent_page, how_many=0, predicate=lambda d: bool(d.get("is_email_ticket")))
    details = _ticket_details(agent_page, ticket_id)
    keep_cc = sorted(e for e in _emails(details.get("collaborators")) if e)
    keep_bcc = sorted(e for e in _emails(details.get("bcc_recipients")) if e)
    unknown = f"qa-unregistered-{uuid.uuid4().hex[:10]}@example.com"

    agent_page.goto(f"/thread/{ticket_id}")
    res = agent_page.request.post(
        f"/api/thread/reply/{ticket_id}",
        data={"content": f"QA bcc check {uuid.uuid4().hex[:8]}", "cc": keep_cc, "bcc": keep_bcc + [unknown]},
        headers=_csrf_headers(agent_page),
    )
    assert res.ok, f"reply failed: {res.status}"

    after = _ticket_details(agent_page, ticket_id)
    assert unknown not in _emails(after.get("bcc_recipients"))
    assert unknown not in _emails(after.get("collaborators"))
    assert unknown not in _emails(after.get("to_recipients"))


@pytest.mark.issue(16552)
def test_invalid_cc_or_bcc_email_is_rejected(agent_page: Page):
    """Automates: Invalid email in Cc or Bcc is rejected (reply endpoint validation; collaborators unchanged)."""
    ticket_id, _chosen = _prepare_ticket(agent_page, how_many=1)
    before = _ids(_ticket_details(agent_page, ticket_id).get("collaborators"))

    agent_page.goto(f"/thread/{ticket_id}")
    bad_cc = agent_page.request.post(
        f"/api/thread/reply/{ticket_id}",
        data={"content": "QA invalid cc", "cc": ["bad"]},
        headers=_csrf_headers(agent_page),
    )
    assert bad_cc.status >= 400, f"invalid Cc was accepted: {bad_cc.status}"

    bad_bcc = agent_page.request.post(
        f"/api/thread/reply/{ticket_id}",
        data={"content": "QA invalid bcc", "bcc": ["abc@"]},
        headers=_csrf_headers(agent_page),
    )
    assert bad_bcc.status >= 400, f"invalid Bcc was accepted: {bad_bcc.status}"

    after = _ids(_ticket_details(agent_page, ticket_id).get("collaborators"))
    assert after == before


@pytest.mark.issue(16552)
def test_agent_can_untick_one_cc_collaborator_on_reply(agent_page: Page):
    """Automates: Agent can deliberately remove a collaborator from the Cc list on reply."""
    ticket_id, chosen = _prepare_ticket(agent_page, how_many=2)
    kept, removed = chosen[0], chosen[1]
    cc_count = len(_ticket_details(agent_page, ticket_id).get("collaborators") or [])

    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_placeholder(REPLY_PLACEHOLDER)).to_be_visible()
    cc_button = _cc_button(agent_page)
    cc_button.click()
    menu = agent_page.locator("ul.replybox-menu")
    expect(menu).to_be_visible()
    target = menu.locator("li.replybox-item.active", has_text=removed["name"]).first
    expect(target).to_be_visible()
    target.click()
    expect(cc_button).to_have_text(re.compile(rf"Cc\s*{cc_count - 1}\b"))

    _send_reply_in_ui(agent_page, f"QA untick {uuid.uuid4().hex[:8]}")
    agent_page.reload()
    collaborator_ids = _ids(_ticket_details(agent_page, ticket_id).get("collaborators"))
    assert removed["id"] not in collaborator_ids
    assert kept["id"] in collaborator_ids


@pytest.mark.issue(16552)
def test_client_reply_keeps_collaborators(client_page: Page, admin_page: Page):
    """Automates: Client view: a requester's reply from the client panel does not drop collaborators (reply sent through the client panel's reply endpoint, checked from the agent side)."""
    client_page.goto("/")
    client_tickets = _list_from(client_page.request.get("/api/client/ticket-list").json(), "tickets")
    if not client_tickets:
        pytest.skip("The client has no tickets")
    ticket_id = client_tickets[0]["id"]

    admin_page.goto("/tickets")
    details = _ticket_details(admin_page, ticket_id)
    requester_id = (details.get("user") or {}).get("id")
    taken = _ids(details.get("collaborators")) | _ids(details.get("bcc_recipients"))
    users = _list_from(admin_page.request.get("/api/dependency/users?limit=50").json(), "users")
    spare = next((u for u in users if u.get("id") not in taken and u.get("id") != requester_id), None)
    if not spare:
        pytest.skip("No spare user to add as collaborator")
    _add_collaborators(admin_page, ticket_id, [spare["id"]])

    res = client_page.request.post(
        f"/api/thread/reply/{ticket_id}",
        data={"content": f"QA client reply {uuid.uuid4().hex[:8]}", "panel": "client"},
        headers=_csrf_headers(client_page),
    )
    assert res.ok, f"client reply failed: {res.status}"

    after = _ids(_ticket_details(admin_page, ticket_id).get("collaborators"))
    assert spare["id"] in after, "Client reply removed an existing collaborator"


@pytest.mark.issue(16552)
def test_ticket_properties_offers_cc_field(agent_page: Page):
    """Automates: Ticket Properties offers a Cc field to add collaborators (steps 1-2: Bcc and Cc fields shown in the properties panel)."""
    def from_email(d):
        return bool(d.get("is_email_ticket")) or ((d.get("source") or {}).get("name") == "Email")

    ticket_id, _chosen = _prepare_ticket(agent_page, how_many=0, predicate=from_email)
    agent_page.goto(f"/thread/{ticket_id}")
    panel = agent_page.locator(".timeline-details")
    expect(panel).to_be_visible()
    expect(panel.get_by_text("Bcc", exact=True).first).to_be_visible()
    expect(panel.get_by_text("Cc", exact=True).first).to_be_visible()
