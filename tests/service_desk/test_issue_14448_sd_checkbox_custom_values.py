import json
import uuid

import pytest
from playwright.sync_api import Page, expect

# Agent-panel page that renders the SPA layout (panel-spa.blade.php carries the csrf-token meta tag).
CREATE_PAGE = "/panel/service-desk/problem/create"
PROBLEM_API = "/service-desk/api/problem"
TEXT_TYPES = ("text", "textarea")


def _csrf(page: Page) -> str:
    page.goto(CREATE_PAGE)
    token = page.locator('meta[name="csrf-token"]').get_attribute("content")
    assert token, "csrf-token meta tag not found on the agent panel page"
    return token


def _headers(token: str) -> dict:
    return {
        "X-CSRF-TOKEN": token,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


def _first_id(node):
    if isinstance(node, dict):
        if isinstance(node.get("id"), int):
            return node["id"]
        for value in node.values():
            found = _first_id(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _first_id(value)
            if found is not None:
                return found
    return None


def _dependency_id(page: Page, path: str) -> int:
    resp = page.request.get(path)
    assert resp.ok, f"{path} answered {resp.status}"
    found = _first_id(resp.json().get("data"))
    if found is None:
        pytest.skip(f"no record available from {path}")
    return found


def _iter_fields(node):
    if isinstance(node, dict):
        if "data_type" in node and isinstance(node.get("id"), int) and "options" in node:
            yield node
        for value in node.values():
            yield from _iter_fields(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_fields(value)


def _top_level_fields(form_data: dict):
    for section in form_data.get("form_sections", []):
        columns = section.get("form_fields") or {}
        columns = columns.values() if isinstance(columns, dict) else [columns]
        for column in columns:
            for field in column if isinstance(column, list) else []:
                if isinstance(field, dict):
                    yield field


def _problem_form(page: Page) -> dict:
    resp = page.request.get("/render/form?category=problem&mode=render")
    assert resp.ok, f"render/form answered {resp.status}"
    return resp.json()["data"]


def _checkbox(page: Page) -> dict:
    for field in _top_level_fields(_problem_form(page)):
        if field.get("data_type") == "checkbox" and field.get("default") != 1 and len(field.get("options") or []) >= 1:
            return field
    pytest.skip("Problem form has no custom checkbox field (see test case precondition)")


def _checkbox_with_child(page: Page):
    """A checkbox with option A and another option B that carries a text child field."""
    for field in _top_level_fields(_problem_form(page)):
        if field.get("data_type") != "checkbox" or len(field.get("options") or []) < 2:
            continue
        options = field["options"]
        for b in options:
            children = [c for c in _iter_fields(b.get("nodes") or []) if c.get("data_type") in TEXT_TYPES]
            if not children:
                continue
            a = next(o for o in options if o is not b)
            return field, a, b, children[0]
    pytest.skip("Problem form has no checkbox whose option has a Single/Multi Line child (see precondition)")


def _base_payload(page: Page) -> dict:
    return {
        "subject": f"QA 14448 {uuid.uuid4().hex[:10]}",
        "description": "<p>Issue 14448 automated check</p>",
        "requester_id": _dependency_id(page, "/api/dependency/users?limit=1"),
        "department_id": _dependency_id(page, "/api/dependency/departments?limit=1"),
        "priority_id": _dependency_id(page, "/api/dependency/priorities?limit=1"),
        "impact_id": _dependency_id(page, "/service-desk/api/dependency/impacts?limit=1"),
        "status_type_id": _dependency_id(page, "/service-desk/api/dependency/problem_statuses?limit=1"),
    }


def _create(page: Page, token: str, payload: dict):
    return page.request.post(PROBLEM_API, data=json.dumps(payload), headers=_headers(token))


def _delete(page: Page, token: str, problem_id):
    if problem_id:
        page.request.delete(f"/service-desk/api/problem-delete/{problem_id}", headers=_headers(token))


@pytest.mark.issue(14448)
def test_invalid_checkbox_value_is_not_a_server_error(admin_page: Page):
    """Automates: A checkbox value that is not one of the field's options is rejected cleanly, not with a server error."""
    token = _csrf(admin_page)
    field = _checkbox(admin_page)
    payload = _base_payload(admin_page)
    payload[f"custom_{field['id']}"] = [f"NotAnOption-{uuid.uuid4().hex[:6]}"]

    resp = _create(admin_page, token, payload)
    problem_id = None
    if resp.ok:
        problem_id = (resp.json().get("data") or {}).get("id")
    try:
        assert resp.status < 500, f"invalid checkbox value caused HTTP {resp.status}"
    finally:
        _delete(admin_page, token, problem_id)


@pytest.mark.issue(14448)
def test_valid_checkbox_value_is_saved_and_logged(admin_page: Page):
    """Automates: Regression - a checkbox with a single language still saves and logs normally."""
    token = _csrf(admin_page)
    field = _checkbox(admin_page)
    label = field["options"][0]["label"]
    payload = _base_payload(admin_page)
    payload[f"custom_{field['id']}"] = [label]

    resp = _create(admin_page, token, payload)
    assert resp.ok, f"problem create answered {resp.status}: {resp.text()[:300]}"
    problem_id = resp.json()["data"]["id"]
    try:
        log = admin_page.request.get(f"/service-desk/api/problem-log/{problem_id}")
        assert log.ok
        assert label in log.text()

        admin_page.goto(f"/panel/service-desk/problem/{problem_id}/show")
        expect(admin_page.get_by_text(payload["subject"]).first).to_be_visible()
        expect(admin_page.get_by_text("Activity Log").first).to_be_visible()
    finally:
        _delete(admin_page, token, problem_id)


@pytest.mark.issue(14448)
def test_child_value_of_unticked_option_not_saved_on_create(admin_page: Page):
    """Automates: Child field values under an unticked checkbox option are not saved or shown when creating a problem."""
    token = _csrf(admin_page)
    field, option_a, _option_b, child = _checkbox_with_child(admin_page)
    marker = f"child-of-unticked-{uuid.uuid4().hex[:8]}"
    payload = _base_payload(admin_page)
    payload[f"custom_{field['id']}"] = [option_a["label"]]
    # the form still carries the hidden child's value after its option was unticked
    payload[f"custom_{child['id']}"] = marker

    resp = _create(admin_page, token, payload)
    assert resp.ok, f"problem create answered {resp.status}: {resp.text()[:300]}"
    problem_id = resp.json()["data"]["id"]
    try:
        detail = admin_page.request.get(f"{PROBLEM_API}/{problem_id}")
        assert detail.ok
        assert marker not in detail.text(), "value of a child under an unticked option was stored"

        log = admin_page.request.get(f"/service-desk/api/problem-log/{problem_id}")
        assert log.ok
        assert marker not in log.text(), "activity log shows a child value of an unticked option"

        admin_page.goto(f"/panel/service-desk/problem/{problem_id}/show")
        expect(admin_page.get_by_text(payload["subject"]).first).to_be_visible()
        expect(admin_page.get_by_text(marker)).to_have_count(0)
    finally:
        _delete(admin_page, token, problem_id)


@pytest.mark.issue(14448)
def test_child_value_removed_when_option_unticked_on_edit(admin_page: Page):
    """Automates: Unticking an option on the edit form removes its child field values."""
    token = _csrf(admin_page)
    field, option_a, option_b, child = _checkbox_with_child(admin_page)
    marker = f"child-edit-{uuid.uuid4().hex[:8]}"
    payload = _base_payload(admin_page)
    payload[f"custom_{field['id']}"] = [option_a["label"], option_b["label"]]
    payload[f"custom_{child['id']}"] = marker

    resp = _create(admin_page, token, payload)
    assert resp.ok, f"problem create answered {resp.status}: {resp.text()[:300]}"
    problem_id = resp.json()["data"]["id"]
    try:
        before = admin_page.request.get(f"{PROBLEM_API}/{problem_id}")
        assert before.ok and marker in before.text(), "precondition: child value saved while its option is ticked"

        edit = dict(payload)
        edit["id"] = problem_id
        edit[f"custom_{field['id']}"] = [option_a["label"]]
        upd = admin_page.request.post(f"{PROBLEM_API}/{problem_id}", data=json.dumps(edit), headers=_headers(token))
        assert upd.ok, f"problem update answered {upd.status}: {upd.text()[:300]}"

        after = admin_page.request.get(f"{PROBLEM_API}/{problem_id}")
        assert after.ok
        assert marker not in after.text(), "child value kept after its option was unticked"

        admin_page.goto(f"/panel/service-desk/problem/{problem_id}/show")
        expect(admin_page.get_by_text(payload["subject"]).first).to_be_visible()
        expect(admin_page.get_by_text(marker)).to_have_count(0)
    finally:
        _delete(admin_page, token, problem_id)
