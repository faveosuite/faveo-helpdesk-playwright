import pytest
from playwright.sync_api import Page, expect


# ---------------------------------------------------------------- helpers

def _keys(node, found=None):
    """Collect every 'key' value anywhere in a nested form JSON."""
    if found is None:
        found = set()
    if isinstance(node, dict):
        if isinstance(node.get("key"), str):
            found.add(node["key"])
        for value in node.values():
            _keys(value, found)
    elif isinstance(node, list):
        for value in node:
            _keys(value, found)
    return found


def _render_form(page: Page, scenario: str, form_id=None):
    params = {"category": "ticket", "mode": "render", "panel": "agent", "scenario": scenario}
    if form_id is not None:
        params["id"] = form_id
    resp = page.request.get("/render/form", params=params)
    assert resp.ok, f"render/form failed: {resp.status}"
    return resp.json()["data"]


def _default_form(page: Page, scenario: str):
    return _render_form(page, scenario)


def _require_adhoc_plugin(page: Page):
    create_form = _default_form(page, "create")
    if "adhoc_approvers" not in _keys(create_form):
        pytest.skip("Adhoc Approval plugin is not active on this instance")
    return create_form


def _approval_status(page: Page, ticket_id):
    """Returns the list of approval workflows on the ticket ([] when none is applied)."""
    resp = page.request.get(f"/api/ticket-approval-status/{ticket_id}")
    if not resp.ok:
        return []
    data = resp.json().get("data")
    return data if isinstance(data, list) else []


def _pending(workflows):
    return [w for w in workflows if str(w.get("status", "")).upper() == "PENDING"]


def _approver_names(workflow):
    names = []
    for level in workflow.get("approval_levels", []):
        for user in level.get("approve_users", []):
            names.append(str(user.get("name", "")))
    return names


def _approver_ids(workflow):
    ids = []
    for level in workflow.get("approval_levels", []):
        for user in level.get("approve_users", []):
            ids.append(user.get("id"))
    return ids


def _default_form_ticket_id(page: Page, default_form_id, without_approval=False):
    resp = page.request.get("/api/agent/ticket-list", params={"category": "inbox", "limit": 25})
    assert resp.ok
    for ticket in resp.json()["data"]["tickets"]:
        detail = page.request.get(f"/api/agent/edit-mode-ticket-details/{ticket['id']}")
        if not (detail.ok and detail.json().get("data", {}).get("form_category_id") == default_form_id):
            continue
        if without_approval and _approval_status(page, ticket["id"]):
            continue
        return ticket["id"], detail.json()["data"]
    pytest.skip("No editable inbox ticket created from the default ticket form")


def _csrf(page: Page):
    # panel-spa.blade.php renders <meta name="csrf-token">
    return page.locator('meta[name="csrf-token"]').get_attribute("content")


def _remove_all_approvals(page: Page, ticket_id):
    """Cleanup: DELETE api/remove-approval-workflow/{ticketId} removes the latest workflow and restores the previous status."""
    token = _csrf(page)
    for _ in range(5):
        if not _approval_status(page, ticket_id):
            break
        page.request.delete(
            f"/api/remove-approval-workflow/{ticket_id}", headers={"X-CSRF-TOKEN": token}
        )


def _open_ticket(page: Page, ticket_id):
    page.goto(f"/thread/{ticket_id}")
    expect(page.get_by_role("button", name="Update").first).to_be_visible()


def _adhoc_input(page: Page):
    field = (
        page.locator("div")
        .filter(has=page.get_by_text("Adhoc Approvers", exact=True))
        .filter(has=page.locator(".faveo-dynamic-select"))
        .last
    )
    expect(field).to_be_visible()
    return field.locator(".faveo-dynamic-select input").first


def _pick_approver(page: Page, exclude_name=None):
    """Types into Adhoc Approvers and picks the first user option not equal to exclude_name. Returns its text."""
    box = _adhoc_input(page)
    box.click()
    box.fill("a")
    options = page.get_by_role("option")
    expect(options.first).to_be_visible()
    for i in range(options.count()):
        text = options.nth(i).inner_text().strip()
        if text and (exclude_name is None or exclude_name not in text):
            options.nth(i).click()
            return text
    pytest.skip("Not enough users to choose a second approver")


def _click_update_and_wait(page: Page, ticket_id):
    with page.expect_response(
        lambda r: r.request.method == "POST" and f"/{ticket_id}" in r.url
    ) as info:
        page.get_by_role("button", name="Update").first.click()
    assert info.value.ok, f"ticket update failed: {info.value.status}"


