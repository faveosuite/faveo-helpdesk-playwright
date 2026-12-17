import os
import re

import pytest
from playwright.sync_api import Page, expect

# POST /verify/password is the endpoint behind the 'Confirm password' dialog
# (PasswordConfirmModal.vue). Google2FAController@verifyPassword returns
# successResponse('password_verified') or errorResponse('Incorrect Password').
# While the bug exists, an LDAP-imported account gets the exception text
# 'Attempt to read property "adAttribute" on null' instead.
#
# To reproduce issue 16570, run this file with the agent/client fixtures signed in
# as Active Directory-imported accounts (FAVEO_AGENT_* / FAVEO_CLIENT_* set to
# those AD accounts). An LDAP sign-in does not mark the password as confirmed,
# so 'Create passkey' always opens the 'Confirm password' dialog for them. A
# Faveo-local sign-in does mark it, so for local accounts the dialog-specific
# tests skip, saying why, and the rest act as regression checks.

VERIFY_URL = "/verify/password"
CRASH_TEXT = "adAttribute"
REGISTER_PATH = "/api/passkeys/register"
OPTIONS_PATH = "/api/passkeys/registration-options"


# ---------------------------------------------------------------- helpers

def _xsrf_headers(page: Page) -> dict:
    """Laravel's X-XSRF-TOKEN header, taken from the signed-in session cookie.
    The page must already have loaded a Faveo page."""
    token = None
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = cookie["value"]
            break
    assert token, "XSRF-TOKEN cookie not found for the signed-in session"
    decoded = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), token)
    return {
        "X-XSRF-TOKEN": decoded,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json",
    }


def _verify(page: Page, password):
    page.goto("/profile")
    response = page.request.post(VERIFY_URL, headers=_xsrf_headers(page), data={"password": password})
    try:
        body = response.json()
    except Exception:
        body = {"message": response.text()}
    return response, body


def _passkeys(page: Page) -> list:
    response = page.request.get("/api/passkeys", headers={"Accept": "application/json"})
    assert response.ok, f"GET /api/passkeys failed: {response.status}"
    return response.json()["data"]["passkeys"]


def _delete_new_passkeys(page: Page, before_ids: set) -> None:
    """Put the account back as it was: remove passkeys this test created."""
    for passkey in _passkeys(page):
        if passkey["id"] not in before_ids:
            page.request.delete(f"/api/passkeys/{passkey['id']}", headers=_xsrf_headers(page))


def _add_virtual_authenticator(page: Page):
    browser = page.context.browser
    if browser is None or browser.browser_type.name != "chromium":
        pytest.skip("A virtual WebAuthn authenticator needs Chromium (CDP)")
    cdp = page.context.new_cdp_session(page)
    cdp.send("WebAuthn.enable")
    result = cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
        "protocol": "ctap2",
        "transport": "internal",
        "hasResidentKey": True,
        "hasUserVerification": True,
        "isUserVerified": True,
        "automaticPresenceSimulation": True,
    }})
    return cdp, result["authenticatorId"]


def _remove_virtual_authenticator(cdp, authenticator_id) -> None:
    cdp.send("WebAuthn.removeVirtualAuthenticator", {"authenticatorId": authenticator_id})


def _is_options(r):
    return OPTIONS_PATH in r.url and r.request.method == "POST"


def _is_register(r):
    return REGISTER_PATH in r.url and r.request.method == "POST"


def _is_verify(r):
    return r.url.split("?")[0].endswith(VERIFY_URL) and r.request.method == "POST"


