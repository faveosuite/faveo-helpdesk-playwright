import re
import json
import uuid

import pytest
from playwright.sync_api import Page, expect


CLONE_URL = "/cloner/clone"
CHANGE_LIST_URL = "/service-desk/api/change-list"
FORMAT_ERROR = "The title format is invalid"


def _xsrf_headers(page: Page) -> dict:
    token = ""
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return {
        "X-XSRF-TOKEN": token,
        "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }


def _first_change_id(page: Page):
    resp = page.request.get(CHANGE_LIST_URL + "?limit=1&page=1", headers={"Accept": "application/json"})
    expect(resp).to_be_ok()
    data = resp.json().get("data", {})
    rows = data.get("data") or data.get("changes") or []
    if not rows:
        pytest.skip("No Change exists to clone")
    return rows[0]["id"]


def _clone(page: Page, change_id, title: str):
    payload = {
        "id": change_id,
        "module": "change",
        "title": title,
        "title_column": "subject",
        "is_serviceDesk": 1,
        "relationships": [],
    }
    return page.request.post(CLONE_URL, data=payload, headers=_xsrf_headers(page))


def _delete_change(page: Page, change_id):
    page.request.delete(f"/service-desk/api/change/{change_id}", headers=_xsrf_headers(page))


def _cloned_id(resp):
    try:
        return resp.json()["data"]["id"]
    except Exception:
        return None


@pytest.mark.issue(16492)
def test_clone_change_with_special_characters_in_dialog(admin_page: Page):
    """Automates: Clone a Change whose subject contains special characters (UI, Clone dialog)."""
    admin_page.goto("/service-desk/changes/list")
    clone_link = admin_page.get_by_role("link", name="Clone").first
    expect(clone_link).to_be_visible()
    clone_link.click()

    title_input = admin_page.locator('input[name="title"][aria-label="Title"]')
    expect(title_input).to_be_visible()
    title = f"DB upgrade (phase #2) & rollback {uuid.uuid4().hex[:8]}"
    title_input.fill(title)

    with admin_page.expect_response(
        lambda r: r.url.endswith(CLONE_URL) and r.request.method == "POST"
    ) as resp_info:
        admin_page.get_by_role("button", name="Clone").click()
    resp = resp_info.value
    new_id = _cloned_id(resp) if resp.ok else None
    try:
        expect(admin_page.get_by_text("Successfully cloned")).to_be_visible()
        expect(admin_page.get_by_text(FORMAT_ERROR)).to_have_count(0)
        assert resp.status == 200, f"Clone rejected: {resp.status} {resp.text()}"
    finally:
        if new_id:
            _delete_change(admin_page, new_id)


@pytest.mark.issue(16492)
@pytest.mark.parametrize(
    "base",
    [
        "Patch @ node_1, step-2",
        "Mise à jour & redémarrage",
        "データベース更新",
    ],
)
def test_clone_api_accepts_free_text_subject(admin_page: Page, base: str):
    """Automates: Clone a Change using @ _ , and accented or non-Latin characters in the title (API)."""
    admin_page.goto("/service-desk/changes/list")
    change_id = _first_change_id(admin_page)
    title = f"{base} {uuid.uuid4().hex[:8]}"
    resp = _clone(admin_page, change_id, title)
    new_id = _cloned_id(resp) if resp.ok else None
    try:
        assert FORMAT_ERROR not in resp.text()
        expect(resp).to_be_ok()
    finally:
        if new_id:
            _delete_change(admin_page, new_id)


@pytest.mark.issue(16492)
def test_clone_change_title_limited_to_50_characters(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters)."""
    admin_page.goto("/service-desk/changes/list")
    change_id = _first_change_id(admin_page)
    too_long = ("a" * 43) + uuid.uuid4().hex[:8]  # 51 characters
    assert len(too_long) == 51
    resp = _clone(admin_page, change_id, too_long)
    new_id = _cloned_id(resp) if resp.ok else None
    try:
        assert resp.status == 412, f"51-character subject was accepted: {resp.status}"
        assert "title" in json.dumps(resp.json())
    finally:
        if new_id:
            _delete_change(admin_page, new_id)


@pytest.mark.issue(16492)
def test_activity_log_of_cloned_change_loads(admin_page: Page):
    """Automates: Activity log of a cloned Change loads when a change workflow ran on the clone.

    Exposes the 500 only when the environment has an active change workflow matching the source Change.
    """
    admin_page.goto("/service-desk/changes/list")
    change_id = _first_change_id(admin_page)
    resp = _clone(admin_page, change_id, f"Workflow clone {uuid.uuid4().hex[:8]}")
    expect(resp).to_be_ok()
    new_id = _cloned_id(resp)
    try:
        log = admin_page.request.get(
            f"/service-desk/api/change-log/{new_id}", headers={"Accept": "application/json"}
        )
        assert "final_value" not in log.text() or log.status == 200
        expect(log).to_be_ok()
    finally:
        if new_id:
            _delete_change(admin_page, new_id)