# ---------------------------------------------------------------- existing tests

@pytest.mark.issue(16584)
def test_default_ticket_form_edit_scenario_includes_adhoc_approvers(agent_page: Page):
    """Automates: Adhoc Approvers field shows on the edit form of a ticket created from the default ticket form (API part)."""
    _require_adhoc_plugin(agent_page)
    edit_form = _default_form(agent_page, "edit")
    assert "adhoc_approvers" in _keys(edit_form), "Adhoc Approvers missing from default ticket form in edit scenario"


@pytest.mark.issue(16584)
def test_edit_mode_details_of_default_form_ticket_include_adhoc_approvers(agent_page: Page):
    """Automates: Adhoc Approvers field shows on the edit form of a ticket created from the default ticket form (edit-mode-ticket-details)."""
    create_form = _require_adhoc_plugin(agent_page)
    _, edit_data = _default_form_ticket_id(agent_page, create_form["id"])
    assert "adhoc_approvers" in _keys(edit_data.get("form_sections", []))


@pytest.mark.issue(16584)
def test_ticket_page_properties_panel_shows_adhoc_approvers(agent_page: Page):
    """Automates: Adhoc Approvers field shows on the edit form of a ticket created from the default ticket form (UI part)."""
    create_form = _require_adhoc_plugin(agent_page)
    ticket_id, _ = _default_form_ticket_id(agent_page, create_form["id"])
    agent_page.goto(f"/thread/{ticket_id}")
    expect(agent_page.get_by_role("button", name="Update").first).to_be_visible()
    expect(agent_page.get_by_text("Adhoc Approvers", exact=True).first).to_be_visible()


@pytest.mark.issue(16584)
def test_default_ticket_form_create_scenario_still_has_adhoc_approvers(agent_page: Page):
    """Automates: Regression - create flow keeps the Adhoc Approvers field on the default ticket form."""
    create_form = _require_adhoc_plugin(agent_page)
    assert "adhoc_approvers" in _keys(create_form)


# ---------------------------------------------------------------- added tests

@pytest.mark.issue(16584)
def test_create_ticket_page_shows_adhoc_approvers(agent_page: Page):
    """Automates: Adhoc Approvers field shows on the edit form of a ticket created from the default ticket form (step 1, Create Ticket page)."""
    _require_adhoc_plugin(agent_page)
    agent_page.goto("/newticket")
    expect(agent_page.get_by_text("Adhoc Approvers", exact=True).first).to_be_visible()


@pytest.mark.issue(16584)
def test_adhoc_approvers_field_is_editable_on_default_form_ticket(agent_page: Page):
    """Automates: Adhoc Approvers field shows on the edit form of a ticket created from the default ticket form (step 3, field is editable)."""
    create_form = _require_adhoc_plugin(agent_page)
    ticket_id, _ = _default_form_ticket_id(agent_page, create_form["id"])
    _open_ticket(agent_page, ticket_id)
    box = _adhoc_input(agent_page)
    expect(box).to_be_enabled()
    box.click()
    box.fill("a")
    expect(agent_page.get_by_role("option").first).to_be_visible()
    # leave without saving: reload discards the unsaved selection
    agent_page.reload()


@pytest.mark.issue(16584)
def test_default_and_custom_forms_behave_the_same_in_edit(agent_page: Page):
    """Automates: Adhoc Approvers field shows on the edit form of a ticket created from the default ticket form (step 5, comparison with a custom form)."""
    create_form = _require_adhoc_plugin(agent_page)
    resp = agent_page.request.get("/api/ticket/forms")
    assert resp.ok
    forms = resp.json()["data"]["data"]
    custom_with_field = [
        f["id"] for f in forms
        if f["id"] != create_form["id"] and "adhoc_approvers" in _keys(_render_form(agent_page, "create", f["id"]))
    ]
    if not custom_with_field:
        pytest.skip("No custom ticket form containing the Adhoc Approvers field")
    custom_edit = _render_form(agent_page, "edit", custom_with_field[0])
    default_edit = _default_form(agent_page, "edit")
    assert "adhoc_approvers" in _keys(custom_edit)
    assert ("adhoc_approvers" in _keys(default_edit)) == ("adhoc_approvers" in _keys(custom_edit)), \
        "Default form and custom form differ: Adhoc Approvers editable only on the custom form"


