import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

CHANGES_LIST = "/service-desk/changes"
CLONE_ENDPOINT = "/cloner/clone"
FORMAT_ERROR = re.compile(r"format is invalid", re.I)
SUCCESS = "Successfully cloned"
SD_CHANGE_PARAMS = {
    "title_column": "subject",
    "is_serviceDesk": 1,
    "syncable_relations": {"attachAssets": {"type": "sd_changes"}},
}


# ---------------------------------------------------------------- helpers

def _xsrf_headers(page: Page) -> dict:
    """Laravel accepts the XSRF-TOKEN cookie value back as the X-XSRF-TOKEN header."""
    headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            value = cookie["value"].replace("%3D", "=").replace("%2F", "/").replace("%2B", "+")
            headers["X-XSRF-TOKEN"] = value
    return headers


def _unescape(text: str) -> str:
    return (
        text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        .replace("&#039;", "'").replace("&amp;", "&")
    )


def _delete_changes(page: Page, ids: list) -> None:
    for change_id in ids:
        page.request.delete(f"/service-desk/api/change/{change_id}", headers=_xsrf_headers(page))


def _require_a_change(page: Page) -> None:
    response = page.request.get("/service-desk/api/change-list", params={"limit": 1, "page": 1})
    assert response.ok, f"change list returned {response.status}"
    if not response.json()["data"]["changes"]:
        pytest.skip("needs at least one existing Change to clone")


def _first_change_id(page: Page) -> int:
    response = page.request.get("/service-desk/api/change-list", params={"limit": 1, "page": 1})
    assert response.ok, f"change list returned {response.status}"
    changes = response.json()["data"]["changes"]
    if not changes:
        pytest.skip("needs at least one existing Change to clone")
    return changes[0]["id"]


def _get_change(page: Page, change_id) -> dict:
    response = page.request.get(f"/service-desk/api/change/{change_id}")
    assert response.ok, f"GET service-desk/api/change/{change_id} returned {response.status}"
    return response.json()["data"]["change"]


def _changes_with_subject(page: Page, token: str, subject: str) -> list:
    """Ids of Changes whose subject is exactly `subject`, found by searching the list for a unique token."""
    response = page.request.get(
        "/service-desk/api/change-list", params={"search-query": token, "limit": 50, "page": 1}
    )
    assert response.ok, f"change list search returned {response.status}"
    found = []
    for change in response.json()["data"]["changes"]:
        text = _unescape(re.sub(r"<[^>]+>", "", str(change.get("subject", "")))).strip()
        if text == subject:
            found.append(change["id"])
    return found


def _create_source_change(page: Page, subject: str, token: str) -> int:
    """Creates a Change through POST service-desk/api/change, copying the required fields of an existing one."""
    base = _get_change(page, _first_change_id(page))
    form = {
        "subject": subject,
        "requester_id": str(base["requester_id"]),
        "status_id": str(base["status_id"]),
        "change_type_id": str(base["change_type_id"]),
    }
    if base.get("priority_id"):
        form["priority_id"] = str(base["priority_id"])
    response = page.request.post("/service-desk/api/change", form=form, headers=_xsrf_headers(page))
    assert response.ok, f"creating the source Change failed: {response.status} {response.text()}"
    ids = _changes_with_subject(page, token, subject)
    assert len(ids) == 1, f"expected the new source Change '{subject}' to be listed once, got {ids}"
    return ids[0]


def _edit_change(page: Page, change_id, description: str):
    change = _get_change(page, change_id)
    form = {
        "id": str(change_id),
        "subject": change["subject"],
        "requester_id": str(change["requester_id"]),
        "status_id": str(change["status_id"]),
        "change_type_id": str(change["change_type_id"]),
        "description": description,
    }
    if change.get("priority_id"):
        form["priority_id"] = str(change["priority_id"])
    return page.request.post(f"/service-desk/api/change/{change_id}", form=form, headers=_xsrf_headers(page))


