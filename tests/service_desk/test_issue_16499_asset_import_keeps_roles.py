import json
import os
import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

IMPORT_PAGE = "/admin/service-desk/asset-importer/settings"
UPLOAD_URL = "/service-desk/asset-upload-csv"
DETAILS_URL = "/service-desk/get-asset-mapping-details/{}"
MAPPING_URL = "/service-desk/post-asset-mapping"
NO_MAPPING = "No mapping"
IMPORT_TIMEOUT_S = 180

# system field name -> CSV heading used in the generated file
FIELD_TO_HEADING = {
    "name": "asset_name",
    "department_id": "department",
    "asset_type_id": "asset_type",
    "managed_by_id": "managed_by",
    "used_by_id": "used_by",
}
HEADINGS = ["asset_name", "department", "asset_type", "managed_by", "used_by"]


def _suffix():
    return uuid.uuid4().hex[:10]


def _headers(page: Page):
    token = ""
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return {"X-XSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}


def _profile(page: Page):
    resp = page.request.get("/api/profile/info", headers=_headers(page))
    if not resp.ok:
        pytest.skip(f"api/profile/info not available for this account: {resp.status}")
    return resp.json()["data"]


def _agent_role_ids(admin_page: Page, user_id):
    """Role ids of the user as an agent, or None when the user is not an agent."""
    resp = admin_page.request.get(f"/api/admin/agent/{user_id}", headers=_headers(admin_page))
    if not resp.ok:
        return None
    agent = (resp.json().get("data") or {}).get("agent")
    if not agent:
        return None
    return sorted(role["id"] for role in agent["roles"])


def _user_id_by_email(admin_page: Page, email):
    resp = admin_page.request.get("/api/get-user-by-email", params={"email": email}, headers=_headers(admin_page))
    if not resp.ok:
        return None
    user = (resp.json().get("data") or {}).get("user")
    return user.get("id") if user else None


def _asset_type_name(admin_page: Page):
    resp = admin_page.request.get(
        "/service-desk/api/dependency/asset_types", params={"meta": "true"}, headers=_headers(admin_page)
    )
    if not resp.ok:
        pytest.skip("Asset types could not be listed")
    types = resp.json()["data"].get("asset_types") or []
    if not types:
        pytest.skip("No asset type exists to import into")
    return types[0]["name"]


def _department_name(admin_page: Page):
    profile = _profile(admin_page)
    departments = profile.get("departments") or []
    if not departments:
        pytest.skip("The admin fixture has no department to use in the import file")
    return departments[0]["name"]


def _run_import(admin_page: Page, rows):
    lines = [",".join(HEADINGS)]
    for row in rows:
        lines.append(",".join(row.get(h, "") for h in HEADINGS))
    content = ("\n".join(lines) + "\n").encode()

    upload = admin_page.request.post(
        UPLOAD_URL,
        headers=_headers(admin_page),
        multipart={"import_file": {"name": f"qa16499_{_suffix()}.csv", "mimeType": "text/csv", "buffer": content}},
    )
    if upload.status == 400 and "Sync" in upload.text():
        pytest.skip("Asset import needs the queue set to Database or Redis")
    assert upload.ok, f"upload failed: {upload.status} {upload.text()}"
    import_id = upload.json()["data"]["import_id"]

    details = admin_page.request.get(DETAILS_URL.format(import_id), headers=_headers(admin_page))
    assert details.ok, details.text()
    data = details.json()["data"]
    available = {h["id"] for h in data["csv_headers_for_mapping"]}

    columns = []
    for field in data["columns_to_import"]:
        column = dict(field)
        heading = FIELD_TO_HEADING.get(column["name"])
        if heading and heading in available and any(row.get(heading) for row in rows):
            column["mapped_to"] = heading
        elif not column.get("hidden"):
            column["mapped_to"] = NO_MAPPING
        if column.get("required") and column["mapped_to"] == NO_MAPPING:
            pytest.skip(f"Asset form has an extra required field '{column.get('label')}' this test does not fill")
        columns.append(column)

    post = admin_page.request.post(
        MAPPING_URL,
        headers=_headers(admin_page),
        data={
            "mapped_system_attributes": columns,
            "import_id": import_id,
            "update_existing": False,
            "should_handle_date": bool(data.get("handle_date_field")),
        },
    )
    assert post.ok, f"mapping rejected: {post.status} {post.text()}"


def _wait_for_user(admin_page: Page, email):
    """The import runs on the queue; poll until the marker row's user exists."""
    deadline = time.monotonic() + IMPORT_TIMEOUT_S
    while time.monotonic() < deadline:
        user_id = _user_id_by_email(admin_page, email)
        if user_id:
            return user_id
        admin_page.wait_for_timeout(2000)
    pytest.fail(f"Asset import did not process the marker row ({email}) within {IMPORT_TIMEOUT_S}s")


def _restore_roles(admin_page: Page, user_id, role_ids):
    admin_page.request.post(
        "/api/admin/agents/bulk-assign-roles",
        headers=_headers(admin_page),
        data={"agent_ids": [user_id], "role_ids": role_ids, "mode": "replace"},
    )


@pytest.mark.issue(16499)
def test_asset_importer_page_loads_for_admin(admin_page: Page):
    """Supports 'Asset import still links the asset to existing Used by and Managed by users': the importer screen is reachable."""
    admin_page.goto(IMPORT_PAGE)
    expect(admin_page.get_by_text("Upload Spreadsheet")).to_be_visible()
    expect(admin_page.locator("#import_file")).to_be_attached()
    expect(admin_page.locator("#upload-btn")).to_be_visible()


@pytest.mark.issue(16499)
def test_existing_agent_in_used_by_keeps_roles(admin_page: Page, agent_page: Page):
    """Automates 'Existing agent listed in Used by is not turned into a user'."""
    agent = _profile(agent_page)
    before = _agent_role_ids(admin_page, agent["id"])
    assert before, "The agent fixture should be an agent before the import"
    department = _department_name(admin_page)
    asset_type = _asset_type_name(admin_page)
    suffix = _suffix()
    marker = f"qa16499-marker-{suffix}@example.com"
    rows = [
        {"asset_name": f"QA16499 used-by {suffix}", "department": department, "asset_type": asset_type, "used_by": agent["email"]},
        {"asset_name": f"QA16499 marker {suffix}", "department": department, "asset_type": asset_type, "used_by": marker},
    ]
    after = before
    try:
        _run_import(admin_page, rows)
        _wait_for_user(admin_page, marker)
        after = _agent_role_ids(admin_page, agent["id"])
        assert after is not None, "The agent is no longer an agent after the asset import (roles were overwritten)"
        assert after == before, f"Agent roles changed by the asset import: {before} -> {after}"
    finally:
        if after != before:
            _restore_roles(admin_page, agent["id"], before)


@pytest.mark.issue(16499)
def test_client_in_managed_by_is_not_promoted_to_agent(admin_page: Page, client_page: Page):
    """Automates 'Client listed in Managed by is not promoted to Agent'."""
    client_email = None
    resp = client_page.request.get("/api/profile/info", headers=_headers(client_page))
    if resp.ok:
        client_email = (resp.json().get("data") or {}).get("email")
    if not client_email and "@" in os.environ.get("FAVEO_CLIENT_USERNAME", ""):
        client_email = os.environ["FAVEO_CLIENT_USERNAME"]
    if not client_email:
        pytest.skip("Could not determine the client fixture's email address")
    client_id = _user_id_by_email(admin_page, client_email)
    assert client_id, "The client fixture should exist"
    assert _agent_role_ids(admin_page, client_id) is None, "The client fixture should not be an agent before the import"

    department = _department_name(admin_page)
    asset_type = _asset_type_name(admin_page)
    suffix = _suffix()
    marker = f"qa16499-marker-{suffix}@example.com"
    rows = [
        {"asset_name": f"QA16499 managed-by {suffix}", "department": department, "asset_type": asset_type, "managed_by": client_email},
        {"asset_name": f"QA16499 marker {suffix}", "department": department, "asset_type": asset_type, "used_by": marker},
    ]
    _run_import(admin_page, rows)
    _wait_for_user(admin_page, marker)
    assert _agent_role_ids(admin_page, client_id) is None, "The asset import turned an existing client into an agent"


@pytest.mark.issue(16499)
def test_new_email_in_managed_by_creates_agent_only(admin_page: Page):
    """Automates 'New email in Managed by creates a user with only the Agent role'."""
    department = _department_name(admin_page)
    asset_type = _asset_type_name(admin_page)
    suffix = _suffix()
    new_email = f"qa16499-new-manager-{suffix}@example.com"
    assert _user_id_by_email(admin_page, new_email) is None
    rows = [
        {"asset_name": f"QA16499 new-manager {suffix}", "department": department, "asset_type": asset_type, "managed_by": new_email},
    ]
    _run_import(admin_page, rows)
    user_id = _wait_for_user(admin_page, new_email)
    roles = _agent_role_ids(admin_page, user_id)
    assert roles is not None, "A new Managed by user should be created as an agent"
    assert len(roles) == 1, f"A new Managed by user should hold only the Agent role, got {roles}"


@pytest.mark.issue(16499)
def test_asset_import_refused_without_permission(agent_page: Page):
    """Automates 'Asset importer is refused without the asset import permission'."""
    view = agent_page.request.get("/service-desk/asset-importer", headers=_headers(agent_page), max_redirects=0)
    assert view.status == 403, f"expected 403 for the importer view, got {view.status}"
    upload = agent_page.request.post(
        UPLOAD_URL,
        headers=_headers(agent_page),
        multipart={"import_file": {"name": f"qa16499_{_suffix()}.csv", "mimeType": "text/csv", "buffer": b"asset_name\nx\n"}},
    )
    assert upload.status == 403, f"expected 403 for upload, got {upload.status}"
    mapping = agent_page.request.post(MAPPING_URL, headers=_headers(agent_page), data=json.loads("{}"))
    assert mapping.status == 403, f"expected 403 for mapping, got {mapping.status}"
