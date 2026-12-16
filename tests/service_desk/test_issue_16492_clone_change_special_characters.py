import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

CHANGES_LIST = "/service-desk/changes/list"
TITLE_FORMAT_ERROR = "The title format is invalid."
TITLE_TAKEN = "The title has already been taken."
CHANGE_SUBJECT_MAX = 50  # 'subject' => 'required|max:50' in CreateUpdateChangeRequest


def _xsrf_token(page: Page) -> str:
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return ""


def _headers(page: Page) -> dict:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "X-XSRF-TOKEN": _xsrf_token(page),
    }


def _post(page: Page, path: str, payload: dict):
    return page.request.post(path, data=json.dumps(payload), headers=_headers(page))


def _get(page: Page, path: str, params=None):
    return page.request.get(path, params=params or {}, headers=_headers(page))


def _delete(page: Page, path: str):
    return page.request.delete(path, headers=_headers(page))


def _id_of(value):
    if isinstance(value, dict):
        return value.get("id")
    return value


def _changes(page: Page, search: str = "", limit: int = 10) -> list:
    params = {"limit": limit}
    if search:
        params["search-query"] = search
    resp = _get(page, "/service-desk/api/change-list", params)
    assert resp.ok, f"change list failed: {resp.status} {resp.text()}"
    return (resp.json().get("data") or {}).get("changes", [])


def _core_fields(change: dict) -> dict:
    return {
        "requester_id": _id_of(change.get("requester_id") or change.get("requester")),
        "status_id": _id_of(change.get("status_id") or change.get("status")),
        "change_type_id": _id_of(change.get("change_type_id") or change.get("change_type")),
    }


def _template_fields(page: Page) -> dict:
    """Requester, status and change type copied from an existing Change, so the test creates a valid one."""
    changes = _changes(page, limit=1)
    if not changes:
        pytest.skip("No existing Change to take requester, status and change type from")
    fields = _core_fields(changes[0])
    if not all(fields.values()):
        pytest.skip("Could not read requester, status and change type of an existing Change")
    return fields


def _find_changes(page: Page, token: str, subject: str = None) -> list:
    found = _changes(page, search=token, limit=50)
    return [c for c in found if subject is None or c.get("subject") == subject]


def _find_change_ids(page: Page, token: str, subject: str = None) -> list:
    return [c["id"] for c in _find_changes(page, token, subject)]


def _create_change(page: Page, subject: str, token: str) -> int:
    payload = dict(_template_fields(page), subject=subject, description="Created by test for issue 16492")
    resp = _post(page, "/service-desk/api/change", payload)
    assert resp.ok, f"creating the Change '{subject}' failed: {resp.status} {resp.text()}"
    ids = _find_change_ids(page, token, subject)
    assert ids, f"created Change '{subject}' not found in the list"
    return ids[0]


def _clone(page: Page, change_id: int, title: str):
    return _post(page, "/cloner/clone", {
        "id": change_id,
        "title": title,
        "module": "change",
        "title_column": "subject",
        "is_serviceDesk": 1,
        "relationships": [],
        "syncable_relations": {"attachAssets": {"type": "sd_changes"}},
    })


def _cleanup(page: Page, token: str):
    for change_id in _find_change_ids(page, token):
        _delete(page, f"/service-desk/api/change/{change_id}")


def _open_clone_dialog(page: Page, subject: str):
    page.goto(CHANGES_LIST)
    row = page.get_by_role("row").filter(has_text=subject)
    expect(row).to_be_visible()
    row.get_by_label("Clone").click()
    title = page.get_by_role("textbox", name="Title")
    expect(title).to_be_visible()
    return title


def _first_record_id(body: dict):
    data = body.get("data")
    records = []
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        for key in ("data", "teams", "departments"):
            if isinstance(data.get(key), list):
                records = data[key]
                break
    for item in records:
        if isinstance(item, dict) and item.get("id"):
            return item["id"]
    return None


