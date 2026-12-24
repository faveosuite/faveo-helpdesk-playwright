import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

SETTINGS_PATH = "/admin/whatsapp/settings"
LIST_API = "/whatsapp/api/WhatsappNumberList"
CREATE_API = "/whatsapp/api/createOrUpdate"
DELETE_API = "/whatsapp/api/WhatsappNumberDelete"
DEPT_LABEL = "Which department do you want this number to create tickets to?"
EDIT_TITLE = "Edit WhatsApp Configurations"
UPDATED_MSG = "WhatsApp configuration has been updated successfully"


def _xsrf_headers(page: Page) -> dict:
    token = ""
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return {"X-XSRF-TOKEN": token, "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


def _two_departments(page: Page):
    resp = page.request.get("/api/dependency/departments", params={"limit": "50"})
    assert resp.ok, resp.text()
    data = resp.json().get("data", {})
    items = data.get("departments", data) if isinstance(data, dict) else data
    if isinstance(items, dict):
        items = items.get("data", [])
    items = [d for d in items if isinstance(d, dict) and d.get("id") and d.get("name")]
    if len(items) < 2:
        pytest.skip("Two departments are needed for this test")
    first = items[0]
    second = next((d for d in items[1:] if d["name"] not in first["name"] and first["name"] not in d["name"]), None)
    if second is None:
        pytest.skip("Two departments with distinct names are needed")
    return first, second


def _twilio_provider(page: Page) -> dict:
    resp = page.request.get("/whatsapp/api/getProviders")
    if not resp.ok:
        pytest.skip("WhatsApp plugin is not available for this admin")
    providers = resp.json().get("data", [])
    twilio = next((p for p in providers if p.get("name") == "Twilio"), None)
    if twilio is None:
        pytest.skip("Twilio provider is not configured")
    return twilio


def _create_number(page: Page, dept_id: int) -> dict:
    provider = _twilio_provider(page)
    suffix = uuid.uuid4().hex
    name = f"qa15579_{suffix[:10]}"
    phone_tail = f"{int(suffix[:8], 16) % 10000:04d}"
    payload = {
        "provider": {"name": "Twilio"},
        "provider_id": provider["id"],
        "sid": "AC" + uuid.uuid4().hex,
        "token": "wrong-token-" + uuid.uuid4().hex,
        "name": name,
        "business_phone": "+1201555" + phone_tail,
        "country_code": "1",
        "iso": "us",
        "new_ticket_interval": 1,
        "is_image_inline": True,
        "dept_id": dept_id,
        "skip_credential_validation": True,
    }
    resp = page.request.post(CREATE_API, data=json.dumps(payload),
                             headers={**_xsrf_headers(page), "Content-Type": "application/json"})
    assert resp.ok, resp.text()
    listing = page.request.get(LIST_API, params={"search-query": name, "page": "1", "limit": "10"})
    assert listing.ok, listing.text()
    rows = listing.json()["data"]["data"]
    record = next(r for r in rows if r["name"] == name)
    return {"id": record["id"], "name": name, "payload": payload}


def _delete_number(page: Page, record_id) -> None:
    page.request.delete(f"{DELETE_API}/{record_id}", headers=_xsrf_headers(page))


def _open_edit(page: Page, name: str):
    page.goto(SETTINGS_PATH)
    row = page.get_by_role("row").filter(has_text=name)
    expect(row).to_be_visible(timeout=15000)
    row.get_by_role("button", name="Edit").click()
    expect(page.get_by_text(EDIT_TITLE)).to_be_visible()
    expect(page.get_by_text(DEPT_LABEL)).to_be_visible(timeout=15000)
    return row


def _department_select(page: Page):
    return page.get_by_text(DEPT_LABEL).locator(
        "xpath=ancestor::*[.//*[contains(@class,'faveo-dynamic-select')]][1]"
    ).locator(".faveo-dynamic-select").first


def _saved(page: Page, record_id) -> dict:
    resp = page.request.get(f"{LIST_API}/{record_id}")
    assert resp.ok, resp.text()
    return resp.json()["data"]


@pytest.mark.issue(15579)
def test_changed_department_shows_in_list_and_is_saved(admin_page: Page):
    """Automates: Changing the department of a WhatsApp number updates the list and is saved;
    and: Reopening the edit dialog after an update shows the saved values."""
    dept_a, dept_b = _two_departments(admin_page)
    record = _create_number(admin_page, dept_a["id"])
    try:
        row = _open_edit(admin_page, record["name"])
        select = _department_select(admin_page)
        expect(select).to_contain_text(dept_a["name"])
        select.click()
        select.locator("input").fill(dept_b["name"])
        admin_page.get_by_role("option", name=dept_b["name"], exact=True).first.click()
        expect(select).to_contain_text(dept_b["name"])

        admin_page.get_by_role("button", name="Update").click()
        expect(admin_page.get_by_text(UPDATED_MSG)).to_be_visible(timeout=15000)
        expect(admin_page.get_by_text(EDIT_TITLE)).to_be_hidden(timeout=15000)

        expect(row).to_contain_text(dept_b["name"], timeout=15000)

        saved = _saved(admin_page, record["id"])
        assert saved["dept_id"] == dept_b["id"], saved

        row.get_by_role("button", name="Edit").click()
        expect(admin_page.get_by_text(DEPT_LABEL)).to_be_visible(timeout=15000)
        expect(_department_select(admin_page)).to_contain_text(dept_b["name"])
    finally:
        _delete_number(admin_page, record["id"])


@pytest.mark.issue(15579)
def test_update_without_department_change_keeps_department(admin_page: Page):
    """Automates: Updating without touching the department keeps the existing department."""
    dept_a, _ = _two_departments(admin_page)
    record = _create_number(admin_page, dept_a["id"])
    try:
        row = _open_edit(admin_page, record["name"])
        expect(_department_select(admin_page)).to_contain_text(dept_a["name"])
        admin_page.get_by_role("button", name="Update").click()
        expect(admin_page.get_by_text(UPDATED_MSG)).to_be_visible(timeout=15000)
        expect(admin_page.get_by_text(EDIT_TITLE)).to_be_hidden(timeout=15000)
        expect(row).to_contain_text(dept_a["name"], timeout=15000)
        saved = _saved(admin_page, record["id"])
        assert saved["dept_id"] == dept_a["id"], saved
        assert saved["business_phone"] == record["payload"]["business_phone"], saved
    finally:
        _delete_number(admin_page, record["id"])


@pytest.mark.issue(15579)
def test_update_api_rejects_unknown_department(admin_page: Page):
    """Automates: An invalid department id sent to the update endpoint is rejected."""
    dept_a, _ = _two_departments(admin_page)
    record = _create_number(admin_page, dept_a["id"])
    try:
        payload = dict(record["payload"])
        payload["dept_id"] = 999999999
        resp = admin_page.request.post(f"{CREATE_API}/{record['id']}", data=json.dumps(payload),
                                       headers={**_xsrf_headers(admin_page), "Content-Type": "application/json"})
        assert not resp.ok, resp.text()
        saved = _saved(admin_page, record["id"])
        assert saved["dept_id"] == dept_a["id"], saved
    finally:
        _delete_number(admin_page, record["id"])
