import json
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

# Asset import (ServiceDesk) must not replace the roles of users who already exist
# when their email is used in the Used by / Managed by columns (issue 16499).

IMPORT_TIMEOUT_S = 240
_STATE = {}


def _xsrf_headers(page: Page) -> dict:
    page.goto("/admin/service-desk/asset-importer/settings")
    token = ""
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = cookie["value"].replace("%3D", "=").replace("%2F", "/").replace("%2B", "+")
    assert token, "XSRF-TOKEN cookie not found for the signed-in admin"
    return {"X-XSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}


def _walk(obj):
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _walk(value)


def _get_json(page: Page, url: str, headers: dict, params=None):
    response = page.request.get(url, headers=headers, params=params or {})
    assert response.ok, f"GET {url} failed: {response.status} {response.text()[:300]}"
    return response.json()


def _post_json(page: Page, url: str, headers: dict, data: dict):
    response = page.request.post(url, headers=headers, data=data)
    assert response.ok, f"POST {url} failed: {response.status} {response.text()[:300]}"
    return response.json()


def _create_contact(page: Page, headers: dict, email: str) -> int:
    _post_json(page, "/user/create/api", headers, {
        "first_name": "QA16499",
        "last_name": email.split("@")[0],
        "email": email,
        "user_name": email,
        "panel": "agent",
    })
    return _find_user_id(page, headers, email)


def _find_user_id(page: Page, headers: dict, email: str):
    body = _get_json(page, "/api/admin/get-users-list", headers, {"search-query": email, "limit": 50})
    for item in _walk(body):
        if str(item.get("email", "")).lower() == email.lower() and "id" in item:
            return int(item["id"])
    return None


def _roles(page: Page, headers: dict) -> list:
    body = _get_json(page, "/api/manage-roles", headers, {"limit": 200, "admin_access": 1})
    return [d for d in _walk(body) if "id" in d and "type" in d and "name" in d]


def _agent_role_keys(page: Page, headers: dict, user_id: int):
    response = page.request.get(f"/api/admin/agent/{user_id}", headers=headers)
    if not response.ok:
        return None
    body = response.json()
    agent = (body.get("data") or {}).get("agent") if isinstance(body, dict) else None
    if not agent:
        return None
    return sorted(str(r.get("id")) for r in agent.get("roles", []))


def _first_name(page: Page, headers: dict, url: str) -> str:
    body = _get_json(page, url, headers)
    for item in _walk(body.get("data", body)):
        if item.get("name") and "id" in item:
            return str(item["name"])
    pytest.skip(f"No record with a name returned by {url}")


def _run_import_once(admin_page: Page) -> dict:
    if _STATE:
        return _STATE
    headers = _xsrf_headers(admin_page)
    suffix = uuid.uuid4().hex[:10]

    roles = _roles(admin_page, headers)
    agent_role = next((r for r in roles if r.get("key") == "agent"), None)
    extra_role = next((r for r in roles if r.get("type") == "agent" and r.get("key") not in ("agent", "super_admin")), None)
    if not agent_role or not extra_role:
        pytest.skip("Need the Agent role and one more agent-type role on this instance")

    manager_email = f"qa16499-mgr-{suffix}@example.com"
    user_email = f"qa16499-usedby-{suffix}@example.com"
    client_email = f"qa16499-client-{suffix}@example.com"
    sentinel_email = f"qa16499-sentinel-{suffix}@example.com"

    manager_id = _create_contact(admin_page, headers, manager_email)
    used_by_id = _create_contact(admin_page, headers, user_email)
    client_id = _create_contact(admin_page, headers, client_email)
    assert manager_id and used_by_id and client_id, "Test users could not be created"

    for uid, role_ids in ((manager_id, [agent_role["id"], extra_role["id"]]), (used_by_id, [agent_role["id"]])):
        _post_json(admin_page, f"/associate-roles/user/{uid}", headers, {"role_ids": role_ids})

    manager_before = _agent_role_keys(admin_page, headers, manager_id)
    used_by_before = _agent_role_keys(admin_page, headers, used_by_id)
    assert manager_before and len(manager_before) == 2, f"Setup failed, manager roles: {manager_before}"
    assert used_by_before, "Setup failed, Used by account is not an agent"
    assert _agent_role_keys(admin_page, headers, client_id) is None, "Setup failed, client is already an agent"

    department = _first_name(admin_page, headers, "/api/admin/departments-list")
    asset_type = _first_name(admin_page, headers, "/service-desk/api/dependency/asset_types?meta=true")

    rows = [
        [f"QA16499 managed {suffix}", department, asset_type, "", manager_email],
        [f"QA16499 usedby {suffix}", department, asset_type, user_email, ""],
        [f"QA16499 client {suffix}", department, asset_type, "", client_email],
        [f"QA16499 sentinel {suffix}", department, asset_type, "", sentinel_email],
    ]
    lines = ["name,department,asset_type,used_by,managed_by"]
    lines += [",".join('"' + c.replace('"', '""') + '"' for c in row) for row in rows]
    csv_bytes = ("\n".join(lines) + "\n").encode("utf-8")

    upload = admin_page.request.post(
        "/service-desk/asset-upload-csv",
        headers=headers,
        multipart={"import_file": {"name": f"qa16499-{suffix}.csv", "mimeType": "text/csv", "buffer": csv_bytes}},
    )
    assert upload.ok, f"Upload failed: {upload.status} {upload.text()[:300]}"
    import_id = upload.json()["data"]["import_id"]

    details = _get_json(admin_page, f"/service-desk/get-asset-mapping-details/{import_id}", headers)["data"]
    mapping = {"name": "name", "department_id": "department", "asset_type_id": "asset_type",
               "used_by_id": "used_by", "managed_by_id": "managed_by"}
    attributes = []
    for column in details["columns_to_import"]:
        column = dict(column)
        if column.get("name") in mapping:
            column["mapped_to"] = mapping[column["name"]]
        attributes.append(column)
    _post_json(admin_page, "/service-desk/post-asset-mapping", headers, {
        "mapped_system_attributes": attributes,
        "import_id": import_id,
        "update_existing": False,
        "should_handle_date": bool(details.get("handle_date_field", True)),
    })

    # The last row creates a brand-new agent; once it exists, the earlier rows have been processed.
    deadline = time.monotonic() + IMPORT_TIMEOUT_S
    while _find_user_id(admin_page, headers, sentinel_email) is None:
        assert time.monotonic() < deadline, "Asset import did not finish in time (is the queue worker running?)"
        admin_page.wait_for_timeout(3000)

    _STATE.update({
        "headers": headers,
        "manager": (manager_id, manager_before),
        "used_by": (used_by_id, used_by_before),
        "client": client_id,
    })
    return _STATE


@pytest.mark.issue(16499)
def test_managed_by_existing_agent_keeps_all_roles(admin_page: Page):
    """Automates: Existing agent with an extra role keeps all roles when listed in Managed by."""
    state = _run_import_once(admin_page)
    manager_id, before = state["manager"]
    after = _agent_role_keys(admin_page, state["headers"], manager_id)
    assert after == before, f"Managed by import changed roles from {before} to {after}"


@pytest.mark.issue(16499)
def test_used_by_existing_agent_stays_agent(admin_page: Page):
    """Automates: Existing agent listed in Used by is not turned into a user."""
    state = _run_import_once(admin_page)
    used_by_id, before = state["used_by"]
    after = _agent_role_keys(admin_page, state["headers"], used_by_id)
    assert after == before, f"Used by import changed agent roles from {before} to {after}"


@pytest.mark.issue(16499)
def test_managed_by_client_not_promoted_to_agent(admin_page: Page):
    """Automates: Client listed in Managed by is not promoted to Agent."""
    state = _run_import_once(admin_page)
    after = _agent_role_keys(admin_page, state["headers"], state["client"])
    assert after is None, f"Client became an agent with roles {after}"


@pytest.mark.issue(16499)
def test_asset_import_upload_screen_still_loads(admin_page: Page):
    """Automates the surrounding check: the Asset Import upload screen still renders."""
    admin_page.goto("/admin/service-desk/asset-importer/settings")
    expect(admin_page.get_by_text("Upload Spreadsheet")).to_be_visible()
    expect(admin_page.get_by_text("Import file")).to_be_visible()
    expect(admin_page.locator("#import_file")).to_be_attached()
    expect(admin_page.locator("#upload-btn")).to_be_visible()
