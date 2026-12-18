import os
import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

V3_LOGIN = "/v3/api/login"
V3_LOGOUT = "/v3/api/logout"
V3_VALIDATE = "/v3/2fa/loginValidate"
V3_AUTH_INFO = "/v3/api/get-auth-info"
STATUS = "/api/login-security/status"
JSON_HEADERS = {"Accept": "application/json"}
USER_FIELDS = ("id", "first_name", "last_name", "email", "user_name")
LOGIN_ERROR = "Login failed, please check email/username and password you entered are correct."


# ---------------------------------------------------------------------------
# TOTP (RFC 6238) in plain Python: SHA-1, HMAC and base32 written out because
# only a fixed set of modules may be imported.
# ---------------------------------------------------------------------------

def _rotl(x: int, n: int) -> int:
    return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def _sha1(data: bytes) -> bytes:
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    ml = len(data) * 8
    data = data + b"\x80"
    data += b"\x00" * ((56 - len(data) % 64) % 64)
    data += ml.to_bytes(8, "big")
    for start in range(0, len(data), 64):
        w = [int.from_bytes(data[start + i * 4:start + i * 4 + 4], "big") for i in range(16)]
        for i in range(16, 80):
            w.append(_rotl(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1))
        a, b, c, d, e = h
        for i in range(80):
            if i < 20:
                f, k = (b & c) | ((~b) & d), 0x5A827999
            elif i < 40:
                f, k = b ^ c ^ d, 0x6ED9EBA1
            elif i < 60:
                f, k = (b & c) | (b & d) | (c & d), 0x8F1BBCDC
            else:
                f, k = b ^ c ^ d, 0xCA62C1D6
            temp = (_rotl(a, 5) + f + e + k + w[i]) & 0xFFFFFFFF
            e, d, c, b, a = d, c, _rotl(b, 30), a, temp
        h = [(x + y) & 0xFFFFFFFF for x, y in zip(h, [a, b, c, d, e])]
    return b"".join(x.to_bytes(4, "big") for x in h)


def _hmac_sha1(key: bytes, msg: bytes) -> bytes:
    if len(key) > 64:
        key = _sha1(key)
    key = key.ljust(64, b"\x00")
    inner = _sha1(bytes(b ^ 0x36 for b in key) + msg)
    return _sha1(bytes(b ^ 0x5C for b in key) + inner)


def _b32decode(secret: str) -> bytes:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
    bits, value, out = 0, 0, bytearray()
    for ch in secret.strip().replace("=", "").upper():
        value = (value << 5) | alphabet.index(ch)
        bits += 5
        if bits >= 8:
            bits -= 8
            out.append((value >> bits) & 0xFF)
    return bytes(out)


