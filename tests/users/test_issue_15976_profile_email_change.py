import os
import uuid

import pytest
from playwright.sync_api import Page, expect


# Sends a form through the app's own axios instance, which already carries the session and CSRF token.
SEND_FORM_JS = """
async ({url, data}) => {
  const fd = new FormData();
  for (const [k, v] of Object.entries(data)) { fd.append(k, v); }
  try {
    const res = await window.axios.post(url, fd);
    return {status: res.status, body: res.data};
  } catch (e) {
    return {status: e.response ? e.response.status : 0, body: e.response ? e.response.data : String(e)};
  }
}
"""

# The profile form's input that currently holds a given value (the email field shows the user's email).
INPUT_STATE_JS = """
(v) => {
  const el = Array.from(document.querySelectorAll('input')).find(i => i.value === v);
  return el ? {found: true, disabled: el.disabled || el.readOnly} : {found: false, disabled: false};
}
"""

HAS_INPUT_WITH_VALUE_JS = "(v) => Array.from(document.querySelectorAll('input')).some(i => i.value === v)"


def _current_user(page: Page) -> dict:
    resp = page.request.get("/api/get-auth-info")
    expect(resp).to_be_ok()
    return resp.json()["data"]["user_data"]


def _wait_for_axios(page: Page) -> None:
    page.wait_for_function("() => typeof window.axios !== 'undefined'")


def _open_client_profile(client_page: Page) -> None:
    client_page.goto("/client-profile")
    expect(client_page.get_by_role("button", name="Submit").first).to_be_visible()
    _wait_for_axios(client_page)


def _client_update(client_page: Page, user_id, user: dict, **overrides) -> dict:
    payload = {
        "first_name": user.get("first_name") or "QA",
        "last_name": user.get("last_name") or "QA",
        "email": user["email"],
        "panel": "client",
    }
    payload.update(overrides)
    return client_page.evaluate(SEND_FORM_JS, {"url": f"/user/update/api/{user_id}", "data": payload})


def _restore_email(client_page: Page, before: dict) -> None:
    if _current_user(client_page)["email"] != before["email"]:
        _client_update(client_page, before["id"], before)


@pytest.mark.issue(15976)
def test_client_cannot_change_own_email_through_profile_update(client_page: Page):
    """Automates: Client cannot change their own email by editing the My Profile save request."""
    _open_client_profile(client_page)
    before = _current_user(client_page)
    original_email = before["email"]

    # Step 1: the email field on My Profile is shown but cannot be edited
    client_page.wait_for_function(HAS_INPUT_WITH_VALUE_JS, arg=original_email)
    field = client_page.evaluate(INPUT_STATE_JS, original_email)
    assert field["found"] and field["disabled"], "The email field on My Profile should be disabled"

    planted_email = f"qa-takeover-{uuid.uuid4().hex[:10]}@example.com"
    result = _client_update(client_page, before["id"], before, email=planted_email)
    after = _current_user(client_page)
    try:
        assert "Updated Successfully" not in str(result["body"]), f"The email change was accepted: {result}"
        assert after["email"] == original_email, (
            f"The client's email was changed to {after['email']} without any confirmation"
        )
    finally:
        _restore_email(client_page, before)


@pytest.mark.issue(15976)
def test_old_profile_endpoint_refuses_email_change(client_page: Page):
    """Automates: The old profile endpoint PATCH api/profile/edit does not accept an email change."""
    _open_client_profile(client_page)
    before = _current_user(client_page)
    planted_email = f"qa-old-endpoint-{uuid.uuid4().hex[:10]}@example.com"

    # the current mobile and country code are sent back so this endpoint does not clear them
    data = {"_method": "PATCH", "first_name": before.get("first_name") or "QA", "email": planted_email}
    if before.get("last_name"):
        data["last_name"] = before["last_name"]
    if before.get("mobile"):
        data["mobile"] = before["mobile"]
    if before.get("country_code"):
        data["country_code"] = before["country_code"]
    if before.get("iso"):
        data["iso"] = before["iso"]

    result = client_page.evaluate(SEND_FORM_JS, {"url": "/api/profile/edit", "data": data})
    after = _current_user(client_page)
    try:
        assert "Profile updated successfully." not in str(result["body"]), f"The email change was accepted: {result}"
        assert after["email"] == before["email"]
        assert after.get("mobile") == before.get("mobile")
    finally:
        _restore_email(client_page, before)


@pytest.mark.issue(15976)
def test_client_cannot_update_another_users_profile(client_page: Page, agent_page: Page):
    """Automates: Client cannot edit another user's profile through user/update/api.

    The other user is the signed-in agent, because the test repository provides one client account only.
    """
    _open_client_profile(client_page)
    other = _current_user(agent_page)
    client = _current_user(client_page)
    assert other["id"] != client["id"]

    planted_email = f"qa-idor-{uuid.uuid4().hex[:10]}@example.com"
    result = _client_update(client_page, other["id"], other, email=planted_email)

    assert "Permission denied. You don't have permission to perform this action" in str(result["body"]), result
    # the other user, still signed in, keeps their address
    assert _current_user(agent_page)["email"] == other["email"]