@pytest.mark.issue(16492)
@pytest.mark.parametrize("prefix", [
    "DB upgrade (phase #2) & rollback",
    "Mise à jour @ prod_db, v2",
    "数据库升级计划",
])
def test_clone_change_with_special_characters_succeeds(admin_page: Page, prefix):
    """Automates: Clone a Change whose subject contains special characters / Clone a Change using @ _ , and accented or non-Latin characters in the title."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"{prefix} {token}"
    try:
        source_id = _create_change(admin_page, subject, token)
        clone_title = f"Copy of {subject}"
        assert len(clone_title) <= CHANGE_SUBJECT_MAX

        resp = _clone(admin_page, source_id, clone_title)
        assert TITLE_FORMAT_ERROR not in resp.text(), resp.text()
        assert resp.status == 200, f"clone refused: {resp.status} {resp.text()}"

        clone_ids = _find_change_ids(admin_page, token, clone_title)
        assert clone_ids, "cloned Change not found with the exact title"

        log = _get(admin_page, f"/service-desk/api/change-log/{clone_ids[0]}")
        assert log.status == 200, f"activity log of clone failed: {log.status}"
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_change_with_special_characters_through_dialog(admin_page: Page):
    """Automates: Clone a Change whose subject contains special characters (through the Clone dialog on the Changes list)."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"DB upgrade (phase #2) & rollback {token}"
    try:
        _create_change(admin_page, subject, token)
        title = _open_clone_dialog(admin_page, subject)
        title.fill(f"Copy of {subject}")
        admin_page.get_by_role("button", name="Clone").click()

        expect(admin_page.get_by_text("Successfully cloned")).to_be_visible()
        expect(admin_page.get_by_text(TITLE_FORMAT_ERROR)).to_have_count(0)
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_dialog_prefills_copy_of_subject_and_clones_it(admin_page: Page):
    """Automates: Clone a Change whose subject contains special characters - the Title is prefilled with "Copy of <subject>" and cloning it as-is works."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"DB upgrade (phase #2) & rollback {token}"
    try:
        _create_change(admin_page, subject, token)
        title = _open_clone_dialog(admin_page, subject)
        expect(title).to_have_value(f"Copy of {subject}")

        admin_page.get_by_role("button", name="Clone").click()
        expect(admin_page.get_by_text("Successfully cloned")).to_be_visible()
        expect(admin_page.get_by_text(TITLE_FORMAT_ERROR)).to_have_count(0)
        assert _find_change_ids(admin_page, token, f"Copy of {subject}"), "clone with the prefilled title not stored"
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
@pytest.mark.parametrize("prefix", ["Mise à jour @ prod_db, v2", "数据库升级计划"])
def test_clone_dialog_accepts_accented_and_non_latin_titles(admin_page: Page, prefix):
    """Automates: Clone a Change using @ _ , and accented or non-Latin characters in the title (through the Clone dialog)."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"Dialog source {token}"
    clone_title = f"{prefix} {token}"
    try:
        _create_change(admin_page, subject, token)
        title = _open_clone_dialog(admin_page, subject)
        title.fill(clone_title)
        admin_page.get_by_role("button", name="Clone").click()

        expect(admin_page.get_by_text("Successfully cloned")).to_be_visible()
        expect(admin_page.get_by_text(TITLE_FORMAT_ERROR)).to_have_count(0)
        assert _find_change_ids(admin_page, token, clone_title), "clone not stored with the exact title"
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_change_title_longer_than_change_form_limit_is_rejected(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters) - 51 characters is refused."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    try:
        source_id = _create_change(admin_page, f"Length source {token}", token)
        too_long = f"Clone {token} ".ljust(CHANGE_SUBJECT_MAX + 1, "x")
        assert len(too_long) == CHANGE_SUBJECT_MAX + 1

        resp = _clone(admin_page, source_id, too_long)
        assert resp.status != 200, "a 51-character title was accepted although a Change subject allows 50"
        assert not _find_change_ids(admin_page, token, too_long)
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_change_title_at_change_form_limit_is_accepted(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters) - 50 characters is accepted."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    try:
        source_id = _create_change(admin_page, f"Length source {token}", token)
        at_limit = f"Clone {token} ".ljust(CHANGE_SUBJECT_MAX, "x")

        resp = _clone(admin_page, source_id, at_limit)
        assert resp.status == 200, f"50-character title refused: {resp.status} {resp.text()}"
        assert _find_change_ids(admin_page, token, at_limit)
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_change_length_message_multibyte_title_and_edit_of_clone(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters) - the 51-character message, a 50-character mostly multibyte title, and saving the clone unchanged."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    try:
        source_id = _create_change(admin_page, f"Length source {token}", token)

        too_long = f"Clone {token} ".ljust(CHANGE_SUBJECT_MAX + 1, "x")
        refused = _clone(admin_page, source_id, too_long)
        assert refused.status != 200
        assert "The title should be less than 50 characters" in refused.text(), refused.text()

        multibyte = "é" * (CHANGE_SUBJECT_MAX - len(token) - 1) + " " + token
        assert len(multibyte) == CHANGE_SUBJECT_MAX
        accepted = _clone(admin_page, source_id, multibyte)
        assert accepted.status == 200, f"50-character multibyte title refused: {accepted.status} {accepted.text()}"

        clones = _find_changes(admin_page, token, multibyte)
        assert clones, "multibyte clone not stored with the exact title"
        clone = clones[0]
        fields = _core_fields(clone)
        assert all(fields.values()), f"could not read the clone's fields: {clone}"

        saved = _post(admin_page, f"/service-desk/api/change/{clone['id']}", dict(fields, subject=clone["subject"], id=clone["id"]))
        assert saved.ok, f"saving the clone unchanged failed: {saved.status} {saved.text()}"
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_change_with_empty_or_duplicate_title_is_rejected(admin_page: Page):
    """Automates: Clone dialog rejects an empty or duplicate title."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"Duplicate source {token}"
    try:
        source_id = _create_change(admin_page, subject, token)

        empty = _clone(admin_page, source_id, "")
        assert empty.status != 200, "an empty title was accepted"

        duplicate = _clone(admin_page, source_id, subject)
        assert duplicate.status != 200, "a duplicate title was accepted"
        assert TITLE_TAKEN in duplicate.text()
        assert len(_find_change_ids(admin_page, token, subject)) == 1
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_clone_dialog_empty_title_blocked_and_duplicate_title_refused(admin_page: Page):
    """Automates: Clone dialog rejects an empty or duplicate title (in the dialog: required error with no POST cloner/clone, then the duplicate message)."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"Duplicate dialog {token}"
    clone_posts = []
    try:
        _create_change(admin_page, subject, token)
        title = _open_clone_dialog(admin_page, subject)
        admin_page.on("request", lambda r: clone_posts.append(r.url) if r.method == "POST" and "/cloner/clone" in r.url else None)

        title.fill("")
        admin_page.get_by_role("button", name="Clone").click()
        expect(admin_page.get_by_text(re.compile(r"this field is required", re.I))).to_be_visible()
        assert clone_posts == [], f"an empty title was sent to the server: {clone_posts}"

        title.fill(subject)
        admin_page.get_by_role("button", name="Clone").click()
        expect(admin_page.get_by_text(TITLE_TAKEN)).to_be_visible()
        assert len(_find_change_ids(admin_page, token, subject)) == 1
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
@pytest.mark.parametrize("module,list_path,delete_path,bad_prefix,good_prefix", [
    ("teams", "/api/admin/team-list", "/api/admin/delete-team/{}", "Team #2 & Co", "Team-2 Copy"),
    ("departments", "/api/admin/departments-list", "/api/admin/delete-department/{}", "Dept (EU)", "Dept-EU"),
])
def test_clone_admin_record_keeps_strict_title_rule(admin_page: Page, module, list_path, delete_path, bad_prefix, good_prefix):
    """Automates: Cloning an admin configuration record still enforces the strict title rule (Team and Department)."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    listing = _get(admin_page, list_path)
    assert listing.ok, f"{list_path} failed: {listing.status}"
    record_id = _first_record_id(listing.json())
    if not record_id:
        pytest.skip(f"No existing {module} record to clone")

    def clone(title):
        return _post(admin_page, "/cloner/clone", {"id": record_id, "title": title, "module": module, "title_column": "name", "relationships": []})

    bad = clone(f"{bad_prefix} {token}")
    assert bad.status != 200, "a title with special characters was accepted for an admin record"
    assert TITLE_FORMAT_ERROR in bad.text(), bad.text()

    good = clone(f"{good_prefix} {token}")
    assert good.status == 200, f"plain title refused: {good.status} {good.text()}"
    new_id = (good.json().get("data") or {}).get("id")
    assert new_id, "clone id missing from the response"
    _delete(admin_page, delete_path.format(new_id))


@pytest.mark.issue(16492)
def test_plain_clone_copies_change_data_and_logs_cloned_note(admin_page: Page):
    """Automates: Cloning a Change with a plain title still works and copies its data (requester, status, change type, new id and identifier, cloned note)."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    subject = f"Plain source {token}"
    clone_title = f"Plain copy {token}"
    try:
        source_id = _create_change(admin_page, subject, token)
        resp = _clone(admin_page, source_id, clone_title)
        assert resp.status == 200, f"plain clone refused: {resp.status} {resp.text()}"

        source = _find_changes(admin_page, token, subject)[0]
        clones = _find_changes(admin_page, token, clone_title)
        assert clones, "plain clone not found"
        clone = clones[0]

        assert clone["id"] != source["id"]
        assert clone.get("identifier") != source.get("identifier")
        assert _core_fields(clone) == _core_fields(source)

        log = _get(admin_page, f"/service-desk/api/change-log/{clone['id']}")
        assert log.status == 200
        assert "cloned from" in log.text(), "no 'cloned from' note in the clone's activity log"
    finally:
        _cleanup(admin_page, token)


@pytest.mark.issue(16492)
def test_cloned_change_activity_log_tab_loads(admin_page: Page):
    """Automates: Activity log of a cloned Change loads when no workflow applies (view page, Activity Log tab, data.change_activity_logs)."""
    admin_page.goto(CHANGES_LIST)
    token = uuid.uuid4().hex[:8]
    clone_title = f"Copy (no workflow) #1 {token}"
    log_responses = []
    try:
        source_id = _create_change(admin_page, f"Log source {token}", token)
        resp = _clone(admin_page, source_id, clone_title)
        assert resp.status == 200, f"clone refused: {resp.status} {resp.text()}"
        clone_ids = _find_change_ids(admin_page, token, clone_title)
        assert clone_ids
        clone_id = clone_ids[0]

        admin_page.on("response", lambda r: log_responses.append(r) if f"/service-desk/api/change-log/{clone_id}" in r.url else None)
        admin_page.goto(f"/service-desk/changes/{clone_id}/show")
        tab = admin_page.get_by_text("Activity Log", exact=True).first
        expect(tab).to_be_visible()
        tab.click()
        admin_page.wait_for_load_state("networkidle")

        assert log_responses, "the Activity Log tab did not request the change log"
        assert all(r.status == 200 for r in log_responses), [r.status for r in log_responses]

        api = _get(admin_page, f"/service-desk/api/change-log/{clone_id}")
        assert api.status == 200
        assert "change_activity_logs" in (api.json().get("data") or {})
    finally:
        _cleanup(admin_page, token)