def _api_clone(page: Page, module: str, source_id, title: str, extra: dict):
    payload = {"id": source_id, "title": title, "module": module, "relationships": []}
    payload.update(extra)
    return page.request.post(CLONE_ENDPOINT, data=payload, headers=_xsrf_headers(page))


def _first_id_in(payload):
    """First object with an id and a name anywhere in a list response."""
    if isinstance(payload, dict):
        if "id" in payload and "name" in payload:
            return payload["id"]
        values = payload.values()
    elif isinstance(payload, list):
        values = payload
    else:
        return None
    for value in values:
        found = _first_id_in(value)
        if found is not None:
            return found
    return None


def _track_clones(page: Page) -> list:
    created = []

    def on_response(response):
        if CLONE_ENDPOINT in response.url and response.request.method == "POST" and response.ok:
            try:
                clone_id = (response.json().get("data") or {}).get("id")
            except Exception:
                clone_id = None
            if clone_id:
                created.append(clone_id)

    page.on("response", on_response)
    return created


def _open_clone_dialog(page: Page, row_text: str = ""):
    page.goto(CHANGES_LIST)
    if row_text:
        row = page.get_by_role("row").filter(has_text=row_text)
        expect(row).to_have_count(1)
        clone_action = row.get_by_role("link", name="Clone", exact=True)
    else:
        clone_action = page.get_by_role("link", name="Clone", exact=True).first
    expect(clone_action).to_be_visible()
    clone_action.click()
    title = page.get_by_role("textbox", name="Title", exact=True)
    expect(title).to_be_visible()
    expect(title).to_have_value(re.compile(r"^Copy of "))
    return title


def _submit_clone(page: Page):
    with page.expect_response(
        lambda r: CLONE_ENDPOINT in r.url and r.request.method == "POST"
    ) as info:
        page.get_by_role("button", name="Clone", exact=True).click()
    return info.value


