import json
import datetime

import pytest
from playwright.sync_api import Page, expect


FAILURE_TEXT = "thread() on null"
UNKNOWN_TICKET_ID = 2147483647


def _today() -> str:
    return datetime.date.today().strftime("%Y-%m-%d")


def _cron_logs(page: Page, command: str, status: str) -> dict:
    """Calls the endpoint the System Logs cron table uses (GET api/logs/{type})."""
    response = page.request.get(
        "/api/logs/cron",
        params={"command": command, "status": status, "created_at": _today()},
    )
    assert response.ok, f"cron log endpoint returned {response.status}"
    payload = response.json()
    assert "data" in payload, "cron log endpoint must return its paginated payload"
    return payload["data"]


def _rows(paginated: dict) -> list:
    return paginated.get("data", []) if isinstance(paginated, dict) else []


def _csrf_token(page: Page) -> str:
    page.goto("/tickets")
    meta = page.locator('meta[name="csrf-token"]')
    expect(meta).to_have_count(1)
    token = meta.get_attribute("content")
    assert token, "the agent panel layout must expose a csrf-token meta tag"
    return token


def _json_headers(token: str) -> dict:
    return {"X-CSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}


def _ticket_ids(page: Page, category: str, limit: int = 10) -> list:
    """Ticket ids from GET api/agent/ticket-list (the inbox list endpoint), newest id first."""
    response = page.request.get(
        "/api/agent/ticket-list",
        params={"category": category, "limit": limit, "sort-field": "id", "sort-order": "desc"},
    )
    assert response.ok, f"ticket list endpoint returned {response.status}"
    tickets = response.json().get("data", {}).get("tickets", [])
    return [int(ticket["id"]) for ticket in tickets if "id" in ticket]


def _agent_permission_keys(page: Page) -> list:
    """Agent panel permissions of the signed-in user, from GET api/get-auth-info."""
    response = page.request.get("/api/get-auth-info")
    assert response.ok, f"auth info endpoint returned {response.status}"
    permissions = response.json().get("data", {}).get("permissions", {})
    keys = []
    for item in permissions.get("agent_panel_permissions", []) or []:
        if isinstance(item, dict):
            keys.append(item.get("key"))
        else:
            keys.append(item)
    return keys


@pytest.mark.issue(14887)
@pytest.mark.parametrize("command", ["facebook:fetch", "instagram:fetch", "whatsapp:fetch"])
def test_fetch_command_did_not_fail_on_reply_to_deleted_ticket(admin_page: Page, command: str):
    """Automates the final checks of the cases 'facebook:fetch / instagram:fetch / whatsapp:fetch does not
    fail when a user replies on a ticket that was deleted forever'.

    The message has to be sent from the real social channel by hand, before this test runs on the same day.
    The test then reads today's cron logs. It fails while any failed run of the command recorded the
    'Call to a member function thread() on null' error. It is skipped when the command has not run today.
    """
    failed = _cron_logs(admin_page, command, "failed")
    completed = _cron_logs(admin_page, command, "completed")

    if not _rows(failed) and not _rows(completed):
        pytest.skip(f"{command} has not run today; send the reply from the channel and run the command first")

    failed_text = json.dumps(_rows(failed))
    assert FAILURE_TEXT not in failed_text, (
        f"{command} failed with 'Call to a member function thread() on null' while processing a reply "
        "for a ticket that no longer exists"
    )


@pytest.mark.issue(14887)
def test_delete_forever_without_ticket_ids_is_rejected(admin_page: Page):
    """Automates 'Delete Forever rejects empty and unknown ticket ids', step 1 (regression check of the
    delete-forever action used to reproduce the issue)."""
    token = _csrf_token(admin_page)
    response = admin_page.request.post("/api/ticket/delete-forever", data={}, headers=_json_headers(token))
    assert not response.ok, "an empty delete-forever request must not succeed"
    assert "Please select tickets." in response.text()


@pytest.mark.issue(14887)
def test_delete_forever_with_unknown_ticket_id_is_rejected(admin_page: Page):
    """Automates 'Delete Forever rejects empty and unknown ticket ids', step 2."""
    token = _csrf_token(admin_page)
    response = admin_page.request.post(
        "/api/ticket/delete-forever",
        data={"ticket-ids": [UNKNOWN_TICKET_ID]},
        headers=_json_headers(token),
    )
    assert not response.ok, "deleting a ticket id that does not exist must not succeed"
    assert "Not found" in response.text()


@pytest.mark.issue(14887)
def test_delete_forever_with_string_ticket_ids_is_rejected_and_deletes_nothing(admin_page: Page):
    """Automates 'Delete Forever rejects empty and unknown ticket ids', steps 3 and 4: ticket-ids sent as a
    string is refused with 'incorrect input format', and the existing tickets are still listed afterwards."""
    token = _csrf_token(admin_page)

    open_before = _ticket_ids(admin_page, "inbox")
    deleted_before = _ticket_ids(admin_page, "deleted")
    if not open_before and not deleted_before:
        pytest.skip("no tickets exist to confirm that nothing is deleted")

    target = str((deleted_before or open_before)[0])
    response = admin_page.request.post(
        "/api/ticket/delete-forever",
        data={"ticket-ids": target},
        headers=_json_headers(token),
    )
    assert not response.ok, "ticket-ids sent as a string must not be accepted"
    assert "incorrect input format" in response.text()

    open_after = _ticket_ids(admin_page, "inbox")
    deleted_after = _ticket_ids(admin_page, "deleted")
    for ticket_id in open_before:
        assert ticket_id in open_after, f"ticket {ticket_id} disappeared from the inbox after a rejected request"
    for ticket_id in deleted_before:
        assert ticket_id in deleted_after, f"deleted ticket {ticket_id} was removed by a rejected request"


@pytest.mark.issue(14887)
def test_delete_forever_unavailable_to_agent_without_delete_ticket(agent_page: Page, admin_page: Page):
    """Automates 'Delete Forever is unavailable to an agent without the delete_ticket permission'.

    Runs only when the agent fixture's role lacks delete_ticket and the agent can see a ticket in Deleted
    status; otherwise it is skipped, because the case's precondition is not met.
    """
    if "delete_ticket" in _agent_permission_keys(agent_page):
        pytest.skip("the agent fixture's role has delete_ticket; this case needs an agent without it")

    deleted_ids = _ticket_ids(agent_page, "deleted")
    if not deleted_ids:
        pytest.skip("the agent cannot see any ticket in Deleted status")
    ticket_id = deleted_ids[0]

    # Step 1-2: open the deleted list, select the ticket, and check the button is not offered.
    agent_page.goto("/tickets?category=deleted")
    row_checkbox = agent_page.locator(f'input[name="check-row"][id="{ticket_id}"]')
    expect(row_checkbox).to_be_visible()
    row_checkbox.check()
    expect(agent_page.get_by_role("button", name="Change Status")).to_be_visible()
    expect(agent_page.get_by_role("button", name="Delete Forever")).to_have_count(0)

    # Step 3: the endpoint itself refuses the agent.
    token = _csrf_token(agent_page)
    response = agent_page.request.post(
        "/api/ticket/delete-forever",
        data={"ticket-ids": [ticket_id]},
        headers=_json_headers(token),
    )
    assert not response.ok, "an agent without delete_ticket must not be able to delete tickets forever"
    assert "Selected tickets have been deleted permanently." not in response.text()

    # Step 4: the ticket still exists.
    assert ticket_id in _ticket_ids(admin_page, "deleted", limit=100), (
        f"ticket {ticket_id} no longer exists after a refused delete-forever request"
    )
