import json
import uuid

import pytest
from playwright.sync_api import Page, expect


PROBLEM_VIEW = "/panel/service-desk/problem/{}/show"
CHANGE_VIEW = "/panel/service-desk/changes/{}/show"


# ---------------------------------------------------------------- helpers

def _xsrf_headers(page: Page) -> dict:
    """Laravel accepts the XSRF-TOKEN cookie back as the X-XSRF-TOKEN header."""
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            value = (
                cookie["value"]
                .replace("%3D", "=")
                .replace("%2F", "/")
                .replace("%2B", "+")
            )
            return {"X-XSRF-TOKEN": value, "Accept": "application/json"}
    return {"Accept": "application/json"}


def _get_json(page: Page, path: str) -> dict:
    response = page.request.get(path, headers={"Accept": "application/json"})
    assert response.ok, f"GET {path} returned {response.status}"
    return response.json()


def _problem(page: Page, problem_id) -> dict:
    return _get_json(page, f"/service-desk/api/problem/{problem_id}")["data"]


def _attached_change_ids(page: Page, problem_id) -> list:
    return [c["id"] for c in (_problem(page, problem_id).get("attach_change") or [])]


def _problems_linked_to_change(page: Page, change_id) -> list:
    return _get_json(
        page, f"/service-desk/api/problem-list?limit=50&change_ids[]={change_id}"
    )["data"].get("problems", [])


def _change_log_entries(page: Page, change_id) -> list:
    body = _get_json(page, f"/service-desk/api/change-log/{change_id}?limit=50")
    return body["data"]["change_activity_logs"]["data"]


def _change_log_text(page: Page, change_id) -> str:
    return json.dumps(_change_log_entries(page, change_id))


def _problem_log_text(page: Page, problem_id, limit: int = 50) -> str:
    return json.dumps(
        _get_json(page, f"/service-desk/api/problem-log/{problem_id}?limit={limit}")
    )


def _free_problem(page: Page):
    problems = _get_json(page, "/service-desk/api/problem-list?limit=50")["data"].get("problems", [])
    for candidate in problems:
        detail = _problem(page, candidate["id"])
        if not detail.get("attach_change"):
            return detail
    return None


def _free_changes(page: Page, count: int) -> list:
    changes = _get_json(page, "/service-desk/api/change-list?limit=50")["data"].get("changes", [])
    free = []
    for candidate in changes:
        if not _problems_linked_to_change(page, candidate["id"]):
            free.append(candidate)
            if len(free) == count:
                break
    return free


def _find_free_problem_and_change(page: Page):
    """A problem with no change attached and a change linked to no problem."""
    problem = _free_problem(page)
    changes = _free_changes(page, 1)
    if problem is None or not changes:
        pytest.skip("Needs a problem without a change and a change without a problem")
    return problem, changes[0]


def _api_detach(page: Page, problem_id, change_id) -> None:
    page.request.delete(
        f"/service-desk/api/problem-detach-change/{problem_id}/{change_id}",
        headers=_xsrf_headers(page),
    )


def _open_associate_menu(page: Page, problem_id) -> None:
    page.goto(PROBLEM_VIEW.format(problem_id))
    page.get_by_role("button", name="Associate", exact=True).click()
    expect(page.get_by_role("menu", name="Associate")).to_be_visible()


def _attach_existing_change_via_ui(page: Page, problem_id, change: dict) -> None:
    """Associate > Attach Existing Change > pick the change > Proceed."""
    _open_associate_menu(page, problem_id)
    page.get_by_role("menuitem", name="Attach Existing Change").click()
    proceed = page.get_by_role("button", name="Proceed")
    expect(proceed).to_be_disabled()
    search_text = change["subject"][:25]
    search = page.locator(".faveo-dynamic-select input").first
    search.click()
    search.fill(search_text)
    page.get_by_role("option").filter(has_text=search_text).first.click()
    expect(proceed).to_be_enabled()
    proceed.click()
    expect(page.get_by_text("Change Attached Successfully")).to_be_visible()


