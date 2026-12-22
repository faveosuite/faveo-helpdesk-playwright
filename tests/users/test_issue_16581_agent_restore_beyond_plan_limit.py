"""Issue 16581: agents can be brought back beyond the plan's agent limit.

The agent limit comes from the licence code (last four digits). A browser cannot change it,
so these tests only run on a disposable instance that has a limit configured, and only when
FAVEO_ALLOW_LICENCE_LIMIT_TESTS=1 is set. While the bug exists, reproducing it leaves the
helpdesk over its limit: every page then redirects to /400 until an extra agent is
deactivated in the database.
"""
import json
import os
import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

LIMIT_MESSAGE = "exceeded the maximum number of allowed agents"
LIMIT_TEXT_ON_SCREEN = "Sorry! You have exceeded the maximum number of allowed agents in this plan."
MAX_AGENTS_TO_FILL = 15
DEACTIVATION_TIMEOUT_S = 90

pytestmark = pytest.mark.skipif(
    os.environ.get("FAVEO_ALLOW_LICENCE_LIMIT_TESTS") != "1",
    reason="Needs a disposable instance whose licence code carries an agent limit.",
)


def _headers(page: Page) -> dict:
    headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = re.sub(
                r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"]
            )
    return headers


def _first_item(payload):
    """First dict carrying an 'id' anywhere in a JSON payload."""
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and "id" in item:
                return item
        for item in payload:
            found = _first_item(item)
            if found:
                return found
    if isinstance(payload, dict):
        for value in payload.values():
            found = _first_item(value)
            if found:
                return found
    return None


def _get(page: Page, path: str):
    response = page.request.get(path, headers=_headers(page))
    expect(response).to_be_ok()
    return response.json()


def _dependencies(page: Page) -> dict:
    department = _first_item(_get(page, "/api/dependency/departments").get("data"))
    timezone = _first_item(_get(page, "/api/dependency/time-zones").get("data"))
    roles = _get(page, "/api/manage-roles?types[0]=agent&limit=50").get("data")
    role = _first_item(roles)
    assert department and timezone and role, "department, time zone or agent role not found"
    return {"department": department["id"], "timezone": timezone["id"], "role": role["id"]}


def _agent_payload(deps: dict) -> dict:
    suffix = uuid.uuid4().hex[:8]
    return {
        "email": f"qa16581-{suffix}@example.com",
        "user_name": f"qa16581_{suffix}",
        "first_name": "QA16581",
        "last_name": suffix,
        "agent_tzone_id": deps["timezone"],
        "department_ids": [deps["department"]],
        "role_ids": [deps["role"]],
    }


def _create_agent(page: Page, deps: dict, payload: dict = None):
    payload = payload or _agent_payload(deps)
    return page.request.post("/api/admin/agent", data=payload, headers=_headers(page))


def _agent_id(response) -> int:
    body = response.json()
    return (body.get("data") or {}).get("id")


def _deactivate(page: Page, user_ids: list):
    return page.request.post(
        "/api/accounts/bulk-action",
        data={
            "user_ids": user_ids,
            "action": "deactivate",
            "user_role": "agent",
            "action_on_owned_tickets": "close",
            "action_on_assigned_tickets": "surrender",
        },
        headers=_headers(page),
    )


def _is_active(page: Page, agent_id: int) -> bool:
    response = page.request.get(f"/api/admin/agent/{agent_id}", headers=_headers(page))
    body = response.json()
    agent = (body.get("data") or {}).get("agent") or {}
    return bool(agent.get("active"))


def _wait_until_inactive(page: Page, agent_id: int) -> bool:
    deadline = time.monotonic() + DEACTIVATION_TIMEOUT_S
    while _is_active(page, agent_id):
        if time.monotonic() > deadline:
            return False
    return True


@pytest.fixture
def at_limit_with_spare(admin_page: Page):
    """One deactivated spare agent, and the remaining agent slots filled up to the limit."""
    admin_page.goto("/agent/list")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))
    deps = _dependencies(admin_page)

    spare_response = _create_agent(admin_page, deps)
    if not spare_response.ok:
        if LIMIT_MESSAGE in spare_response.text():
            pytest.skip("Instance is already at its agent limit; no room to prepare a spare agent.")
        pytest.fail(f"Could not create spare agent: {spare_response.text()}")
    spare_id = _agent_id(spare_response)

    deactivation = _deactivate(admin_page, [spare_id])
    if not deactivation.ok:
        pytest.skip(f"Agent deactivation unavailable here (queue?): {deactivation.text()}")
    if not _wait_until_inactive(admin_page, spare_id):
        pytest.skip("Deactivation job did not run; is the 'deactivation' queue worker running?")

    fillers = []
    limit_reached = False
    for _ in range(MAX_AGENTS_TO_FILL):
        response = _create_agent(admin_page, deps)
        if response.ok:
            fillers.append(_agent_id(response))
            continue
        if LIMIT_MESSAGE in response.text():
            limit_reached = True
            break
        pytest.fail(f"Unexpected error while filling agent slots: {response.text()}")

    if not limit_reached:
        if fillers:
            _deactivate(admin_page, fillers)
        pytest.skip("No agent limit reached; the licence code on this instance carries no low limit.")

    yield {"deps": deps, "spare_id": spare_id, "fillers": fillers}

    # Leave the instance as found: deactivate every agent this test created that is still active.
    created = [agent_id for agent_id in fillers + [spare_id] if _is_active(admin_page, agent_id)]
    if created:
        _deactivate(admin_page, created)