def _create_passkey(page: Page, trigger, password: str):
    """Click a 'Create passkey' button. If the server asks for the password,
    confirm it in the 'Confirm password' dialog. Returns (asked, register_response)."""
    asked = False
    with page.expect_response(_is_register, timeout=30000) as register_info:
        with page.expect_response(_is_options) as options_info:
            trigger.click()
        options = options_info.value
        if not options.ok:
            assert "password_confirmation_required" in options.text(), options.text()
            asked = True
            expect(page.get_by_role("heading", name="Confirm password")).to_be_visible()
            expect(page.get_by_text("To continue, first verify it's you")).to_be_visible()
            page.locator('input[name="password"]:visible').fill(password)
            with page.expect_response(_is_verify) as verify_info:
                page.get_by_role("button", name="Validate").click()
            verify_text = verify_info.value.text()
            assert CRASH_TEXT not in verify_text, f"LDAP listener crashed: {verify_text}"
            assert verify_info.value.ok, verify_text
            assert verify_info.value.json()["message"] == "password_verified"
            expect(page.get_by_text(CRASH_TEXT)).to_have_count(0)
    return asked, register_info.value


def _open_agent_login_method(page: Page):
    page.goto("/profile")
    page.locator("#profile_tab_login_method").click()
    panel = page.locator("#profile_panel_login_method")
    expect(panel).to_be_visible()
    return panel


# ---------------------------------------------------------------- API checks

@pytest.mark.issue(16570)
def test_correct_password_is_verified(agent_page: Page):
    """Automates the 'confirm password with the account's real password' step of
    test cases 1 and 6: the correct password must be verified, including for an
    AD-imported account."""
    response, body = _verify(agent_page, os.environ["FAVEO_AGENT_PASSWORD"])
    message = str(body.get("message", ""))
    assert CRASH_TEXT not in message, f"LDAP listener crashed: {message}"
    assert response.ok, f"verify/password failed: {response.status} {message}"
    assert message == "password_verified"


@pytest.mark.issue(16570)
@pytest.mark.parametrize("bad_password", ["wrong-password", "wrong-password-" + "x" * 200])
def test_wrong_password_fails_cleanly(agent_page: Page, bad_password):
    """Automates test case 3 (API part): a wrong password is rejected with
    'Incorrect Password', never with exception text."""
    response, body = _verify(agent_page, bad_password)
    message = str(body.get("message", ""))
    assert not response.ok
    assert CRASH_TEXT not in message, f"LDAP listener crashed: {message}"
    assert message == "Incorrect Password"


@pytest.mark.issue(16570)
def test_empty_password_is_rejected_without_exception(agent_page: Page):
    """Automates the empty-input boundary of test case 3 at API level: an empty
    password is not accepted and does not leak an exception message."""
    response, body = _verify(agent_page, "")
    message = str(body.get("message", ""))
    assert not response.ok
    assert CRASH_TEXT not in message
    assert message != "password_verified"


@pytest.mark.issue(16570)
def test_login_method_tab_offers_create_passkey(agent_page: Page):
    """Automates step 2 of test cases 1 and 6: the Login Method tab on the
    profile shows the Passkeys block with its Create passkey button."""
    panel = _open_agent_login_method(agent_page)
    expect(panel.get_by_text("Login Method", exact=True)).to_be_visible()
    expect(panel.locator("#passkey-settings")).to_be_visible()
    expect(panel.get_by_text("Passkeys", exact=True)).to_be_visible()
    expect(agent_page.locator("#create-passkey-button")).to_be_visible()
    expect(agent_page.locator("#create-passkey-button")).to_contain_text("Create passkey")


# ---------------------------------------------------------------- browser flows

@pytest.mark.issue(16570)
def test_ldap_user_confirms_password_and_creates_passkey(agent_page: Page):
    """Automates test case 1: Profile > Login Method > Create passkey >
    Confirm password (AD password) > Validate > passkey registered, success
    alert shown and the badge goes from 'N added' to 'N+1 added'."""
    cdp, auth_id = _add_virtual_authenticator(agent_page)
    panel = _open_agent_login_method(agent_page)
    before = _passkeys(agent_page)
    before_ids = {p["id"] for p in before}
    settings = panel.locator("#passkey-settings")
    expect(settings.get_by_text(f"{len(before)} added", exact=True)).to_be_visible()
    try:
        asked, register = _create_passkey(
            agent_page, agent_page.locator("#create-passkey-button"), os.environ["FAVEO_AGENT_PASSWORD"])
        assert register.ok, register.text()
        assert register.json()["message"] == "Passkey created successfully."
        expect(agent_page.get_by_text("Passkey created successfully.")).to_be_visible()
        expect(settings.get_by_text(f"{len(before) + 1} added", exact=True)).to_be_visible()
        assert len(_passkeys(agent_page)) == len(before) + 1
        if not asked:
            pytest.skip("Password was already confirmed in this session (Faveo-local sign-in); "
                        "the 'Confirm password' step of case 1 was not exercised")
    finally:
        _delete_new_passkeys(agent_page, before_ids)
        _remove_virtual_authenticator(cdp, auth_id)