def _clone_with_title(page: Page, title_text: str, row_text: str = ""):
    title = _open_clone_dialog(page, row_text)
    title.fill(title_text)
    return _submit_clone(page)


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16492)
def test_clone_change_with_special_characters_in_title(admin_page: Page):
    """Automates: Clone a Change whose subject contains special characters."""
    _require_a_change(admin_page)
    created = _track_clones(admin_page)
    title_text = f"DB upgrade (phase #2) & rollback {uuid.uuid4().hex[:8]}"
    try:
        response = _clone_with_title(admin_page, title_text)
        assert response.status == 200, f"clone refused: {response.status} {response.text()}"
        expect(admin_page.get_by_text(SUCCESS)).to_be_visible()
        expect(admin_page.get_by_text(FORMAT_ERROR)).to_have_count(0)
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_clone_special_subject_source_prefills_title_and_stores_subject(admin_page: Page):
    """Automates: Clone a Change whose subject contains special characters (pre-filled title, data.id, stored subject)."""
    _require_a_change(admin_page)
    token = uuid.uuid4().hex[:8]
    source_subject = f"DB upgrade (phase #2) & rollback {token}"
    source_id = _create_source_change(admin_page, source_subject, token)
    created = [source_id]
    try:
        title = _open_clone_dialog(admin_page, source_subject)
        expect(title).to_have_value(f"Copy of {source_subject}")
        response = _submit_clone(admin_page)
        assert response.status == 200, f"clone refused: {response.status} {response.text()}"
        clone_id = response.json()["data"]["id"]
        created.append(clone_id)
        expect(admin_page.get_by_text(SUCCESS)).to_be_visible()
        expect(admin_page.get_by_text(FORMAT_ERROR)).to_have_count(0)
        assert _get_change(admin_page, clone_id)["subject"] == f"Copy of {source_subject}"
        assert _changes_with_subject(admin_page, token, f"Copy of {source_subject}") == [clone_id]
        admin_page.goto(f"/service-desk/changes/{clone_id}/show")
        expect(admin_page.get_by_text(f"Copy of {source_subject}").first).to_be_visible()
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_clone_change_with_symbols_and_non_latin_title(admin_page: Page):
    """Automates: Clone a Change using @ _ , and accented or non-Latin characters in the title."""
    _require_a_change(admin_page)
    created = _track_clones(admin_page)
    suffix = uuid.uuid4().hex[:6]
    titles = [
        f"ops@site_db, rollback {suffix}",
        f"Mise à jour données Größe {suffix}",
        f"数据库升级 计划 {suffix}",
    ]
    try:
        for title_text in titles:
            response = _clone_with_title(admin_page, title_text)
            assert response.status == 200, f"clone of '{title_text}' refused: {response.status} {response.text()}"
            expect(admin_page.get_by_text(SUCCESS)).to_be_visible()
            expect(admin_page.get_by_text(SUCCESS)).to_be_hidden()
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_clone_cyrillic_and_accented_titles_are_stored_as_typed(admin_page: Page):
    """Automates: Clone a Change using @ _ , and accented or non-Latin characters in the title (Cyrillic, '–', stored subjects)."""
    _require_a_change(admin_page)
    created = _track_clones(admin_page)
    suffix = uuid.uuid4().hex[:6]
    titles = [
        f"Обновление базы {suffix}",
        f"Mise à jour données – Größe {suffix}",
    ]
    try:
        for title_text in titles:
            response = _clone_with_title(admin_page, title_text)
            assert response.status == 200, f"clone of '{title_text}' refused: {response.status} {response.text()}"
            clone_id = response.json()["data"]["id"]
            expect(admin_page.get_by_text(SUCCESS)).to_be_visible()
            expect(admin_page.get_by_text(SUCCESS)).to_be_hidden()
            assert _get_change(admin_page, clone_id)["subject"] == title_text
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_cloned_change_title_limited_to_50_characters(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters)."""
    _require_a_change(admin_page)
    created = _track_clones(admin_page)
    title_text = ("Length check " + uuid.uuid4().hex + "x" * 51)[:51]
    try:
        title = _open_clone_dialog(admin_page)
        title.fill(title_text)
        admin_page.get_by_role("button", name="Clone", exact=True).click()
        expect(admin_page.get_by_text(re.compile(r"less than 50", re.I))).to_be_visible()
        expect(admin_page.get_by_text(SUCCESS)).to_have_count(0)
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_clone_title_boundaries_50_plain_50_multibyte_and_51(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters) (50 plain, 50 multibyte, 51 refused, edit of the clone)."""
    _require_a_change(admin_page)
    source_id = _first_change_id(admin_page)
    created = _track_clones(admin_page)
    token = uuid.uuid4().hex[:7]
    plain_50 = "A" * 42 + " " + token
    multibyte_50 = "é" * 42 + " " + token
    plain_51 = "B" * 43 + " " + token
    assert len(plain_50) == 50 and len(multibyte_50) == 50 and len(plain_51) == 51
    try:
        response = _clone_with_title(admin_page, plain_50)
        assert response.status == 200, f"50-character clone refused: {response.status} {response.text()}"
        plain_clone_id = response.json()["data"]["id"]

        response = _clone_with_title(admin_page, multibyte_50)
        assert response.status == 200, f"50 multibyte characters refused: {response.status} {response.text()}"

        refused = _api_clone(admin_page, "change", source_id, plain_51, SD_CHANGE_PARAMS)
        assert refused.status != 200, "a 51-character title was accepted for a Change clone"
        assert _changes_with_subject(admin_page, token, plain_51) == []

        edited = _edit_change(admin_page, plain_clone_id, "edited after clone")
        assert edited.ok, f"editing the 50-character clone failed: {edited.status} {edited.text()}"
    finally:
        _delete_changes(admin_page, created)
        _delete_changes(admin_page, _changes_with_subject(admin_page, token, plain_51))