@pytest.mark.issue(16584)
def test_adding_adhoc_approver_on_edit_starts_approval(admin_page: Page):
    """Automates: Adding an adhoc approver while editing a default-form ticket starts the approval."""
    create_form = _require_adhoc_plugin(admin_page)
    ticket_id, _ = _default_form_ticket_id(admin_page, create_form["id"], without_approval=True)
    _open_ticket(admin_page, ticket_id)
    try:
        chosen = _pick_approver(admin_page)
        _click_update_and_wait(admin_page, ticket_id)

        pending = _pending(_approval_status(admin_page, ticket_id))
        assert pending, "No pending approval after adding an adhoc approver on edit"
        assert any(n and n in chosen for n in _approver_names(pending[-1])), \
            f"Chosen approver {chosen!r} not among pending approvers"

        admin_page.reload()
        expect(admin_page.get_by_text("Unapproved").first).to_be_visible()
    finally:
        _remove_all_approvals(admin_page, ticket_id)


@pytest.mark.issue(16584)
def test_chained_adhoc_approvers_after_approval(admin_page: Page):
    """Automates: Chained adhoc approvers: A approves, then B is added while editing."""
    create_form = _require_adhoc_plugin(admin_page)
    ticket_id, _ = _default_form_ticket_id(admin_page, create_form["id"], without_approval=True)
    _open_ticket(admin_page, ticket_id)
    try:
        approver_a = _pick_approver(admin_page)
        _click_update_and_wait(admin_page, ticket_id)
        pending = _pending(_approval_status(admin_page, ticket_id))
        assert pending, "Approver A was not applied on edit"
        a_id = _approver_ids(pending[-1])[0]

        # A approves (approval-action-without-hash acts for user_id)
        resp = admin_page.request.post(
            f"/api/approval-action-without-hash/{ticket_id}",
            data={"action_type": "approve", "user_id": a_id},
            headers={"X-CSRF-TOKEN": _csrf(admin_page)},
        )
        assert resp.ok, f"approval action failed: {resp.status}"
        assert not _pending(_approval_status(admin_page, ticket_id)), "Approval still pending after A approved"

        _open_ticket(admin_page, ticket_id)
        approver_b = _pick_approver(admin_page, exclude_name=approver_a)
        _click_update_and_wait(admin_page, ticket_id)

        pending = _pending(_approval_status(admin_page, ticket_id))
        assert pending, "No new pending approval after adding B"
        assert any(n and n in approver_b for n in _approver_names(pending[-1]))
        admin_page.reload()
        expect(admin_page.get_by_text("Unapproved").first).to_be_visible()
    finally:
        _remove_all_approvals(admin_page, ticket_id)


@pytest.mark.issue(16584)
def test_empty_adhoc_approvers_on_edit_adds_no_approval(admin_page: Page):
    """Automates: Invalid, unregistered and empty approver values on edit (step 3, empty value only)."""
    create_form = _require_adhoc_plugin(admin_page)
    ticket_id, _ = _default_form_ticket_id(admin_page, create_form["id"], without_approval=True)
    _open_ticket(admin_page, ticket_id)
    # the field must be on the form (and left empty) for this case to mean anything
    expect(_adhoc_input(admin_page)).to_be_visible()
    try:
        _click_update_and_wait(admin_page, ticket_id)
        assert _approval_status(admin_page, ticket_id) == [], "An approval was added with an empty Adhoc Approvers field"
    finally:
        _remove_all_approvals(admin_page, ticket_id)


@pytest.mark.issue(16584)
def test_plugin_off_removes_adhoc_approvers_from_create_and_edit(admin_page: Page):
    """Automates: Regression: create flow and the plugin switched off (steps 2-3)."""
    _require_adhoc_plugin(admin_page)
    admin_page.goto("/newticket")
    token = _csrf(admin_page)
    off = admin_page.request.post("/plugin/status/AdHocApproval", headers={"X-CSRF-TOKEN": token})
    assert off.ok, f"could not switch the plugin off: {off.status}"
    try:
        assert "adhoc_approvers" not in _keys(_default_form(admin_page, "create"))
        assert "adhoc_approvers" not in _keys(_default_form(admin_page, "edit"))
        admin_page.goto("/newticket")
        expect(admin_page.get_by_text("Adhoc Approvers", exact=True)).to_have_count(0)
    finally:
        admin_page.request.post("/plugin/status/AdHocApproval", headers={"X-CSRF-TOKEN": token})
    assert "adhoc_approvers" in _keys(_default_form(admin_page, "create")), "Plugin was not restored"