@pytest.mark.issue(16570)
def test_passkey_prompt_enrollment_after_login(agent_page: Page):
    """Automates test case 2: the 'Set up a passkey' prompt that a sign-in
    raises (sessionStorage 'showPasskeyPrompt') > Create passkey > Confirm
    password > Validate > passkey registered and the prompt closes."""
    agent_page.goto("/profile")
    status = agent_page.request.get("/api/passkeys/prompt-status", headers={"Accept": "application/json"})
    assert status.ok
    if not status.json()["data"]["should_prompt"]:
        pytest.skip("The prompt is not offered to this account (already has a passkey or dismissed it)")
    before_ids = {p["id"] for p in _passkeys(agent_page)}
    cdp, auth_id = _add_virtual_authenticator(agent_page)
    try:
        agent_page.evaluate("() => sessionStorage.setItem('showPasskeyPrompt', '1')")
        agent_page.reload()
        prompt_title = agent_page.get_by_role("heading", name="Set up a passkey")
        expect(prompt_title).to_be_visible()
        expect(agent_page.locator("#passkey-prompt-not-interested")).to_contain_text("Not interested")
        asked, register = _create_passkey(
            agent_page, agent_page.locator("#passkey-prompt-create"), os.environ["FAVEO_AGENT_PASSWORD"])
        assert register.ok, register.text()
        assert register.json()["message"] == "Passkey created successfully."
        expect(prompt_title).to_be_hidden()
        panel = _open_agent_login_method(agent_page)
        expect(panel.locator("#passkey-settings").get_by_text(f"{len(before_ids) + 1} added", exact=True)).to_be_visible()
        if not asked:
            pytest.skip("Password was already confirmed in this session; the 'Confirm password' step was not exercised")
    finally:
        _delete_new_passkeys(agent_page, before_ids)
        _remove_virtual_authenticator(cdp, auth_id)


@pytest.mark.issue(16570)
def test_confirm_dialog_rejects_empty_and_wrong_password(agent_page: Page):
    """Automates test case 3 in the browser: Validate stays disabled for an
    empty or blank password, 'wrong-password' shows 'Incorrect Password' (never
    exception text) and creates nothing, and the correct password afterwards
    is accepted."""
    cdp, auth_id = _add_virtual_authenticator(agent_page)
    panel = _open_agent_login_method(agent_page)
    before = _passkeys(agent_page)
    before_ids = {p["id"] for p in before}
    settings = panel.locator("#passkey-settings")
    try:
        with agent_page.expect_response(_is_options) as options_info:
            agent_page.locator("#create-passkey-button").click()
        if options_info.value.ok:
            agent_page.wait_for_response(_is_register)
            pytest.skip("Password was already confirmed in this session (Faveo-local sign-in); "
                        "the 'Confirm password' dialog was not shown")
        expect(agent_page.get_by_role("heading", name="Confirm password")).to_be_visible()
        field = agent_page.locator('input[name="password"]:visible')
        validate = agent_page.get_by_role("button", name="Validate")
        expect(validate).to_be_disabled()
        field.fill("   ")
        expect(validate).to_be_disabled()

        field.fill("wrong-password")
        with agent_page.expect_response(_is_verify) as wrong_info:
            validate.click()
        wrong_text = wrong_info.value.text()
        assert CRASH_TEXT not in wrong_text, f"LDAP listener crashed: {wrong_text}"
        assert not wrong_info.value.ok
        assert wrong_info.value.json()["message"] == "Incorrect Password"
        expect(agent_page.get_by_text("Incorrect Password", exact=True)).to_be_visible()
        expect(agent_page.get_by_text(CRASH_TEXT)).to_have_count(0)
        expect(settings.get_by_text(f"{len(before)} added", exact=True)).to_be_visible()
        assert len(_passkeys(agent_page)) == len(before)

        field.fill(os.environ["FAVEO_AGENT_PASSWORD"])
        with agent_page.expect_response(_is_register, timeout=30000) as register_info:
            with agent_page.expect_response(_is_verify) as right_info:
                validate.click()
            assert right_info.value.ok, right_info.value.text()
        assert register_info.value.ok, register_info.value.text()
        expect(settings.get_by_text(f"{len(before) + 1} added", exact=True)).to_be_visible()
    finally:
        _delete_new_passkeys(agent_page, before_ids)
        _remove_virtual_authenticator(cdp, auth_id)