@pytest.mark.issue(16492)
def test_clone_rejects_empty_spaces_and_duplicate_titles(admin_page: Page):
    """Automates: Clone dialog rejects an empty or duplicate title."""
    _require_a_change(admin_page)
    source_id = _first_change_id(admin_page)
    existing_subject = _get_change(admin_page, source_id)["subject"]
    created = _track_clones(admin_page)
    clone_requests = []
    admin_page.on(
        "request",
        lambda r: clone_requests.append(r) if CLONE_ENDPOINT in r.url and r.method == "POST" else None,
    )
    try:
        title = _open_clone_dialog(admin_page)
        title.fill("")
        admin_page.get_by_role("button", name="Clone", exact=True).click()
        expect(title).to_be_visible()
        expect(admin_page.get_by_text(SUCCESS)).to_have_count(0)
        assert clone_requests == [], "an empty title was sent to POST cloner/clone"

        spaces = _api_clone(admin_page, "change", source_id, "   ", SD_CHANGE_PARAMS)
        assert spaces.status != 200, "a spaces-only title was accepted"

        title.fill(existing_subject)
        response = _submit_clone(admin_page)
        assert response.status == 412, f"duplicate title returned {response.status}"
        expect(admin_page.get_by_text("The title has already been taken.")).to_be_visible()
        assert created == [], f"a Change was created: {created}"
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_admin_config_clone_keeps_strict_title_rule(admin_page: Page):
    """Automates: Cloning an admin configuration record still enforces the strict title rule."""
    departments = admin_page.request.get("/api/admin/departments-list", params={"limit": 1})
    assert departments.ok, f"departments list returned {departments.status}"
    department_id = _first_id_in(departments.json().get("data"))
    teams = admin_page.request.get("/api/admin/team-list", params={"limit": 1})
    assert teams.ok, f"team list returned {teams.status}"
    team_id = _first_id_in(teams.json().get("data"))
    if department_id is None or team_id is None:
        pytest.skip("needs at least one Department and one Team")

    created_departments = []
    suffix = uuid.uuid4().hex[:6]
    try:
        strict = _api_clone(admin_page, "departments", department_id, f"Dept #2 & co {suffix}", {"title_column": "name"})
        assert strict.status != 200, "a department title with # and & was accepted"
        assert FORMAT_ERROR.search(strict.text()), f"expected a format error, got {strict.text()}"

        plain = _api_clone(admin_page, "departments", department_id, f"Dept copy {suffix}", {"title_column": "name"})
        assert plain.status == 200, f"plain department clone refused: {plain.status} {plain.text()}"
        created_departments.append(plain.json()["data"]["id"])

        long_team = _api_clone(admin_page, "teams", team_id, ("Team copy " + suffix + "x" * 31)[:31], {"title_column": "name"})
        assert long_team.status != 200, "a 31-character team title was accepted"
        assert re.search(r"less than 30", long_team.text()), f"expected the 30-character message, got {long_team.text()}"
    finally:
        for department in created_departments:
            admin_page.request.delete(f"/api/admin/delete-department/{department}", headers=_xsrf_headers(admin_page))