def _detach_change_via_ui(page: Page, problem_id) -> None:
    """Associate > Detach <change subject> > Detach."""
    _open_associate_menu(page, problem_id)
    expect(page.get_by_role("menuitem", name="Attach Existing Change")).to_have_count(0)
    page.get_by_role("menuitem").filter(has_text="Detach").first.click()
    page.locator("#submit_btn").click()
    expect(page.get_by_text("Change Detached Successfully")).to_be_visible()


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def linked_pair(admin_page: Page):
    """Attach a free change to a free problem through the API, then detach it afterwards."""
    problem, change = _find_free_problem_and_change(admin_page)
    change_log_before = _change_log_text(admin_page, change["id"])
    response = admin_page.request.post(
        f"/service-desk/api/problem-attach-change/{problem['id']}/{change['id']}",
        headers=_xsrf_headers(admin_page),
    )
    assert response.ok, f"attach returned {response.status}"
    yield problem, change, change_log_before
    _api_detach(admin_page, problem["id"], change["id"])


@pytest.fixture
def free_pair(admin_page: Page):
    """A free problem and a free change; any link the test makes is removed afterwards."""
    problem, change = _find_free_problem_and_change(admin_page)
    yield problem, change
    if change["id"] in _attached_change_ids(admin_page, problem["id"]):
        _api_detach(admin_page, problem["id"], change["id"])


# ---------------------------------------------------------------- tests kept from the first version

@pytest.mark.issue(16354)
def test_change_view_lists_problem_it_was_attached_to(admin_page: Page, linked_pair):
    """Automates: A Change attached from a Problem is listed under Associated Problems on the Change view."""
    problem, change, _ = linked_pair

    detail = _get_json(admin_page, f"/service-desk/api/problem/{problem['id']}")["data"]
    assert change["id"] in [c["id"] for c in detail.get("attach_change", [])]

    admin_page.goto(CHANGE_VIEW.format(change["id"]))
    tab = admin_page.get_by_text("Associated Problems", exact=True)
    expect(tab).to_be_visible()
    tab.click()
    expect(admin_page.get_by_text(problem["identifier"]).first).to_be_visible()


@pytest.mark.issue(16354)
def test_change_activity_log_records_problem_attach(admin_page: Page, linked_pair):
    """Automates: Attaching a Change from a Problem is recorded in the Change's Activity Log."""
    problem, change, change_log_before = linked_pair
    identifier = problem["identifier"]

    change_log_after = _change_log_text(admin_page, change["id"])
    assert change_log_after.count(identifier) > change_log_before.count(identifier), (
        f"No activity entry on change {change['identifier']} mentions problem {identifier}"
    )

    admin_page.goto(CHANGE_VIEW.format(change["id"]))
    admin_page.get_by_text("Activity Log", exact=True).first.click()
    expect(admin_page.get_by_text(identifier).first).to_be_visible()


@pytest.mark.issue(16354)
def test_problem_side_still_shows_and_logs_change(admin_page: Page, linked_pair):
    """Automates: Existing links still work: the Problem view keeps showing the Change and logging the attach."""
    problem, change, _ = linked_pair

    problem_log = _problem_log_text(admin_page, problem["id"])
    assert change["identifier"] in problem_log

    admin_page.goto(PROBLEM_VIEW.format(problem["id"]))
    changes_tab = admin_page.get_by_text("Associated Changes", exact=True)
    expect(changes_tab).to_be_visible()
    changes_tab.click()
    expect(admin_page.get_by_text(change["subject"]).first).to_be_visible()


@pytest.mark.issue(16354)
def test_attach_to_unknown_change_is_rejected(admin_page: Page):
    """Automates: Attaching to a Problem or Change that does not exist is rejected."""
    problems = _get_json(admin_page, "/service-desk/api/problem-list?limit=1")["data"].get("problems", [])
    if not problems:
        pytest.skip("Needs at least one problem")
    missing_id = 900000000 + (uuid.uuid4().int % 99999999)
    response = admin_page.request.post(
        f"/service-desk/api/problem-attach-change/{problems[0]['id']}/{missing_id}",
        headers=_xsrf_headers(admin_page),
    )
    assert not response.ok


# ---------------------------------------------------------------- tests added for the review

@pytest.mark.issue(16354)
def test_attach_via_associate_dialog_shows_on_both_views(admin_page: Page, free_pair):
    """Automates: A Change attached from a Problem is listed under Associated Problems on the Change view (UI path)."""
    problem, change = free_pair

    _attach_existing_change_via_ui(admin_page, problem["id"], change)

    changes_tab = admin_page.get_by_text("Associated Changes", exact=True)
    expect(changes_tab).to_be_visible()
    changes_tab.click()
    expect(admin_page.get_by_text(change["subject"]).first).to_be_visible()
    assert change["id"] in _attached_change_ids(admin_page, problem["id"])

    admin_page.goto(CHANGE_VIEW.format(change["id"]))
    problems_tab = admin_page.get_by_text("Associated Problems", exact=True)
    expect(problems_tab).to_be_visible()
    problems_tab.click()
    expect(admin_page.get_by_text(problem["identifier"]).first).to_be_visible()
    expect(admin_page.get_by_text(problem["subject"]).first).to_be_visible()


