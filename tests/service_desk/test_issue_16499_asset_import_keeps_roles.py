import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

IMPORTER_PATH = "/admin/service-desk/asset-importer/settings"
IMPORT_SUCCESS = "Success! Records will be imported in the background, you will be notified after completion."
IMPORT_TIMEOUT_S = 240


def _profile(page: Page):
    return page.request.get("/api/profile/info", headers={"Accept": "application/json"})


def _role_ids(profile_data: dict) -> list:
    return sorted(r.get("role_id") for r in profile_data.get("roles", []))


def _first_asset_type_name(page: Page) -> str:
    resp = page.request.get("/service-desk/api/dependency/asset_types?meta=true")
    assert resp.ok, f"asset type list failed: {resp.status}"
    types = resp.json().get("data", {}).get("asset_types", [])
    if not types:
        pytest.skip("No asset type exists; create one before running this test")
    return types[0]["name"]


def _csv_line(values) -> str:
    return ",".join('"' + str(v).replace('"', '""') + '"' for v in values)


def _csrf(page: Page) -> str:
    return page.locator('meta[name="csrf-token"]').first.get_attribute("content") or ""


def _map(page: Page, label: str, heading: str):
    row = page.locator("tr.faveo-attribute-elements").filter(
        has=page.locator(
            "span[id^='faveo-attribute-label-']",
            has_text=re.compile(r"^\s*" + re.escape(label) + r"\s*$", re.I),
        )
    )
    expect(row).to_have_count(1)
    row.locator("select.attribute-list").select_option(value=heading)


def _run_import(admin_page: Page, csv_text: str, mappings):
    admin_page.goto(IMPORTER_PATH)
    expect(admin_page.get_by_text("Upload Spreadsheet")).to_be_visible()
    admin_page.locator("#import_file").set_input_files(
        files=[{
            "name": f"qa_16499_{uuid.uuid4().hex[:8]}.csv",
            "mimeType": "text/csv",
            "buffer": csv_text.encode("utf-8"),
        }]
    )
    admin_page.locator("#upload-btn").click()
    expect(admin_page.get_by_text("Import mapper")).to_be_visible()
    for label, heading in mappings:
        _map(admin_page, label, heading)
    admin_page.locator("#sd-import-mapper-submit").click()
    expect(admin_page.get_by_text(IMPORT_SUCCESS)).to_be_visible()


def _wait_for_asset(page: Page, name: str):
    """Poll the asset list until the background import has created the asset."""
    deadline = time.monotonic() + IMPORT_TIMEOUT_S
    while time.monotonic() < deadline:
        resp = page.request.get("/service-desk/api/asset-lists", params={"search-query": name})
        if resp.ok:
            items = resp.json().get("data", {}).get("data", [])
            if items:
                return items[0]
        page.wait_for_timeout(2000)  # poll interval while the queue worker runs
    return None


@pytest.mark.issue(16499)
def test_existing_agent_in_used_by_keeps_roles(admin_page: Page, agent_page: Page):
    """Automates: Existing agent listed in Used by is not turned into a user."""
    before = _profile(agent_page)
    assert before.ok, "agent fixture must be able to read its own profile"
    me = before.json()["data"]
    agent_id = me["id"]
    agent_email = me["email"]
    roles_before = _role_ids(me)
    departments = me.get("departments") or []
    if not departments:
        pytest.skip("Agent fixture has no department; the asset Department column needs an existing one")
    department = departments[0]["name"]

    admin_page.goto(IMPORTER_PATH)
    asset_type = _first_asset_type_name(admin_page)
    asset_name = f"QA-16499-{uuid.uuid4().hex[:10]}"
    csv_text = "\n".join([
        "name,description,department,asset_type,used_by",
        _csv_line([asset_name, "issue 16499", department, asset_type, agent_email]),
    ]) + "\n"

    asset = None
    try:
        _run_import(admin_page, csv_text, [
            ("Name", "name"),
            ("Description", "description"),
            ("Department", "department"),
            ("Asset Type", "asset_type"),
            ("Used By", "used_by"),
        ])
        asset = _wait_for_asset(admin_page, asset_name)
        assert asset is not None, "the import did not create the asset (is a queue worker running?)"

        after = _profile(agent_page)
        assert after.ok, (
            f"agent lost agent-panel access after the asset import (status {after.status}); "
            "its roles were replaced by the default user roles"
        )
        assert _role_ids(after.json()["data"]) == roles_before, "agent roles changed after the asset import"
    finally:
        token = _csrf(admin_page)
        headers = {"X-CSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
        check = _profile(agent_page)
        if not check.ok or _role_ids(check.json()["data"]) != roles_before:
            admin_page.request.post(
                f"/associate-roles/user/{agent_id}",
                data={"role_ids": [r for r in roles_before if r is not None]},
                headers=headers,
            )
        if asset and asset.get("id"):
            admin_page.request.delete(f"/service-desk/api/asset-delete/{asset['id']}", headers=headers)


@pytest.mark.issue(16499)
def test_asset_importer_refused_for_agent(agent_page: Page):
    """Automates: Asset importer is refused without the asset import permission (agent fixture without admin access)."""
    resp = agent_page.request.get("/service-desk/asset-importer", max_redirects=0)
    assert resp.status == 403, f"expected 403 for an agent without manage_sd_asset_import, got {resp.status}"
