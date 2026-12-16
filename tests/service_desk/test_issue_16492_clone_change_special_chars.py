import re
import uuid

import pytest
from playwright.sync_api import Page, expect

CHANGES_LIST = "/service-desk/changes/list"


def _suffix():
    return uuid.uuid4().hex[:8]


def _csrf(page: Page):
    return page.locator('meta[name="csrf-token"]').first.get_attribute("content")


def _open_clone_dialog(page: Page):
    page.goto(CHANGES_LIST)
    clone_link = page.get_by_role("link", name="Clone").first
    expect(clone_link).to_be_visible()
    clone_link.click()
    title = page.locator('input[name="title"]')
    expect(title).to_be_visible()
    return title


def _is_clone_post(response):
    return "/cloner/clone" in response.url and response.request.method == "POST"


def _clone(page: Page, title_text: str):
    field = _open_clone_dialog(page)
    field.fill(title_text)
    with page.expect_response(_is_clone_post) as info:
        page.get_by_role("button", name="Clone").click()
    return info.value


def _delete_change(page: Page, change_id):
    page.request.delete(
        f"/service-desk/api/change/{change_id}",
        headers={"X-CSRF-TOKEN": _csrf(page), "Accept": "application/json"},
    )


def _created_id(response):
    if response.status != 200:
        return None
    body = response.json()
    return (body.get("data") or {}).get("id")


@pytest.mark.issue(16492)
@pytest.mark.parametrize(
    "base",
    [
        "DB upgrade (phase #2) & rollback",
        "owner@team_a, été",
        "変更 テスト",
    ],
)
def test_clone_change_title_with_special_characters(admin_page: Page, base):
    """Automates: Clone a Change whose subject contains special characters / Clone a Change using @ _ , and accented or non-Latin characters in the title."""
    title = f"{base} {_suffix()}"
    response = _clone(admin_page, title)
    change_id = _created_id(response)
    try:
        assert response.status == 200, response.text()
        assert response.json().get("success") is True
        assert change_id
        expect(admin_page.get_by_text("Successfully cloned")).to_be_visible()
        expect(admin_page.get_by_text("The title format is invalid.")).to_have_count(0)
    finally:
        if change_id:
            _delete_change(admin_page, change_id)


@pytest.mark.issue(16492)
def test_cloned_change_title_limit_is_50(admin_page: Page):
    """Automates: Cloned Change title length limit matches the Change form (50 characters)."""
    created = []

    def collect(resp):
        if _is_clone_post(resp) and resp.status == 200:
            data = resp.json().get("data") or {}
            if data.get("id"):
                created.append(data["id"])

    admin_page.on("response", collect)
    try:
        title_51 = ("Limit " + uuid.uuid4().hex + "x" * 51)[:51]
        assert len(title_51) == 51
        field = _open_clone_dialog(admin_page)
        field.fill(title_51)
        admin_page.get_by_role("button", name="Clone").click()
        expect(admin_page.get_by_text(re.compile(r"The title should be less than\s*50\s*characters"))).to_be_visible()
        expect(admin_page.get_by_text("Successfully cloned")).to_have_count(0)
    finally:
        admin_page.remove_listener("response", collect)
        for change_id in created:
            _delete_change(admin_page, change_id)
    assert not created, "a 51-character title was accepted for a cloned Change"


@pytest.mark.issue(16492)
def test_clone_change_duplicate_title_rejected(admin_page: Page):
    """Automates: Clone dialog rejects an empty or duplicate title (duplicate part, regression check)."""
    title = f"Dup check {_suffix()}"
    first = _clone(admin_page, title)
    change_id = _created_id(first)
    try:
        assert first.status == 200, first.text()
        second = _clone(admin_page, title)
        assert second.status == 412
        assert second.json()["message"]["title"] == "The title has already been taken."
        expect(admin_page.get_by_text("The title has already been taken.")).to_be_visible()
    finally:
        if change_id:
            _delete_change(admin_page, change_id)


@pytest.mark.issue(16492)
def test_cloned_change_activity_log_loads(admin_page: Page):
    """Automates: Activity log of a cloned Change loads when a change workflow ran on the clone.
    This only exercises the fault when an active change workflow matches the cloned Change (see precondition)."""
    response = _clone(admin_page, f"Log check {_suffix()}")
    change_id = _created_id(response)
    try:
        assert change_id, response.text()
        log = admin_page.request.get(
            f"/service-desk/api/change-log/{change_id}", headers={"Accept": "application/json"}
        )
        assert log.status == 200, log.text()
        assert "change_activity_logs" in (log.json().get("data") or {})
    finally:
        if change_id:
            _delete_change(admin_page, change_id)