@pytest.mark.issue(16354)
def test_attach_via_ui_is_logged_on_problem_and_change(admin_page: Page, free_pair):
    """Automates: Attaching a Change from a Problem is recorded in the Change's Activity Log (UI path, both logs, actor)."""
    problem, change = free_pair
    entries_before = _change_log_entries(admin_page, change["id"])
    ids_before = {e["id"] for e in entries_before}

    _attach_existing_change_via_ui(admin_page, problem["id"], change)

    newest_problem_entry = _problem_log_text(admin_page, problem["id"], limit=1)
    assert "Attached change" in newest_problem_entry
    assert change["identifier"] in newest_problem_entry

    new_entries = [
        e for e in _change_log_entries(admin_page, change["id"]) if e["id"] not in ids_before
    ]
    matching = [e for e in new_entries if problem["identifier"] in json.dumps(e)]
    assert matching, f"No new activity on change {change['identifier']} mentions {problem['identifier']}"
    assert matching[0].get("creator"), "The change activity entry does not name who attached the problem"
    assert matching[0].get("created_at"), "The change activity entry has no time"


@pytest.mark.issue(16354)
def test_detach_via_ui_removes_link_and_logs_on_both(admin_page: Page, linked_pair):
    """Automates: Detaching a Change from a Problem removes it from both views and is logged on both."""
    problem, change, _ = linked_pair
    change_log_before = _change_log_text(admin_page, change["id"])

    _detach_change_via_ui(admin_page, problem["id"])

    assert change["id"] not in _attached_change_ids(admin_page, problem["id"])
    assert problem["id"] not in [p["id"] for p in _problems_linked_to_change(admin_page, change["id"])]

    newest_problem_entry = _problem_log_text(admin_page, problem["id"], limit=1).lower()
    assert "detached" in newest_problem_entry
    assert change["identifier"].lower() in newest_problem_entry

    change_log_after = _change_log_text(admin_page, change["id"])
    assert change_log_after.count(problem["identifier"]) > change_log_before.count(problem["identifier"]), (
        f"Detaching {problem['identifier']} left no activity entry on change {change['identifier']}"
    )

    admin_page.goto(CHANGE_VIEW.format(change["id"]))
    expect(admin_page.get_by_text("Activity Log", exact=True).first).to_be_visible()
    problems_tab = admin_page.get_by_text("Associated Problems", exact=True)
    if problems_tab.count() > 0:
        problems_tab.click()
        expect(admin_page.get_by_text(problem["subject"])).to_have_count(0)


@pytest.mark.issue(16354)
def test_agent_without_change_attach_permission_cannot_attach(agent_page: Page, admin_page: Page):
    """Automates: An agent without the change attach/detach permission cannot attach a Change to a Problem."""
    problem, change = _find_free_problem_and_change(admin_page)
    actions = _get_json(agent_page, f"/service-desk/api/change-action/{change['id']}")["data"]["actions"]
    if actions.get("change_attach_detach"):
        pytest.skip("The agent fixture has the change attach/detach permission")
    change_log_before = _change_log_text(admin_page, change["id"])

    agent_page.goto(PROBLEM_VIEW.format(problem["id"]))
    associate = agent_page.get_by_role("button", name="Associate", exact=True)
    if associate.count() > 0:
        associate.click()
    expect(agent_page.get_by_role("menuitem", name="Attach Existing Change")).to_have_count(0)
    expect(agent_page.get_by_role("menuitem", name="Attach New Change")).to_have_count(0)

    response = agent_page.request.post(
        f"/service-desk/api/problem-attach-change/{problem['id']}/{change['id']}",
        headers=_xsrf_headers(agent_page),
    )
    try:
        assert response.status == 403, f"attach by an agent without permission returned {response.status}"
        assert change["id"] not in _attached_change_ids(admin_page, problem["id"])
        assert _change_log_text(admin_page, change["id"]) == change_log_before
    finally:
        if change["id"] in _attached_change_ids(admin_page, problem["id"]):
            _api_detach(admin_page, problem["id"], change["id"])