@pytest.mark.issue(16492)
def test_plain_clone_copies_change_data(admin_page: Page):
    """Automates: Cloning a Change with a plain title still works and copies its data (asset part is manual)."""
    _require_a_change(admin_page)
    token = uuid.uuid4().hex[:8]
    source_subject = f"Plain clone source {token}"
    source_id = _create_source_change(admin_page, source_subject, token)
    created = [source_id]
    try:
        response = _clone_with_title(admin_page, f"Plain clone check {token}", source_subject)
        assert response.status == 200, f"clone refused: {response.status} {response.text()}"
        clone_id = response.json()["data"]["id"]
        created.append(clone_id)
        expect(admin_page.get_by_text(SUCCESS)).to_be_visible()
        source = _get_change(admin_page, source_id)
        clone = _get_change(admin_page, clone_id)
        assert clone["subject"] == f"Plain clone check {token}"
        for field in ("requester_id", "change_type_id", "status_id", "priority_id"):
            assert clone[field] == source[field], f"{field} differs: {clone[field]} != {source[field]}"
        assert clone["identifier"] != source["identifier"]
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_activity_log_of_cloned_change_loads(admin_page: Page):
    """Automates: Activity log of a cloned Change loads when a change workflow ran on the clone
    (and, without a workflow, Activity log of a cloned Change loads when no workflow applies).
    It reproduces the 500 only when an active Change workflow matches the first Change in the list."""
    _require_a_change(admin_page)
    created = _track_clones(admin_page)
    try:
        response = _clone_with_title(admin_page, f"Activity log clone {uuid.uuid4().hex[:8]}")
        assert response.status == 200, f"clone refused: {response.status} {response.text()}"
        clone_id = response.json()["data"]["id"]
        log = admin_page.request.get(f"/service-desk/api/change-log/{clone_id}")
        assert log.status == 200, f"change-log returned {log.status}"
        assert "change_activity_logs" in log.json()["data"]
        admin_page.goto(f"/service-desk/changes/{clone_id}/show")
        expect(admin_page.get_by_text(re.compile(r"final_value"))).to_have_count(0)
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_cloned_change_log_has_cloned_entry_linking_source(admin_page: Page):
    """Automates: Activity log of a cloned Change loads when no workflow applies (precondition: no active Change workflow matches)."""
    _require_a_change(admin_page)
    token = uuid.uuid4().hex[:8]
    source_subject = f"No workflow source {token}"
    source_id = _create_source_change(admin_page, source_subject, token)
    created = [source_id]
    try:
        response = _clone_with_title(admin_page, f"No workflow clone {token}", source_subject)
        assert response.status == 200, f"clone refused: {response.status} {response.text()}"
        clone_id = response.json()["data"]["id"]
        created.append(clone_id)
        log = admin_page.request.get(f"/service-desk/api/change-log/{clone_id}")
        assert log.status == 200, f"change-log returned {log.status}"
        text = json.dumps(log.json()["data"]["change_activity_logs"], ensure_ascii=False)
        assert "has been cloned from" in text, "no 'cloned' entry in the clone's activity log"
        assert f"changes/{source_id}/show" in text, "the 'cloned' entry does not link to the source Change"
    finally:
        _delete_changes(admin_page, created)


@pytest.mark.issue(16492)
def test_edit_cloned_change_with_special_subject(admin_page: Page):
    """Automates: Edit a cloned Change whose subject contains special characters."""
    _require_a_change(admin_page)
    created = _track_clones(admin_page)
    title_text = f"Clone edit (#5) & check {uuid.uuid4().hex[:8]}"
    try:
        response = _clone_with_title(admin_page, title_text)
        assert response.status == 200, f"clone refused: {response.status} {response.text()}"
        clone_id = response.json()["data"]["id"]
        before = admin_page.request.get(f"/service-desk/api/change-log/{clone_id}")
        assert before.status == 200, f"change-log returned {before.status}"
        entries_before = json.dumps(before.json()["data"]["change_activity_logs"])

        edited = _edit_change(admin_page, clone_id, f"description edited {uuid.uuid4().hex[:6]}")
        assert edited.ok, f"saving the cloned Change failed: {edited.status} {edited.text()}"
        assert _get_change(admin_page, clone_id)["subject"] == title_text

        admin_page.goto(f"/service-desk/changes/{clone_id}/show")
        expect(admin_page.get_by_text(title_text).first).to_be_visible()
        expect(admin_page.get_by_text("&amp;")).to_have_count(0)

        after = admin_page.request.get(f"/service-desk/api/change-log/{clone_id}")
        assert after.status == 200, f"change-log returned {after.status}"
        assert json.dumps(after.json()["data"]["change_activity_logs"]) != entries_before, "the update is not listed in the activity log"
    finally:
        _delete_changes(admin_page, created)
