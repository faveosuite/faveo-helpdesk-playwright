import os
import re
import json

import pytest
from playwright.sync_api import Page, expect


PASSKEY_WORD = re.compile(r"passkey", re.IGNORECASE)
JSON_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
ON_LOGIN_PAGE = re.compile(r"/login(\?.*)?$")


# ---------------------------------------------------------------- helpers

def _open_security(admin_page: Page) -> None:
    admin_page.goto("/security")
    expect(admin_page.get_by_role("heading", name="Security", exact=True)).to_be_visible()
    expect(admin_page.get_by_role("button", name="Save")).to_be_visible()


def _passkey_switch(admin_page: Page):
    # Switch.vue renders <input type="checkbox" name="{setting}"> inside label.toggle-switch
    switch = admin_page.locator("input[type='checkbox'][name*='passkey' i]")
    expect(switch).to_have_count(1)
    return switch


def _toggle(switch) -> None:
    # the checkbox sits under the slider; the wrapping label is what a user clicks
    switch.locator("xpath=..").click()


def _save_security(admin_page: Page) -> None:
    admin_page.get_by_role("button", name="Save").click()
    expect(admin_page.get_by_text("Security settings saved successfully")).to_be_visible()


def _api_security(page: Page) -> dict:
    response = page.request.get("/api/security", headers=JSON_HEADERS)
    expect(response).to_be_ok()
    return response.json()["data"]


def _api_passkey_setting(admin_page: Page) -> bool:
    data = _api_security(admin_page)
    keys = [key for key in data if "passkey" in key.lower()]
    assert keys, f"GET api/security returns no passkey setting: {list(data)}"
    return bool(data[keys[0]])


def _set_restriction(admin_page: Page, on: bool) -> bool:
    """Puts the passkey restriction in the wanted state; returns the state it had before."""
    _open_security(admin_page)
    switch = _passkey_switch(admin_page)
    was_on = switch.is_checked()
    if was_on != on:
        _toggle(switch)
        expect(switch).to_be_checked(checked=on)
        _save_security(admin_page)
    return was_on


def _add_virtual_authenticator(page: Page):
    cdp = page.context.new_cdp_session(page)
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


def _password_login(page: Page, username: str, password: str) -> None:
    page.goto("/login")
    page.locator("#login_form_user_name").fill(username)
    page.locator("#login_form_password").fill(password)
    page.locator("#default-login-button").click()
    expect(page).not_to_have_url(ON_LOGIN_PAGE)


def _finish_with_password_if_asked(page: Page, success_text: str, password: str) -> None:
    success = page.get_by_text(success_text)
    validate = page.get_by_role("button", name="Validate")
    expect(success.or_(validate)).to_be_visible()
    if validate.is_visible():
        page.get_by_label("Confirm password").fill(password)
        validate.click()
    expect(success).to_be_visible()


def _passkeys(page: Page) -> list:
    response = page.request.get("/api/passkeys", headers=JSON_HEADERS)
    expect(response).to_be_ok()
    return response.json()["data"]["passkeys"]


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16595)
def test_security_settings_offer_a_passkey_control(admin_page: Page):
    """Automates TC1: the admin Security settings page offers an option to turn off passkeys
    (or the passkey prompt) for Microsoft Entra ID / SAML users. Fails until that option exists."""
    api = admin_page.request.get("/api/security", headers=JSON_HEADERS)
    expect(api).to_be_ok()

    admin_page.goto("/security")
    expect(admin_page.get_by_role("button", name=re.compile(r"save", re.IGNORECASE)).first).to_be_visible()
    expect(admin_page.get_by_text(PASSKEY_WORD).first).to_be_visible()

    body = json.dumps(api.json()).lower()
    assert "passkey" in body, "GET api/security returns no passkey setting"


@pytest.mark.issue(16595)
def test_admin_can_switch_passkey_restriction_on_and_off(admin_page: Page):
    """Automates TC1 in full: switch the passkey option on, Save, see the success message,
    reload and find it still on (page and GET api/security), then switch it off and verify the same."""
    _open_security(admin_page)
    switch = _passkey_switch(admin_page)
    original = switch.is_checked()
    try:
        if original:
            _toggle(switch)
            _save_security(admin_page)
            admin_page.reload()
            switch = _passkey_switch(admin_page)
            expect(switch).not_to_be_checked()

        _toggle(switch)
        expect(switch).to_be_checked()
        _save_security(admin_page)
        admin_page.reload()
        switch = _passkey_switch(admin_page)
        expect(switch).to_be_checked()
        assert _api_passkey_setting(admin_page) is True

        _toggle(switch)
        expect(switch).not_to_be_checked()
        _save_security(admin_page)
        admin_page.reload()
        switch = _passkey_switch(admin_page)
        expect(switch).not_to_be_checked()
        assert _api_passkey_setting(admin_page) is False
    finally:
        _set_restriction(admin_page, original)


