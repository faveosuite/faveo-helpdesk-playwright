import uuid

import pytest
from playwright.sync_api import Page, expect


def _enable_virtual_authenticator(page: Page):
    """Give the browser a software passkey authenticator (Chromium only)."""
    try:
        cdp = page.context.new_cdp_session(page)
    except Exception:
        pytest.skip("A virtual passkey authenticator needs Chromium")
    cdp.send("WebAuthn.enable")
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
        "protocol": "ctap2",
        "transport": "internal",
        "hasResidentKey": True,
        "hasUserVerification": True,
        "isUserVerified": True,
        "automaticPresenceSimulation": True,
    }})
    return cdp


def _passkeys(page: Page):
    resp = page.request.get("/api/passkeys")
    assert resp.ok, resp.text()
    return resp.json()["data"]["passkeys"]


def _open_login_method_tab(page: Page):
    page.goto("/profile")
    page.get_by_role("tab", name="Login Method").click()
    panel = page.locator("#profile_panel_login_method")
    expect(panel).to_be_visible()
    return panel


@pytest.mark.issue(16573)
def test_password_user_manages_passkey_without_extra_prompt_after_login(agent_page: Page):
    """Automates 'Faveo-password user: Confirm password dialog unchanged' (step 1, plus rename and remove
    within the hour after a password login): no 'Confirm password' dialog appears."""
    _enable_virtual_authenticator(agent_page)
    panel = _open_login_method_tab(agent_page)

    if agent_page.get_by_text("Passkeys are not available in this browser").count() > 0:
        pytest.skip("Passkeys need a secure context (https or localhost)")

    before_ids = {p["id"] for p in _passkeys(agent_page)}
    confirm_heading = agent_page.get_by_role("heading", name="Confirm password")

    create_button = agent_page.locator("#create-passkey-button")
    expect(create_button).to_be_enabled()
    with agent_page.expect_response(lambda r: "/api/passkeys/register" in r.url) as reg_info:
        create_button.click()
    assert reg_info.value.ok, reg_info.value.text()
    expect(confirm_heading).to_have_count(0)

    new_ids = [p["id"] for p in _passkeys(agent_page) if p["id"] not in before_ids]
    assert len(new_ids) == 1
    new_id = new_ids[0]

    new_name = f"qa-16573-{uuid.uuid4().hex[:8]}"
    try:
        # newest passkey is listed first
        panel.get_by_role("button", name="Rename").first.click()
        name_field = agent_page.get_by_label("Passkey name")
        expect(name_field).to_be_visible()
        name_field.fill(new_name)
        agent_page.get_by_role("button", name="Rename", exact=True).last.click()
        expect(panel.get_by_text(new_name)).to_be_visible()
        expect(confirm_heading).to_have_count(0)
        renamed = [p for p in _passkeys(agent_page) if p["id"] == new_id]
        assert renamed and renamed[0]["name"] == new_name
    finally:
        row = panel.locator("div.mb-2").filter(has_text=new_name)
        if row.count() == 0:
            row = panel.locator("div.mb-2").first
        row.get_by_role("button", name="Remove").click()

    expect(panel.get_by_text(new_name)).to_have_count(0)
    expect(confirm_heading).to_have_count(0)
    assert new_id not in {p["id"] for p in _passkeys(agent_page)}


@pytest.mark.issue(16573)
def test_visitor_cannot_list_passkeys(page: Page):
    """Supports the passkey cases: a visitor who is not signed in gets no passkey data from GET api/passkeys."""
    resp = page.request.get("/api/passkeys", max_redirects=0)
    assert resp.status != 200 or resp.json().get("success") is not True