def _open_restore_dialog(page: Page, agent_id: int):
    page.goto(f"/agent/{agent_id}")
    expect(page).not_to_have_url(re.compile(r"/400$"))
    page.get_by_role("button", name="Restore Account").click()
    expect(page.get_by_role("heading", name="Restore Account")).to_be_visible()
    expect(page.get_by_text("Are you sure ?")).to_be_visible()


@pytest.mark.issue(16581)
def test_creating_agent_beyond_limit_is_refused(admin_page: Page, at_limit_with_spare):
    """Automates 'Creating an agent beyond the plan limit is refused with the upgrade message (regression check)'."""
    response = _create_agent(admin_page, at_limit_with_spare["deps"])
    expect(response).not_to_be_ok()
    assert LIMIT_MESSAGE in response.text()

    admin_page.goto("/agent/list")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))
    expect(admin_page.get_by_role("link", name="Create Agent")).to_be_visible()


@pytest.mark.issue(16581)
def test_refused_agent_is_not_stored(admin_page: Page, at_limit_with_spare):
    """Automates 'Creating an agent beyond the plan limit is refused with the upgrade message (regression check)': the refused agent is not stored."""
    payload = _agent_payload(at_limit_with_spare["deps"])
    response = _create_agent(admin_page, at_limit_with_spare["deps"], payload)
    expect(response).not_to_be_ok()
    assert LIMIT_MESSAGE in response.text()

    for active in ("1", "0"):
        listing = admin_page.request.get(
            f"/api/admin/get-users-list?active={active}&search-query={payload['user_name']}",
            headers=_headers(admin_page),
        )
        expect(listing).to_be_ok()
        assert payload["email"] not in listing.text()


@pytest.mark.issue(16581)
def test_restore_deactivated_agent_is_refused_at_limit(admin_page: Page, at_limit_with_spare):
    """Automates 'Restoring a deactivated agent is refused when the plan's agent limit is already reached'."""
    spare_id = at_limit_with_spare["spare_id"]
    response = admin_page.request.post(
        f"/api/account/restore/{spare_id}", data={}, headers=_headers(admin_page)
    )
    expect(response).not_to_be_ok()
    assert LIMIT_MESSAGE in response.text(), response.text()
    assert not _is_active(admin_page, spare_id)

    admin_page.goto("/agent/list")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))


@pytest.mark.issue(16581)
def test_restore_from_profile_dialog_is_refused_at_limit(admin_page: Page, at_limit_with_spare):
    """Automates 'Restoring a deactivated agent is refused when the plan's agent limit is already reached' through the Restore Account dialog."""
    spare_id = at_limit_with_spare["spare_id"]
    _open_restore_dialog(admin_page, spare_id)

    admin_page.get_by_role("button", name="Restore", exact=True).click()
    expect(admin_page.get_by_text(LIMIT_TEXT_ON_SCREEN)).to_be_visible()
    assert not _is_active(admin_page, spare_id)

    admin_page.goto("/")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))
    admin_page.goto("/agent/list")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))


@pytest.mark.issue(16581)
def test_restore_dialog_shows_error_when_restore_fails(admin_page: Page, at_limit_with_spare):
    """Automates 'Restore dialog shows the server's error message when a restore fails'."""
    spare_id = at_limit_with_spare["spare_id"]
    _open_restore_dialog(admin_page, spare_id)

    admin_page.get_by_role("button", name="Restore", exact=True).click()
    expect(admin_page.get_by_text(LIMIT_TEXT_ON_SCREEN)).to_be_visible()

    admin_page.reload()
    expect(admin_page.get_by_role("button", name="Restore Account")).to_be_visible()
    assert not _is_active(admin_page, spare_id)


@pytest.mark.issue(16581)
def test_restore_succeeds_when_one_slot_is_free(admin_page: Page, at_limit_with_spare):
    """Automates 'Restoring a deactivated agent succeeds when one agent slot is free (boundary)'."""
    spare_id = at_limit_with_spare["spare_id"]
    fillers = at_limit_with_spare["fillers"]
    if not fillers:
        pytest.skip("No agent created by this test can be deactivated to free a slot.")
    freed = fillers[-1]
    expect(_deactivate(admin_page, [freed])).to_be_ok()
    if not _wait_until_inactive(admin_page, freed):
        pytest.skip("Deactivation job did not run; is the 'deactivation' queue worker running?")

    _open_restore_dialog(admin_page, spare_id)
    admin_page.get_by_role("button", name="Restore", exact=True).click()
    expect(admin_page.get_by_text("User restored successfully")).to_be_visible()
    assert _is_active(admin_page, spare_id)

    admin_page.goto("/")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))
    admin_page.goto("/agent/list")
    expect(admin_page).not_to_have_url(re.compile(r"/400$"))


@pytest.mark.issue(16581)
def test_bulk_restore_is_refused_at_limit(admin_page: Page, at_limit_with_spare):
    """Automates 'Bulk restore of deactivated agents is refused when it would exceed the agent limit'."""
    spare_id = at_limit_with_spare["spare_id"]
    response = admin_page.request.post(
        "/api/accounts/bulk-action",
        data={"user_ids": [spare_id], "action": "restore"},
        headers=_headers(admin_page),
    )
    expect(response).not_to_be_ok()
    assert LIMIT_MESSAGE in response.text(), json.dumps(response.json())
    assert not _is_active(admin_page, spare_id)