@pytest.mark.issue(16595)
def test_profile_still_shows_passkey_section_for_local_agent(agent_page: Page):
    """Automates TC5 (regression): a local agent still sees the Passkeys block with
    'Create passkey' under Login Method in My Profile."""
    agent_page.goto("/profile")
    section = agent_page.locator("#passkey-settings")
    expect(section).to_be_visible()
    expect(section.get_by_role("heading", name="Passkeys")).to_be_visible()
    expect(agent_page.locator("#create-passkey-button")).to_be_visible()
    expect(agent_page.locator("#create-passkey-button")).to_contain_text("Create passkey")


@pytest.mark.issue(16595)
def test_local_agent_creates_signs_in_with_and_removes_passkey_when_restriction_on(admin_page: Page, page: Page):
    """Automates TC5 steps 2-4: with the Entra ID / SAML passkey restriction on, a local agent can still
    create a passkey (virtual authenticator), sign in with 'Sign in with passkey' and remove it.
    Needs Chromium and a secure origin (https or localhost)."""
    username = os.environ["FAVEO_AGENT_USERNAME"]
    password = os.environ["FAVEO_AGENT_PASSWORD"]
    original = _set_restriction(admin_page, True)
    try:
        _add_virtual_authenticator(page)
        _password_login(page, username, password)
        assert _passkeys(page) == [], "precondition: the agent must start without passkeys"

        page.goto("/profile")
        create = page.locator("#create-passkey-button")
        expect(create).to_be_enabled()
        create.click()
        _finish_with_password_if_asked(page, "Passkey created successfully.", password)
        created = _passkeys(page)
        assert len(created) == 1
        passkey_id = created[0]["id"]

        # sign out by dropping the session, then sign in with the passkey
        page.context.clear_cookies()
        page.goto("/login")
        signed_out = page.request.get("/api/passkeys/prompt-status", headers=JSON_HEADERS)
        assert signed_out.status == 401
        page.locator("#login_form_user_name").fill(username)
        page.locator("#passkey-login-button").click()
        expect(page).not_to_have_url(ON_LOGIN_PAGE)
        used = [p for p in _passkeys(page) if p["id"] == passkey_id]
        assert used and used[0]["last_used_at"], "last_used_at was not filled in by the passkey sign-in"

        page.goto("/profile")
        section = page.locator("#passkey-settings")
        section.get_by_role("button", name="Remove").click()
        _finish_with_password_if_asked(page, "Passkey removed successfully.", password)
        expect(section.get_by_text("No passkeys added yet.")).to_be_visible()
        assert _passkeys(page) == []
    finally:
        _set_restriction(admin_page, original)


@pytest.mark.issue(16595)
def test_agent_without_security_permission_cannot_read_or_change_setting(admin_page: Page, agent_page: Page):
    """Automates TC8 steps 1-3: an agent without manage_security_admin_panel is refused GET api/security
    (403), does not get the Security settings form at /security, and the admin's values are unchanged."""
    before = _api_security(admin_page)

    denied = agent_page.request.get("/api/security", headers=JSON_HEADERS)
    assert denied.status == 403, f"expected 403, got {denied.status}"

    agent_page.goto("/security")
    agent_page.wait_for_load_state("networkidle")
    expect(agent_page.locator("input[name='is_2fa_enforced']")).to_have_count(0)
    expect(agent_page.locator("input[type='checkbox'][name*='passkey' i]")).to_have_count(0)

    after = _api_security(admin_page)
    assert after == before


@pytest.mark.issue(16595)
def test_prompt_status_endpoint_answers_for_signed_in_agent(agent_page: Page):
    """Automates TC6 (regression): GET api/passkeys/prompt-status still answers with a
    boolean should_prompt for a signed-in user."""
    response = agent_page.request.get("/api/passkeys/prompt-status")
    expect(response).to_be_ok()
    payload = response.json()
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    assert isinstance(data.get("should_prompt"), bool), f"unexpected body: {payload}"