@pytest.mark.issue(16354)
def test_attach_with_missing_problem_or_change_is_rejected_and_changes_nothing(admin_page: Page):
    """Automates: Attaching to a Problem or Change that does not exist is rejected (both directions, change unchanged)."""
    problem, change = _find_free_problem_and_change(admin_page)
    missing_id = 900000000 + (uuid.uuid4().int % 99999999)
    change_log_before = _change_log_text(admin_page, change["id"])

    missing_change = admin_page.request.post(
        f"/service-desk/api/problem-attach-change/{problem['id']}/{missing_id}",
        headers=_xsrf_headers(admin_page),
    )
    assert missing_change.status == 404
    assert _attached_change_ids(admin_page, problem["id"]) == []

    missing_problem = admin_page.request.post(
        f"/service-desk/api/problem-attach-change/{missing_id}/{change['id']}",
        headers=_xsrf_headers(admin_page),
    )
    assert missing_problem.status == 404
    assert _problems_linked_to_change(admin_page, change["id"]) == []
    assert _change_log_text(admin_page, change["id"]) == change_log_before


@pytest.mark.issue(16354)
def test_replacing_problem_change_updates_old_and_new_change(admin_page: Page):
    """Automates: Replacing a Problem's Change updates the old and the new Change."""
    problem = _free_problem(admin_page)
    changes = _free_changes(admin_page, 2)
    if problem is None or len(changes) < 2:
        pytest.skip("Needs a free problem and two changes linked to no problem")
    change_a, change_b = changes
    response = admin_page.request.post(
        f"/service-desk/api/problem-attach-change/{problem['id']}/{change_a['id']}",
        headers=_xsrf_headers(admin_page),
    )
    assert response.ok
    log_a_before = _change_log_text(admin_page, change_a["id"])
    log_b_before = _change_log_text(admin_page, change_b["id"])
    identifier = problem["identifier"]

    try:
        _detach_change_via_ui(admin_page, problem["id"])
        _attach_existing_change_via_ui(admin_page, problem["id"], change_b)

        assert _attached_change_ids(admin_page, problem["id"]) == [change_b["id"]]

        assert _change_log_text(admin_page, change_a["id"]).count(identifier) > log_a_before.count(identifier)
        admin_page.goto(CHANGE_VIEW.format(change_a["id"]))
        expect(admin_page.get_by_text("Activity Log", exact=True).first).to_be_visible()
        tab_a = admin_page.get_by_text("Associated Problems", exact=True)
        if tab_a.count() > 0:
            tab_a.click()
            expect(admin_page.get_by_text(problem["subject"])).to_have_count(0)

        assert _change_log_text(admin_page, change_b["id"]).count(identifier) > log_b_before.count(identifier)
        admin_page.goto(CHANGE_VIEW.format(change_b["id"]))
        tab_b = admin_page.get_by_text("Associated Problems", exact=True)
        expect(tab_b).to_be_visible()
        tab_b.click()
        expect(admin_page.get_by_text(identifier).first).to_be_visible()
    finally:
        for change in (change_a, change_b):
            if change["id"] in _attached_change_ids(admin_page, problem["id"]):
                _api_detach(admin_page, problem["id"], change["id"])


@pytest.mark.issue(16354)
def test_existing_problem_side_card_log_filter_and_cleanup(admin_page: Page, free_pair):
    """Automates: Existing links still work: the Problem view keeps showing the Change and logging the attach (full flow)."""
    problem, change = free_pair

    _attach_existing_change_via_ui(admin_page, problem["id"], change)

    changes_tab = admin_page.get_by_text("Associated Changes", exact=True)
    changes_tab.click()
    expect(admin_page.get_by_text(change["subject"]).first).to_be_visible()
    for label in ("Created Date", "Status", "Requester", "Change type"):
        expect(admin_page.get_by_text(label).first).to_be_visible()

    newest_entry = _problem_log_text(admin_page, problem["id"], limit=1)
    assert "Attached change" in newest_entry
    assert change["identifier"] in newest_entry

    filtered = _get_json(
        admin_page, f"/service-desk/api/change-list?limit=50&problem_ids[]={problem['id']}"
    )["data"].get("changes", [])
    assert change["id"] in [c["id"] for c in filtered]

    _detach_change_via_ui(admin_page, problem["id"])
    assert _attached_change_ids(admin_page, problem["id"]) == []
    admin_page.goto(PROBLEM_VIEW.format(problem["id"]))
    tab = admin_page.get_by_text("Associated Changes", exact=True)
    if tab.count() > 0:
        tab.click()
    expect(admin_page.get_by_text(change["subject"])).to_have_count(0)
