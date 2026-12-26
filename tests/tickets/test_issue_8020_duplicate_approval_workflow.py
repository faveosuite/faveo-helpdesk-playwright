import re
import uuid

import pytest
from playwright.sync_api import Page, expect


JSON_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
APPLY_SUCCESS = "Updated Successfully"
REMOVE_SUCCESS = "Workflow Removed Successfully"
NON_EXISTENT_WORKFLOW_ID = 999999999


def _headers(page: Page) -> dict:
    """Headers the agent panel's axios sends: XSRF token read from the session cookie."""
    headers = dict(JSON_HEADERS)
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            value = (
                cookie["value"].replace("%3D", "=").replace("%2B", "+").replace("%2F", "/")
            )
            headers["X-XSRF-TOKEN"] = value
    return headers


def _approval_entries(page: Page, ticket_id) -> list:
    resp = page.request.get(f"/api/ticket-approval-status/{ticket_id}", headers=JSON_HEADERS)
    if not resp.ok:
        return []
    body = resp.json()
    if not body.get("success"):
        return []
    return body.get("data") or []


def _ticket_status_id(page: Page, ticket_id):
    resp = page.request.get(f"/api/agent/ticket-details/{ticket_id}", headers=JSON_HEADERS)
    assert resp.ok, f"ticket details failed: {resp.status}"
    status = resp.json()["data"]["ticket"]["status"]
    return status["id"] if isinstance(status, dict) else status


def _own_user_id(page: Page):
    resp = page.request.get("/api/get-auth-info", headers=JSON_HEADERS)
    assert resp.ok, f"auth info failed: {resp.status}"
    return resp.json()["data"]["user_data"]["id"]


def _ticket_without_workflow(page: Page):
    resp = page.request.get("/api/agent/ticket-list", params={"limit": 25}, headers=JSON_HEADERS)
    assert resp.ok, f"ticket list failed: {resp.status}"
    tickets = (resp.json().get("data") or {}).get("tickets") or []
    for ticket in tickets:
        if not _approval_entries(page, ticket["id"]):
            return ticket["id"]
    pytest.skip("No visible ticket without an approval workflow is available")


def _visible_workflows(page: Page) -> list:
    resp = page.request.get("/api/dependency/approval-workflows", headers=JSON_HEADERS)
    assert resp.ok, f"approval workflow list failed: {resp.status}"
    data = resp.json().get("data")
    if isinstance(data, dict):
        data = data.get("approval_workflows") or []
    return data or []


def _first_workflow(page: Page) -> dict:
    workflows = _visible_workflows(page)
    if not workflows:
        pytest.skip("No visible approval workflow exists (Admin Panel > Manage > Approval Workflow)")
    return workflows[0]


def _open_apply_modal(page: Page):
    page.get_by_role("button", name="More Actions").first.click()
    page.get_by_role("menuitem", name="Apply Approval Workflow").click()
    expect(page.get_by_role("heading", name="Apply Approval Workflow")).to_be_visible()


def _apply_via_ui(page: Page, ticket_id, workflow_name: str, navigate: bool = True):
    """Ticket page > More Actions > Apply Approval Workflow > select > Update.

    With navigate=False the page that is already open (possibly stale) is used as it is.
    """
    if navigate:
        page.goto(f"/thread/{ticket_id}")
    _open_apply_modal(page)
    search = page.locator(".faveo-dynamic-select input").last
    search.click()
    search.fill(workflow_name)
    page.get_by_role("option", name=workflow_name).first.click()
    with page.expect_response(
        lambda r: "/api/apply-approval-workflow" in r.url and r.request.method == "POST"
    ) as info:
        page.get_by_role("button", name="Update", exact=True).last.click()
    return info.value


def _open_approval_tab(page: Page):
    page.get_by_role("button", name="Approval Workflow", exact=True).click()


def _workflow_headings(page: Page, workflow_name: str):
    return page.locator("#approval-progress h3").filter(
        has_text=re.compile(rf"^\s*{re.escape(workflow_name)}\s*$")
    )