def _totp(secret: str, step_offset: int = 0) -> str:
    counter = int(time.time()) // 30 + step_offset
    digest = _hmac_sha1(_b32decode(secret), counter.to_bytes(8, "big"))
    offset = digest[19] & 0x0F
    code = (int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 1000000
    return str(code).zfill(6)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _two_factor_status(signed_in_page: Page) -> dict:
    resp = signed_in_page.request.get(STATUS, headers=JSON_HEADERS)
    expect(resp).to_be_ok()
    return resp.json().get("data", {})


def _post_in_page(signed_in_page: Page, path: str, payload: dict) -> dict:
    """POSTs from inside the signed-in page with the app's XSRF cookie, as the interface's axios calls do."""
    return signed_in_page.evaluate(
        """async ([path, payload]) => {
            const m = document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]*)/);
            const r = await fetch(path, {
                method: 'POST', credentials: 'same-origin',
                headers: {'Content-Type': 'application/json', 'Accept': 'application/json',
                          'X-Requested-With': 'XMLHttpRequest',
                          'X-XSRF-TOKEN': m ? decodeURIComponent(m[1]) : ''},
                body: JSON.stringify(payload)
            });
            const text = await r.text();
            let body = null;
            try { body = JSON.parse(text); } catch (e) { body = {raw: text}; }
            return {status: r.status, body: body};
        }""",
        [path, payload],
    )


def _set_email_otp(signed_in_page: Page, enabled: bool) -> dict:
    return _post_in_page(signed_in_page, "/api/toggle-email-otp", {"require-email-otp": 1 if enabled else 0})


def _open_two_step_tab(signed_in_page: Page):
    signed_in_page.goto("/profile")
    signed_in_page.get_by_role("tab", name="Setup 2 Step Verification").click()


def _ensure_two_factor_via_email_code(agent_page: Page) -> bool:
    """Turns on the 'Email verification code' method if no 2FA method is on. True when this test switched it on."""
    if _two_factor_status(agent_page).get("has_any_login_2fa_enabled"):
        return False
    _open_two_step_tab(agent_page)
    turn_on = agent_page.locator("#email_otp_turn_on")
    if turn_on.count() == 0 or turn_on.is_disabled():
        pytest.skip("No 2FA method can be turned on for the agent (no sending mailbox or no email).")
    turn_on.click()
    expect(agent_page.locator("#email_otp_turn_off")).to_be_visible()
    assert _two_factor_status(agent_page).get("has_any_login_2fa_enabled") is True
    return True


def _v3_login(page: Page, username: str, password: str):
    return page.request.post(V3_LOGIN, form={"email": username, "password": password}, headers=JSON_HEADERS)


def _revoke(page: Page, token):
    if token:
        page.request.post(V3_LOGOUT, headers={"Authorization": f"Bearer {token}", **JSON_HEADERS})


def _data_of(resp) -> dict:
    try:
        body = resp.json()
    except Exception:
        return {}
    data = body.get("data") if isinstance(body, dict) else None
    return data if isinstance(data, dict) else {}


def _assert_challenge_without_token(page: Page, resp) -> str:
    expect(resp).to_be_ok()
    body = resp.json()
    data = _data_of(resp)
    token = data.get("token")
    try:
        assert body.get("success") is True, f"Login did not succeed: {body}"
        assert token is None, "v3 login issued an access token although the user has 2FA enabled"
        for field in USER_FIELDS:
            assert field not in data, f"v3 login returned user field '{field}' before the second factor"
        assert data.get("redirect_url") == "verify-2fa", f"Expected redirect_url verify-2fa, got: {data}"
        challenge_id = (data.get("PPAuth") or {}).get("challenge_id")
        assert challenge_id, f"No PPAuth.challenge_id in response: {data}"
        return challenge_id
    finally:
        _revoke(page, token)


def _auth_info_user(page: Page, token=None):
    headers = dict(JSON_HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = page.request.get(V3_AUTH_INFO, headers=headers)
    return resp, _data_of(resp).get("user_data")


@pytest.fixture
def admin_authenticator_secret(admin_page: Page):
    """Sets up the Authenticator app for the admin (password check, 2fa/enable, 2fa/setupValidate), yields the
    secret, and turns it off again afterwards through 2fa/disable."""
    admin_page.goto("/profile")
    status = _two_factor_status(admin_page)
    if (status.get("methods") or {}).get("authenticator"):
        pytest.skip("The admin already has an authenticator app; its secret is not known to the test.")
    verified = _post_in_page(admin_page, "/verify/password", {"password": os.environ["FAVEO_ADMIN_PASSWORD"]})
    if not (verified["body"] or {}).get("success"):
        pytest.skip(f"Password confirmation for authenticator setup failed: {verified}")
    enabled = _post_in_page(admin_page, "/2fa/enable", {})
    secret = ((enabled["body"] or {}).get("data") or {}).get("secret")
    if not secret:
        pytest.skip(f"Authenticator setup is not available for the admin: {enabled}")
    try:
        validated = _post_in_page(admin_page, "/2fa/setupValidate", {"totp": _totp(secret)})
        assert (validated["body"] or {}).get("success") is True, f"Authenticator setup was not accepted: {validated}"
        status = _two_factor_status(admin_page)
        assert status.get("has_any_login_2fa_enabled") is True
        assert (status.get("methods") or {}).get("authenticator") is True
        yield secret
    finally:
        _post_in_page(admin_page, "/2fa/disable", {})


# ---------------------------------------------------------------------------
# tests kept from the first version
# ---------------------------------------------------------------------------

@pytest.mark.issue(16447)
def test_v3_login_for_agent_with_2fa_returns_challenge_not_token(agent_page: Page, page: Page):
    """Automates: 'v3 API login for a user whose only 2FA method is the email verification code returns the
    challenge and no token' (and the authenticator case when the agent already has an authenticator set up)."""
    switched_on = _ensure_two_factor_via_email_code(agent_page)
    try:
        resp = _v3_login(page, os.environ["FAVEO_AGENT_USERNAME"], os.environ["FAVEO_AGENT_PASSWORD"])
        _assert_challenge_without_token(page, resp)
    finally:
        if switched_on:
            _set_email_otp(agent_page, False)


@pytest.mark.issue(16447)
def test_v3_login_twice_gives_two_distinct_challenges(agent_page: Page, page: Page):
    """Automates: 'v3 API login for a user with 2FA ... returns the 2FA challenge and no token' - repeated, each
    login must create its own challenge and neither may carry a token."""
    switched_on = _ensure_two_factor_via_email_code(agent_page)
    try:
        user = os.environ["FAVEO_AGENT_USERNAME"]
        password = os.environ["FAVEO_AGENT_PASSWORD"]
        first = _assert_challenge_without_token(page, _v3_login(page, user, password))
        second = _assert_challenge_without_token(page, _v3_login(page, user, password))
        assert first != second
    finally:
        if switched_on:
            _set_email_otp(agent_page, False)


@pytest.mark.issue(16447)
def test_v3_login_for_client_with_2fa_returns_challenge_not_token(client_page: Page, page: Page):
    """Automates: 'v3 API login for a client with 2FA enabled returns the challenge and no token'."""
    if not _two_factor_status(client_page).get("has_any_login_2fa_enabled"):
        pytest.skip("The client account has no 2FA method enabled on this instance.")
    resp = _v3_login(page, os.environ["FAVEO_CLIENT_USERNAME"], os.environ["FAVEO_CLIENT_PASSWORD"])
    _assert_challenge_without_token(page, resp)


@pytest.mark.issue(16447)
def test_v3_login_with_wrong_password_gives_no_token(page: Page):
    """Automates: 'v3 API login with a wrong password returns an error and no token'."""
    resp = _v3_login(page, os.environ["FAVEO_AGENT_USERNAME"], "wrong-password-" + uuid.uuid4().hex[:8])
    body = resp.json()
    data = body.get("data") or {}
    token = data.get("token") if isinstance(data, dict) else None
    try:
        assert body.get("success") is not True
        assert token is None
        assert not (isinstance(data, dict) and data.get("PPAuth"))
    finally:
        _revoke(page, token)


# ---------------------------------------------------------------------------
# tests added for the reviewer's list
# ---------------------------------------------------------------------------

@pytest.mark.issue(16447)
def test_v3_login_with_authenticator_returns_challenge_and_no_session(admin_page: Page, page: Page,
                                                                       admin_authenticator_secret):
    """Automates: 'v3 API login for a user with an authenticator app set up returns the 2FA challenge and no token'
    (run with the admin account so the authenticator can be removed afterwards)."""
    resp = _v3_login(page, os.environ["FAVEO_ADMIN_USERNAME"], os.environ["FAVEO_ADMIN_PASSWORD"])
    _assert_challenge_without_token(page, resp)

    info_resp, user_data = _auth_info_user(page)
    assert info_resp.status == 401 or not user_data, (
        f"get-auth-info without a token returned a signed-in user after v3 login: {user_data}")


@pytest.mark.issue(16447)
def test_v3_login_email_code_only_card_on_and_challenge(agent_page: Page, page: Page):
    """Automates: 'v3 API login for a user whose only 2FA method is the email verification code returns the
    challenge and no token' - checks the card and the status even when the email code was already on."""
    status = _two_factor_status(agent_page)
    methods = status.get("methods") or {}
    if methods.get("authenticator") or methods.get("mobile_approval") or methods.get("sms"):
        pytest.skip("The agent has another 2FA method, so the email code cannot be the only one.")
    switched_on = _ensure_two_factor_via_email_code(agent_page)
    try:
        _open_two_step_tab(agent_page)
        turn_off = agent_page.locator("#email_otp_turn_off")
        expect(turn_off).to_be_visible()
        expect(turn_off).to_contain_text("TURN OFF")
        status = _two_factor_status(agent_page)
        assert (status.get("methods") or {}).get("email") is True
        assert status.get("has_any_login_2fa_enabled") is True

        resp = _v3_login(page, os.environ["FAVEO_AGENT_USERNAME"], os.environ["FAVEO_AGENT_PASSWORD"])
        _assert_challenge_without_token(page, resp)
    finally:
        if switched_on:
            _set_email_otp(agent_page, False)


@pytest.mark.issue(16447)
def test_v3_complete_challenge_with_correct_code_issues_token(admin_page: Page, page: Page,
                                                              admin_authenticator_secret):
    """Automates: 'Completing the 2FA challenge from v3 login with a correct code issues the token'."""
    login = _v3_login(page, os.environ["FAVEO_ADMIN_USERNAME"], os.environ["FAVEO_ADMIN_PASSWORD"])
    challenge_id = _assert_challenge_without_token(page, login)

    resp = page.request.post(
        V3_VALIDATE,
        form={"PPAuth[challenge_id]": challenge_id, "totp": _totp(admin_authenticator_secret, 1)},
        headers=JSON_HEADERS,
    )
    expect(resp).to_be_ok()
    data = _data_of(resp)
    token = data.get("token")
    try:
        assert resp.json().get("success") is True, f"Correct code was not accepted: {resp.text()}"
        assert token, f"No token after a correct second factor: {data}"
        for field in USER_FIELDS:
            assert field in data, f"Missing '{field}' after completing the challenge"

        info_resp, user_data = _auth_info_user(page, token)
        expect(info_resp).to_be_ok()
        assert user_data, "get-auth-info with the issued token returned no user"
        assert str(user_data.get("id")) == str(data.get("id"))
    finally:
        _revoke(page, token)


@pytest.mark.issue(16447)
def test_v3_verify_with_wrong_or_missing_code_gives_no_token(admin_page: Page, page: Page,
                                                             admin_authenticator_secret):
    """Automates: 'Wrong or missing second-factor code on v3 verify gives no token'."""
    login = _v3_login(page, os.environ["FAVEO_ADMIN_USERNAME"], os.environ["FAVEO_ADMIN_PASSWORD"])
    challenge_id = _assert_challenge_without_token(page, login)

    real_codes = {_totp(admin_authenticator_secret, s) for s in (-1, 0, 1)}
    if "000000" in real_codes:
        pytest.skip("000000 happens to be a valid code right now.")

    wrong = page.request.post(V3_VALIDATE, form={"PPAuth[challenge_id]": challenge_id, "totp": "000000"},
                              headers=JSON_HEADERS)
    wrong_data = _data_of(wrong)
    try:
        assert wrong.status >= 400 or wrong.json().get("success") is False, f"Wrong code accepted: {wrong.text()}"
        assert not wrong_data.get("token")
    finally:
        _revoke(page, wrong_data.get("token"))

    empty = page.request.post(V3_VALIDATE, form={"PPAuth[challenge_id]": challenge_id, "totp": ""},
                              headers=JSON_HEADERS)
    empty_data = _data_of(empty)
    try:
        assert empty.status >= 400, f"Empty code was not rejected: {empty.status} {empty.text()}"
        assert "totp" in empty.text()
        assert not empty_data.get("token")
    finally:
        _revoke(page, empty_data.get("token"))


@pytest.mark.issue(16447)
def test_v3_login_wrong_and_empty_password(page: Page):
    """Automates: 'v3 API login with a wrong password returns an error and no token' - login error message and the
    empty-password validation error."""
    wrong = _v3_login(page, os.environ["FAVEO_AGENT_USERNAME"], "wrong-password-" + uuid.uuid4().hex[:8])
    wrong_body = wrong.json()
    wrong_data = _data_of(wrong)
    try:
        assert wrong_body.get("success") is not True
        assert wrong_body.get("message") == LOGIN_ERROR, f"Unexpected message: {wrong_body}"
        assert not wrong_data.get("token")
        assert not wrong_data.get("PPAuth")
    finally:
        _revoke(page, wrong_data.get("token"))

    empty = _v3_login(page, os.environ["FAVEO_AGENT_USERNAME"], "")
    empty_data = _data_of(empty)
    try:
        assert empty.status >= 400, f"Empty password was not rejected: {empty.status} {empty.text()}"
        assert "password" in empty.text().lower()
        assert not empty_data.get("token")
    finally:
        _revoke(page, empty_data.get("token"))


@pytest.mark.issue(16447)
def test_v3_login_without_2fa_still_returns_token(agent_page: Page, page: Page):
    """Automates: 'Regression: v3 API login for a user without any 2FA still returns the token'."""
    status = _two_factor_status(agent_page)
    methods = status.get("methods") or {}
    if methods.get("authenticator") or methods.get("sms") or methods.get("mobile_approval"):
        pytest.skip("The agent has a 2FA method other than the email code that the test cannot switch off.")
    agent_page.goto("/profile")
    email_was_required = bool(agent_page.request.get("/api/get-email-otp-status", headers=JSON_HEADERS)
                              .json().get("data", {}).get("email_otp_required"))
    token = None
    try:
        if email_was_required:
            _set_email_otp(agent_page, False)
        if _two_factor_status(agent_page).get("has_any_login_2fa_enabled"):
            pytest.skip("2FA cannot be switched off for the agent on this instance (enforced).")

        resp = _v3_login(page, os.environ["FAVEO_AGENT_USERNAME"], os.environ["FAVEO_AGENT_PASSWORD"])
        expect(resp).to_be_ok()
        data = _data_of(resp)
        token = data.get("token")
        assert resp.json().get("success") is True
        assert token, f"No token for a user without 2FA: {data}"
        for field in USER_FIELDS:
            assert field in data
        assert "redirect_url" not in data

        info_resp, user_data = _auth_info_user(page, token)
        expect(info_resp).to_be_ok()
        assert user_data and str(user_data.get("id")) == str(data.get("id"))
    finally:
        _revoke(page, token)
        if email_was_required:
            _set_email_otp(agent_page, True)


@pytest.mark.issue(16447)
def test_browser_login_with_authenticator_goes_to_verification(admin_page: Page, page: Page,
                                                               admin_authenticator_secret):
    """Automates: 'Regression: browser login for a 2FA user still goes to the verification screen' (admin account;
    the wrong code is tried before the right one on the same challenge)."""
    page.goto("/auth/login")
    page.locator("#login_form_user_name").fill(os.environ["FAVEO_ADMIN_USERNAME"])
    page.locator("#login_form_password").fill(os.environ["FAVEO_ADMIN_PASSWORD"])
    page.locator("#default-login-button").click()
    expect(page).to_have_url(re.compile(r"verify-2fa"))

    method = page.locator("#two_factor_method_authenticator")
    if method.count() > 0 and method.is_visible():
        method.click()
    code_input = page.locator("input#two_factor_code, #two_factor_code input").first
    expect(code_input).to_be_visible()

    real_codes = {_totp(admin_authenticator_secret, s) for s in (-1, 0, 1)}
    if "000000" not in real_codes:
        code_input.fill("000000")
        page.locator("#two_factor_verify_button").click()
        expect(page).to_have_url(re.compile(r"verify-2fa"))
        expect(code_input).to_be_visible()

    code_input.fill(_totp(admin_authenticator_secret, 1))
    page.locator("#two_factor_verify_button").click()
    expect(page).not_to_have_url(re.compile(r"verify-2fa|auth/login"), timeout=15000)