@pytest.mark.issue(15976)
def test_client_email_boundary_values_do_not_change_the_address(client_page: Page, agent_page: Page):
    """Automates: Email values at the boundary: same address in a different case, empty email."""
    _open_client_profile(client_page)
    before = _current_user(client_page)
    original_email = before["email"]
    taken_email = _current_user(agent_page)["email"]

    try:
        # same address in upper case: the account keeps the same address
        _client_update(client_page, before["id"], before, email=original_email.upper())
        assert _current_user(client_page)["email"].lower() == original_email.lower()
        _restore_email(client_page, before)

        # empty email: the address must not be cleared
        _client_update(client_page, before["id"], before, email="")
        assert _current_user(client_page)["email"] == original_email, "An empty email cleared the client's address"

        # another user's address: refused
        result = _client_update(client_page, before["id"], before, email=taken_email)
        assert "Updated Successfully" not in str(result["body"]), result
        assert _current_user(client_page)["email"] == original_email
    finally:
        _restore_email(client_page, before)


@pytest.mark.issue(15976)
def test_client_profile_still_saves_name(client_page: Page):
    """Automates: Client can still update their name on My Profile (the save request without an email change)."""
    _open_client_profile(client_page)
    before = _current_user(client_page)
    original_last = before.get("last_name") or "QA"
    new_last = f"QA-{uuid.uuid4().hex[:6]}"
    try:
        result = _client_update(client_page, before["id"], before, last_name=new_last)
        assert result["status"] == 200, result

        # reload: the form shows the new last name and the email is unchanged
        client_page.reload()
        expect(client_page.get_by_role("button", name="Submit").first).to_be_visible()
        client_page.wait_for_function(HAS_INPUT_WITH_VALUE_JS, arg=new_last)
        after = _current_user(client_page)
        assert after["last_name"] == new_last
        assert after["email"] == before["email"]
    finally:
        _client_update(client_page, before["id"], before, last_name=original_last)
    assert _current_user(client_page).get("last_name") == original_last


@pytest.mark.issue(15976)
def test_client_profile_submit_shows_success(client_page: Page):
    """Automates: Client can still update their name on My Profile (clicking Submit on the page)."""
    _open_client_profile(client_page)
    before = _current_user(client_page)
    client_page.wait_for_function(HAS_INPUT_WITH_VALUE_JS, arg=before["email"])

    client_page.get_by_role("button", name="Submit").first.click()

    expect(client_page.get_by_text("Updated Successfully")).to_be_visible()
    assert _current_user(client_page)["email"] == before["email"]


@pytest.mark.issue(15976)
def test_forgot_password_and_login_do_not_reveal_accounts(page: Page, client_page: Page):
    """Automates: Forgot password gives the same answer for known and unknown emails (TDL-012). Timing stays manual."""
    known_email = _current_user(client_page)["email"]
    unknown_email = f"qa-nobody-{uuid.uuid4().hex[:10]}@example.com"

    page.goto("/password/email")
    _wait_for_axios(page)

    known_reset = page.evaluate(SEND_FORM_JS, {"url": "/api/password/email", "data": {"email": known_email}})
    unknown_reset = page.evaluate(SEND_FORM_JS, {"url": "/api/password/email", "data": {"email": unknown_email}})
    assert known_reset["status"] == unknown_reset["status"], (known_reset, unknown_reset)
    assert known_reset["body"] == unknown_reset["body"], (known_reset, unknown_reset)

    known_login = page.evaluate(
        SEND_FORM_JS,
        {"url": "/login", "data": {"email": os.environ["FAVEO_CLIENT_USERNAME"], "user_name": os.environ["FAVEO_CLIENT_USERNAME"], "password": "wrong-password-qa"}},
    )
    unknown_login = page.evaluate(
        SEND_FORM_JS,
        {"url": "/login", "data": {"email": unknown_email, "user_name": unknown_email, "password": "wrong-password-qa"}},
    )
    assert known_login["status"] == unknown_login["status"], (known_login, unknown_login)
    assert str(known_login["body"]) == str(unknown_login["body"]), (known_login, unknown_login)


@pytest.mark.issue(15976)
def test_agent_profile_refuses_email_change(agent_page: Page):
    """Automates: Agent profile still refuses an email change (regression)."""
    agent_page.goto("/panel/profile")
    _wait_for_axios(agent_page)

    before = _current_user(agent_page)
    planted_email = f"qa-agent-{uuid.uuid4().hex[:10]}@example.com"
    result = agent_page.evaluate(
        SEND_FORM_JS,
        {"url": "/agent-profile", "data": {"_method": "PATCH", "first_name": before.get("first_name") or "QA", "email": planted_email}},
    )

    assert "Updating the email address is not allowed" in str(result["body"]), result
    after = _current_user(agent_page)
    assert after["email"] == before["email"]
