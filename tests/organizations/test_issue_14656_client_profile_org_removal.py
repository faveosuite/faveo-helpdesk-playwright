import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect


def _unquote(value):
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


def _xsrf_headers(page: Page):
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            return {"X-XSRF-TOKEN": _unquote(cookie["value"]), "Accept": "application/json"}
    return {"Accept": "application/json"}


def _client_user(client_page: Page):
    client_page.goto("/client-profile")
    resp = client_page.request.get("/api/get-auth-info")
    assert resp.ok, resp.text()
    user = resp.json()["data"]["user_data"]
    assert user and user.get("id"), "client is not signed in"
    return user


def _create_org_with_member(admin_page: Page, client_id):
    admin_page.goto("/organizations")
    name = f"QA Org 14656 {uuid.uuid4().hex[:8]}"
    resp = admin_page.request.post(
        "/organisation/create/api",
        form={"organisation_name": name, "user_id": str(client_id)},
        headers=_xsrf_headers(admin_page),
    )
    assert resp.ok, resp.text()
    org_id = resp.json()["data"]["id"]
    return org_id, name


def _linked_orgs_text(admin_page: Page, client_id):
    resp = admin_page.request.get(f"/api/user/get_organization_with_department/{client_id}")
    assert resp.ok, resp.text()
    return resp.text()


def _delete_org(admin_page: Page, org_id):
    admin_page.request.delete(f"/org/delete/{org_id}", headers=_xsrf_headers(admin_page))


@pytest.mark.issue(14656)
def test_client_profile_save_without_organisation_detaches_it(admin_page: Page, client_page: Page):
    """Automates: Client removes their organisation on the profile page and it is removed server-side (API check)."""
    user = _client_user(client_page)
    org_id, org_name = _create_org_with_member(admin_page, user["id"])
    try:
        assert org_name in _linked_orgs_text(admin_page, user["id"])

        # Same request the client profile form sends once the Organisation tag is removed:
        # panel=client and no organisation key.
        resp = client_page.request.post(
            f"/user/update/api/{user['id']}",
            multipart={
                "panel": "client",
                "first_name": user.get("first_name") or "QA",
                "last_name": user.get("last_name") or "Client",
                "email": user.get("email") or "",
            },
            headers=_xsrf_headers(client_page),
        )
        assert resp.ok, resp.text()
        assert "Updated Successfully" in resp.text()

        assert org_name not in _linked_orgs_text(admin_page, user["id"]), (
            "organisation is still linked after the client removed it from their profile"
        )
    finally:
        _delete_org(admin_page, org_id)


@pytest.mark.issue(14656)
def test_agent_edit_page_does_not_show_org_removed_by_client(admin_page: Page, client_page: Page):
    """Automates: Agent contact edit page no longer shows an organisation the client removed."""
    user = _client_user(client_page)
    org_id, org_name = _create_org_with_member(admin_page, user["id"])
    try:
        resp = client_page.request.post(
            f"/user/update/api/{user['id']}",
            multipart={
                "panel": "client",
                "first_name": user.get("first_name") or "QA",
                "last_name": user.get("last_name") or "Client",
                "email": user.get("email") or "",
            },
            headers=_xsrf_headers(client_page),
        )
        assert resp.ok, resp.text()

        admin_page.goto(f"/user/{user['id']}/edit")
        expect(admin_page.get_by_text(re.compile(r"Requester properties", re.I)).first).to_be_visible()
        expect(admin_page.get_by_text(org_name)).to_have_count(0)
    finally:
        _delete_org(admin_page, org_id)


@pytest.mark.issue(14656)
def test_agent_can_still_remove_contact_organisation(admin_page: Page, client_page: Page):
    """Automates: Agent removing a contact's organisation still works (regression)."""
    user = _client_user(client_page)
    org_id, org_name = _create_org_with_member(admin_page, user["id"])
    try:
        assert org_name in _linked_orgs_text(admin_page, user["id"])
        resp = admin_page.request.delete(
            f"/api/remove-user-org/{user['id']}/{org_id}", headers=_xsrf_headers(admin_page)
        )
        assert resp.ok, resp.text()
        assert org_name not in _linked_orgs_text(admin_page, user["id"])
    finally:
        _delete_org(admin_page, org_id)


@pytest.mark.issue(14656)
def test_client_cannot_update_another_contact(admin_page: Page, client_page: Page):
    """Automates: A client cannot change another contact's organisation through the update API (step 1)."""
    user = _client_user(client_page)
    admin_page.goto("/organizations")
    admin_info = admin_page.request.get("/api/get-auth-info").json()["data"]["user_data"]
    other_id = admin_info["id"]
    assert other_id != user["id"]
    resp = client_page.request.post(
        f"/user/update/api/{other_id}",
        multipart={"panel": "client", "first_name": "QA", "last_name": "Other"},
        headers=_xsrf_headers(client_page),
    )
    assert "Updated Successfully" not in resp.text()