@pytest.mark.issue(16570)
def test_passkey_create_and_remove_regression(agent_page: Page):
    """Automates test case 6 (regression for the surrounding feature): create a
    passkey from Login Method (confirming the password if asked), see it listed,
    then remove it with 'Remove' and see it gone."""
    cdp, auth_id = _add_virtual_authenticator(agent_page)
    panel = _open_agent_login_method(agent_page)
    before = _passkeys(agent_page)
    before_ids = {p["id"] for p in before}
    settings = panel.locator("#passkey-settings")
    try:
        _, register = _create_passkey(
            agent_page, agent_page.locator("#create-passkey-button"), os.environ["FAVEO_AGENT_PASSWORD"])
        assert register.ok, register.text()
        expect(settings.get_by_text(f"{len(before) + 1} added", exact=True)).to_be_visible()

        # /api/passkeys lists newest first and the list renders in that order,
        # so the first 'Remove' button belongs to the passkey just created.
        with agent_page.expect_response(lambda r: "/api/passkeys/" in r.url and r.request.method == "DELETE") as delete_info:
            settings.get_by_role("button", name="Remove").first.click()
        assert delete_info.value.ok, delete_info.value.text()
        expect(agent_page.get_by_text("Passkey removed successfully.")).to_be_visible()
        expect(settings.get_by_text(f"{len(before)} added", exact=True)).to_be_visible()
        assert {p["id"] for p in _passkeys(agent_page)} == before_ids
    finally:
        _delete_new_passkeys(agent_page, before_ids)
        _remove_virtual_authenticator(cdp, auth_id)


@pytest.mark.issue(16570)
def test_client_creates_passkey_from_client_profile(client_page: Page):
    """Automates test case 7: client panel > My Profile > Login Method >
    Create passkey > Confirm password > Validate, with no 'adAttribute' error,
    and the passkey is registered."""
    cdp, auth_id = _add_virtual_authenticator(client_page)
    client_page.goto("/client-profile")
    client_page.get_by_role("tab", name="Login Method").click()
    settings = client_page.locator("#passkey-settings")
    expect(settings).to_be_visible()
    expect(client_page.locator("#create-passkey-button")).to_contain_text("Create passkey")
    before = _passkeys(client_page)
    before_ids = {p["id"] for p in before}
    try:
        asked, register = _create_passkey(
            client_page, client_page.locator("#create-passkey-button"), os.environ["FAVEO_CLIENT_PASSWORD"])
        assert register.ok, register.text()
        assert register.json()["message"] == "Passkey created successfully."
        expect(settings.get_by_text(f"{len(before) + 1} added", exact=True)).to_be_visible()
        if not asked:
            pytest.skip("Password was already confirmed in this session (Faveo-local sign-in); "
                        "the 'Confirm password' step was not exercised")
    finally:
        _delete_new_passkeys(client_page, before_ids)
        _remove_virtual_authenticator(cdp, auth_id)