def _remove_via_ui(page: Page, ticket_id):
    page.goto(f"/thread/{ticket_id}")
    _open_approval_tab(page)
    page.locator("#remove-button").click()
    with page.expect_response(lambda r: "/api/remove-approval-workflow/" in r.url) as info:
        page.locator("#approval-action-confirm").click()
    return info.value


def _cleanup(page: Page, ticket_id):
    """Remove every workflow on the ticket; each removal restores the previous status."""
    for _ in range(5):
        if not _approval_entries(page, ticket_id):
            return
        page.request.delete(f"/api/remove-approval-workflow/{ticket_id}", headers=_headers(page))


def _count_for_workflow(entries: list, workflow_id) -> int:
    return sum(1 for e in entries if str(e.get("approval_workflow_id")) == str(workflow_id))


@pytest.mark.issue(8020)
def test_same_workflow_applied_by_agent_then_admin_is_listed_once(agent_page: Page, admin_page: Page):
    """Automates: 'Same approval workflow applied by an agent and then by an admin is listed only once on the ticket'."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    try:
        # both sessions have the ticket open before anything is applied, as in the report
        admin_page.goto(f"/thread/{ticket_id}")
        first = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert first.ok, f"first application failed: {first.status}"

        _apply_via_ui(admin_page, ticket_id, workflow["name"])

        entries = _approval_entries(agent_page, ticket_id)
        assert _count_for_workflow(entries, workflow["id"]) == 1, (
            f"workflow {workflow['name']} is applied "
            f"{_count_for_workflow(entries, workflow['id'])} times on ticket {ticket_id}"
        )

        agent_page.goto(f"/thread/{ticket_id}")
        _open_approval_tab(agent_page)
        expect(_workflow_headings(agent_page, workflow["name"])).to_have_count(1)
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_agent_then_admin_from_stale_page_feedback_and_single_level_card(agent_page: Page, admin_page: Page):
    """Automates the rest of: 'Same approval workflow applied by an agent and then by an admin is listed only once on the ticket'
    (success message, modal closes, ticket unapproved, admin applies from the unrefreshed page, one level card)."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    original_status = _ticket_status_id(agent_page, ticket_id)
    try:
        agent_page.goto(f"/thread/{ticket_id}")
        admin_page.goto(f"/thread/{ticket_id}")

        first = _apply_via_ui(agent_page, ticket_id, workflow["name"], navigate=False)
        assert first.ok, f"first application failed: {first.status}"
        expect(agent_page.get_by_text(APPLY_SUCCESS).first).to_be_visible()
        expect(agent_page.get_by_role("heading", name="Apply Approval Workflow")).to_be_hidden()
        assert _ticket_status_id(agent_page, ticket_id) != original_status, "ticket did not become unapproved"

        # admin page was loaded before the agent applied and is not refreshed
        _apply_via_ui(admin_page, ticket_id, workflow["name"], navigate=False)

        entries = _approval_entries(agent_page, ticket_id)
        assert _count_for_workflow(entries, workflow["id"]) == 1
        level_name = entries[0]["approval_levels"][0]["name"]

        admin_page.reload()
        _open_approval_tab(admin_page)
        expect(_workflow_headings(admin_page, workflow["name"])).to_have_count(1)
        expect(admin_page.locator("#approval-progress").get_by_text(level_name, exact=True)).to_have_count(1)
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_same_user_applying_same_workflow_twice_creates_no_duplicate(agent_page: Page):
    """Automates: 'The same user applying the same approval workflow twice does not create a duplicate'."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    try:
        first = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert first.ok, f"first application failed: {first.status}"
        _apply_via_ui(agent_page, ticket_id, workflow["name"])

        entries = _approval_entries(agent_page, ticket_id)
        assert _count_for_workflow(entries, workflow["id"]) == 1
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_same_user_reapply_without_reload_shows_single_pending_workflow(agent_page: Page):
    """Automates the rest of: 'The same user applying the same approval workflow twice does not create a duplicate'
    (success message on the first apply, reapply without refreshing, tab lists it once, entry is PENDING)."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    try:
        first = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert first.ok, f"first application failed: {first.status}"
        expect(agent_page.get_by_text(APPLY_SUCCESS).first).to_be_visible()

        _apply_via_ui(agent_page, ticket_id, workflow["name"], navigate=False)

        agent_page.reload()
        _open_approval_tab(agent_page)
        expect(_workflow_headings(agent_page, workflow["name"])).to_have_count(1)

        entries = _approval_entries(agent_page, ticket_id)
        matching = [e for e in entries if str(e.get("approval_workflow_id")) == str(workflow["id"])]
        assert len(matching) == 1
        assert matching[0]["status"] == "PENDING"
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_approver_sees_single_pending_workflow_and_approving_clears_ticket(agent_page: Page, admin_page: Page):
    """Automates: 'Approver sees a single pending workflow and approving it clears the ticket'."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    try:
        admin_page.goto(f"/thread/{ticket_id}")
        first = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert first.ok, f"first application failed: {first.status}"
        unapproved_status = _ticket_status_id(agent_page, ticket_id)

        entries = _approval_entries(agent_page, ticket_id)
        levels = entries[0]["approval_levels"]
        if len(levels) != 1 or len(levels[0].get("approve_users") or []) != 1 or levels[0].get("approve_user_types"):
            pytest.skip("Needs a workflow with one level and exactly one approver user")
        approver_id = levels[0]["approve_users"][0]["id"]
        approver_page = None
        for candidate in (agent_page, admin_page):
            if str(_own_user_id(candidate)) == str(approver_id):
                approver_page = candidate
        if approver_page is None:
            pytest.skip("The workflow's approver is neither the agent nor the admin test account")

        _apply_via_ui(admin_page, ticket_id, workflow["name"], navigate=False)

        approver_page.goto(f"/thread/{ticket_id}")
        _open_approval_tab(approver_page)
        expect(approver_page.locator("[id^='approval-progress-element-']")).to_have_count(1)
        expect(approver_page.locator("#approve-button")).to_be_visible()
        expect(approver_page.locator("#deny-button")).to_be_visible()
        expect(approver_page.locator("#remove-button")).to_be_visible()

        approver_page.locator("#approve-button").click()
        approver_page.locator("textarea[name='comment']").fill(f"approved by test {uuid.uuid4().hex[:8]}")
        with approver_page.expect_response(
            lambda r: "/api/approval-action-without-hash/" in r.url
        ) as action:
            approver_page.locator("#approval-action-confirm").click()
        assert action.value.ok

        remaining = _approval_entries(approver_page, ticket_id)
        assert not [e for e in remaining if e.get("status") == "PENDING"], "a pending copy of the workflow is left"
        assert _ticket_status_id(approver_page, ticket_id) != unapproved_status, "ticket is still unapproved"
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_remove_after_duplicate_application_leaves_no_copy(agent_page: Page, admin_page: Page):
    """Automates: 'Remove after a duplicate application leaves no stale copy'."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    original_status = _ticket_status_id(agent_page, ticket_id)
    try:
        admin_page.goto(f"/thread/{ticket_id}")
        first = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert first.ok, f"first application failed: {first.status}"
        _apply_via_ui(admin_page, ticket_id, workflow["name"], navigate=False)

        removed = _remove_via_ui(agent_page, ticket_id)
        assert removed.ok
        expect(agent_page.get_by_text(REMOVE_SUCCESS).first).to_be_visible()

        agent_page.reload()
        _open_approval_tab(agent_page)
        expect(_workflow_headings(agent_page, workflow["name"])).to_have_count(0)
        assert _approval_entries(agent_page, ticket_id) == [], "a copy of the workflow is still on the ticket"
        assert _ticket_status_id(agent_page, ticket_id) == original_status
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_apply_without_workflow_id_is_rejected(agent_page: Page):
    """Automates: 'Applying with missing or unknown workflow is rejected' (missing workflow_id step)."""
    ticket_id = _ticket_without_workflow(agent_page)
    try:
        resp = agent_page.request.post(
            "/api/apply-approval-workflow",
            data={"ticket_id": ticket_id},
            headers=_headers(agent_page),
        )
        assert resp.status == 422, f"expected validation error, got {resp.status}"
        assert "workflow_id" in resp.text()
        assert _approval_entries(agent_page, ticket_id) == []
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_update_button_disabled_without_workflow(agent_page: Page):
    """Automates: 'Applying with missing or unknown workflow is rejected' (empty 'Approval Workflow' step)."""
    ticket_id = _ticket_without_workflow(agent_page)
    try:
        agent_page.goto(f"/thread/{ticket_id}")
        _open_apply_modal(agent_page)
        expect(agent_page.get_by_role("button", name="Update", exact=True).last).to_be_disabled()
        assert _approval_entries(agent_page, ticket_id) == []
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_unknown_workflow_id_is_rejected_without_server_error(agent_page: Page):
    """Automates: 'Applying with missing or unknown workflow is rejected' (non-existent workflow_id step)."""
    ticket_id = _ticket_without_workflow(agent_page)
    try:
        resp = agent_page.request.post(
            "/api/apply-approval-workflow",
            data={"ticket_id": ticket_id, "workflow_id": NON_EXISTENT_WORKFLOW_ID},
            headers=_headers(agent_page),
        )
        assert resp.status < 500, f"server error for an unknown workflow: {resp.status}"
        assert not resp.ok, f"unknown workflow was accepted: {resp.status}"
        assert _approval_entries(agent_page, ticket_id) == []
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_apply_and_remove_single_workflow_still_works(agent_page: Page):
    """Automates: 'Regression: applying and removing one approval workflow still works'."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    try:
        resp = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert resp.ok, f"application failed: {resp.status}"

        entries = _approval_entries(agent_page, ticket_id)
        assert _count_for_workflow(entries, workflow["id"]) == 1
        assert entries[0]["status"] == "PENDING"

        agent_page.goto(f"/thread/{ticket_id}")
        _open_approval_tab(agent_page)
        agent_page.locator("#remove-button").click()
        with agent_page.expect_response(
            lambda r: "/api/remove-approval-workflow/" in r.url
        ) as removed:
            agent_page.locator("#approval-action-confirm").click()
        assert removed.value.ok
        assert _approval_entries(agent_page, ticket_id) == []
    finally:
        _cleanup(agent_page, ticket_id)


@pytest.mark.issue(8020)
def test_regression_apply_remove_messages_status_and_level_display(agent_page: Page):
    """Automates the rest of: 'Regression: applying and removing one approval workflow still works'
    (success messages, unapproved then restored status, tab shows the workflow once with its level and approver)."""
    ticket_id = _ticket_without_workflow(agent_page)
    workflow = _first_workflow(agent_page)
    original_status = _ticket_status_id(agent_page, ticket_id)
    try:
        resp = _apply_via_ui(agent_page, ticket_id, workflow["name"])
        assert resp.ok, f"application failed: {resp.status}"
        expect(agent_page.get_by_text(APPLY_SUCCESS).first).to_be_visible()
        assert _ticket_status_id(agent_page, ticket_id) != original_status, "ticket did not become unapproved"

        entries = _approval_entries(agent_page, ticket_id)
        level = entries[0]["approval_levels"][0]

        agent_page.goto(f"/thread/{ticket_id}")
        _open_approval_tab(agent_page)
        expect(_workflow_headings(agent_page, workflow["name"])).to_have_count(1)
        panel = agent_page.locator("#approval-progress-element-0")
        expect(panel.get_by_text("PENDING").first).to_be_visible()
        expect(panel.get_by_text(level["name"], exact=True).first).to_be_visible()
        approvers = level.get("approve_users") or []
        if approvers:
            expect(panel.get_by_text(approvers[0]["name"]).first).to_be_visible()

        removed = _remove_via_ui(agent_page, ticket_id)
        assert removed.ok
        expect(agent_page.get_by_text(REMOVE_SUCCESS).first).to_be_visible()
        assert _ticket_status_id(agent_page, ticket_id) == original_status
        assert _approval_entries(agent_page, ticket_id) == []
    finally:
        _cleanup(agent_page, ticket_id)
