import os
import re
import json
import uuid

import pytest
from playwright.sync_api import Page, expect

LOGIN_API = "/v3/api/login"
WEB_LOGIN = "/login"
SETTINGS_API = "/api/admin/recaptcha"
SAVE_SETTINGS = "/store/recaptcha"
PROFILE_API = "/v3/api/profile/info"
AGENT_INFO_API = "/v3/api/agent-info"
CAPTCHA_FIELD = "g-recaptcha-response"
LOGIN_ERROR = "Login failed, please check email/username and password you entered are correct."
EMAIL_REQUIRED = "The Email/Username field is required"


def _xsrf_headers(any_page: Page) -> dict:
    """Headers for a CSRF-protected web POST made from the given page's browser context."""
    for cookie in any_page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
            return {
                "X-XSRF-TOKEN": token,
                "X-Requested-With": "XMLHttpRequest",
                "Accept": "application/json",
            }
    pytest.skip("The session has no XSRF-TOKEN cookie, so a CSRF-protected request cannot be sent")


def _read_settings(admin_page: Page) -> dict:
    response = admin_page.request.get(SETTINGS_API)
    assert response.ok, response.text()
    return response.json()["data"]


def _save_settings(admin_page: Page, payload: dict) -> None:
    response = admin_page.request.post(SAVE_SETTINGS, data=payload, headers=_xsrf_headers(admin_page))
    assert response.ok, response.text()


@pytest.fixture
def recaptcha_settings(admin_page: Page):
    """Callable apply(status, pages, version=None); has .restore() and .original. Restores the settings afterwards."""
    admin_page.goto("/recaptcha")
    expect(admin_page.get_by_role("heading", name="reCAPTCHA")).to_be_visible()
    original = _read_settings(admin_page)
    original_pages = list(original.get("applyfor") or [])
    types = list(original.get("default_available_types") or [])
    state = {"changed": False}

    def apply(status: bool, pages: list, version: str = None) -> dict:
        current = _read_settings(admin_page)
        current_pages = set(current.get("applyfor") or [])
        already = bool(current.get("status")) == status and (version is None or current.get("type") == version)
        if already and status:
            already = set(pages) <= current_pages and (("login_page" in pages) == ("login_page" in current_pages))
        if already:
            return current
        if not current.get("default_available") or not types:
            pytest.skip("The bundled default reCAPTCHA is not available, so the test cannot switch reCAPTCHA safely")
        if version is not None and version not in types:
            pytest.skip(f"The bundled default reCAPTCHA has no {version} key")
        chosen = version or (original.get("type") if original.get("type") in types else types[0])
        _save_settings(admin_page, {"is_default": True, "status": status, "type": chosen, "apply_for": pages})
        state["changed"] = True
        saved = _read_settings(admin_page)
        assert bool(saved.get("status")) == status, json.dumps(saved)
        for needle in pages:
            assert needle in (saved.get("applyfor") or []), json.dumps(saved)
        return saved

    def restore() -> dict:
        if not state["changed"]:
            return _read_settings(admin_page)
        if original.get("is_default"):
            _save_settings(admin_page, {
                "is_default": True,
                "status": bool(original.get("status")),
                "type": original.get("type") or (types[0] if types else "v2"),
                "apply_for": original_pages,
            })
        elif original.get("googleServiceKey"):
            # Back to the admin's own keys: the secret is omitted so the stored one is kept.
            _save_settings(admin_page, {
                "is_default": False,
                "status": bool(original.get("status")),
                "type": original.get("type") or "v2",
                "google_service_key": original["googleServiceKey"],
                "apply_for": original_pages,
            })
        else:
            _save_settings(admin_page, {
                "is_default": True,
                "status": False,
                "type": types[0] if types else "v2",
                "apply_for": original_pages,
            })
        state["changed"] = False
        return _read_settings(admin_page)

    apply.restore = restore
    apply.original = original
    yield apply
    restore()


def _api_login(page: Page, body: dict):
    return page.request.post(LOGIN_API, data=body, headers={"Accept": "application/json"})


def _body(response) -> dict:
    try:
        return response.json()
    except Exception:
        return {"raw": response.text()}


def _assert_token(response) -> dict:
    payload = _body(response)
    assert response.status == 200, f"Expected 200, got {response.status}: {json.dumps(payload)}"
    assert payload.get("success") is True, json.dumps(payload)
    data = payload.get("data") or {}
    token = data.get("token")
    assert isinstance(token, str) and token, json.dumps(payload)
    return data


def _admin_credentials() -> dict:
    return {"email": os.environ["FAVEO_ADMIN_USERNAME"], "password": os.environ["FAVEO_ADMIN_PASSWORD"]}


# ---------------------------------------------------------------- existing tests

@pytest.mark.issue(16547)
def test_api_login_with_email_returns_token_when_recaptcha_on_for_login_page(page: Page, recaptcha_settings):
    """Automates: Login API returns a token for email and password when reCAPTCHA is on for Login Page."""
    recaptcha_settings(True, ["login_page"])
    response = _api_login(page, _admin_credentials())
    assert CAPTCHA_FIELD not in response.text()
    _assert_token(response)


@pytest.mark.issue(16547)
def test_api_login_with_user_name_returns_token_when_recaptcha_on_for_login_page(page: Page, recaptcha_settings):
    """Automates: Login API with user_name works when reCAPTCHA is on for Login Page."""
    recaptcha_settings(True, ["login_page"])
    response = _api_login(page, {
        "user_name": os.environ["FAVEO_AGENT_USERNAME"],
        "password": os.environ["FAVEO_AGENT_PASSWORD"],
    })
    assert CAPTCHA_FIELD not in response.text()
    _assert_token(response)


@pytest.mark.issue(16547)
def test_api_login_wrong_password_reports_credentials_error_not_captcha(page: Page, recaptcha_settings):
    """Automates: Wrong password over the login API reports a credentials error, not a captcha error."""
    recaptcha_settings(True, ["login_page"])
    response = _api_login(page, {
        "email": os.environ["FAVEO_ADMIN_USERNAME"],
        "password": "wrong-password-" + uuid.uuid4().hex[:8],
    })
    payload = _body(response)
    assert CAPTCHA_FIELD not in json.dumps(payload), json.dumps(payload)
    assert response.status != 412, json.dumps(payload)
    assert response.status == 400, json.dumps(payload)
    assert payload.get("success") is False


@pytest.mark.issue(16547)
def test_api_login_empty_email_returns_only_email_error(page: Page, recaptcha_settings):
    """Automates: Empty email over the login API returns only the email-or-username error."""
    recaptcha_settings(True, ["login_page"])
    response = _api_login(page, {"email": "", "password": os.environ["FAVEO_ADMIN_PASSWORD"]})
    payload = _body(response)
    assert response.status == 412, json.dumps(payload)
    message = payload.get("message")
    assert isinstance(message, dict), json.dumps(payload)
    assert message.get("email") == EMAIL_REQUIRED, json.dumps(payload)
    assert CAPTCHA_FIELD not in message, json.dumps(payload)


@pytest.mark.issue(16547)
def test_api_login_works_when_recaptcha_off(page: Page, recaptcha_settings):
    """Automates: Login API works when reCAPTCHA is off, or on only for other pages (status off part)."""
    recaptcha_settings(False, [])
    _assert_token(_api_login(page, _admin_credentials()))


@pytest.mark.issue(16547)
def test_api_login_works_when_recaptcha_only_on_forgot_password_page(page: Page, recaptcha_settings):
    """Automates: Login API works when reCAPTCHA is off, or on only for other pages (Forgot Password Page only)."""
    recaptcha_settings(True, ["forget_password"])
    _assert_token(_api_login(page, _admin_credentials()))


# ---------------------------------------------------------------- added tests

@pytest.mark.issue(16547)
def test_api_login_token_has_user_fields_and_opens_profile(page: Page, admin_page: Page, recaptcha_settings):
    """Automates: Login API returns a token for email and password when reCAPTCHA is on for Login Page (settings text, user fields, Bearer call to profile/info)."""
    recaptcha_settings(True, ["login_page"])
    admin_page.goto("/recaptcha")
    expect(admin_page.get_by_test_id("recaptcha-current")).to_contain_text("Currently active:")

    response = _api_login(page, _admin_credentials())
    assert CAPTCHA_FIELD not in response.text()
    data = _assert_token(response)
    for key in ("id", "first_name", "last_name", "email", "user_name"):
        assert key in data, json.dumps(data)

    profile = page.request.get(PROFILE_API, headers={
        "Authorization": "Bearer " + data["token"],
        "Accept": "application/json",
    })
    profile_body = _body(profile)
    assert profile.status == 200, json.dumps(profile_body)
    assert profile_body.get("success") is True, json.dumps(profile_body)
    assert profile_body["data"]["id"] == data["id"], json.dumps(profile_body)


@pytest.mark.issue(16547)
def test_api_login_accepts_email_or_user_name_in_either_field_and_opens_agent_info(page: Page, recaptcha_settings):
    """Automates: Login API with user_name works when reCAPTCHA is on for Login Page (email in user_name, user name in email, Bearer call to agent-info)."""
    recaptcha_settings(True, ["login_page"])
    password = os.environ["FAVEO_AGENT_PASSWORD"]
    first = _assert_token(_api_login(page, {"user_name": os.environ["FAVEO_AGENT_USERNAME"], "password": password}))

    by_email_in_user_name = _api_login(page, {"user_name": first["email"], "password": password})
    assert CAPTCHA_FIELD not in by_email_in_user_name.text()
    _assert_token(by_email_in_user_name)

    by_user_name_in_email = _api_login(page, {"email": first["user_name"], "password": password})
    assert CAPTCHA_FIELD not in by_user_name_in_email.text()
    latest = _assert_token(by_user_name_in_email)

    info = page.request.get(AGENT_INFO_API, headers={
        "Authorization": "Bearer " + latest["token"],
        "Accept": "application/json",
    })
    assert info.status == 200, info.text()
    assert first["email"] in info.text(), info.text()


@pytest.mark.issue(16547)
def test_api_login_failures_report_login_error_then_valid_login_succeeds(page: Page, recaptcha_settings):
    """Automates: Wrong password over the login API reports a credentials error, not a captcha error (message, unregistered email, valid login afterwards)."""
    recaptcha_settings(True, ["login_page"])

    wrong = _api_login(page, {"email": os.environ["FAVEO_ADMIN_USERNAME"], "password": "wrong-password-" + uuid.uuid4().hex[:8]})
    wrong_body = _body(wrong)
    assert wrong.status == 400, json.dumps(wrong_body)
    assert wrong_body.get("message") == LOGIN_ERROR, json.dumps(wrong_body)

    unknown = _api_login(page, {
        "email": f"not-registered-{uuid.uuid4().hex[:10]}@example.invalid",
        "password": "wrong-password",
    })
    unknown_body = _body(unknown)
    assert CAPTCHA_FIELD not in json.dumps(unknown_body), json.dumps(unknown_body)
    assert unknown_body.get("success") is False, json.dumps(unknown_body)
    assert unknown_body.get("message") == LOGIN_ERROR, json.dumps(unknown_body)

    _assert_token(_api_login(page, _admin_credentials()))


@pytest.mark.issue(16547)
def test_api_login_empty_password_and_empty_body_return_only_field_errors(page: Page, recaptcha_settings):
    """Automates: Empty email over the login API returns only the email-or-username error (empty password, empty body, valid login)."""
    recaptcha_settings(True, ["login_page"])

    no_password = _api_login(page, {"email": os.environ["FAVEO_ADMIN_USERNAME"], "password": ""})
    no_password_body = _body(no_password)
    assert no_password.status == 412, json.dumps(no_password_body)
    assert isinstance(no_password_body.get("message"), dict), json.dumps(no_password_body)
    assert set(no_password_body["message"].keys()) == {"password"}, json.dumps(no_password_body)

    empty = _api_login(page, {})
    empty_body = _body(empty)
    assert empty.status == 412, json.dumps(empty_body)
    assert isinstance(empty_body.get("message"), dict), json.dumps(empty_body)
    assert set(empty_body["message"].keys()) == {"email", "password"}, json.dumps(empty_body)
    assert empty_body["message"]["email"] == EMAIL_REQUIRED, json.dumps(empty_body)

    _assert_token(_api_login(page, _admin_credentials()))


@pytest.mark.issue(16547)
def test_browser_login_still_requires_recaptcha(page: Page, recaptcha_settings):
    """Automates: Browser login still requires reCAPTCHA when it is on for Login Page (widget shown, web login without token refused)."""
    recaptcha_settings(True, ["login_page"])
    page.goto("/login")
    expect(page.locator("#default-login-button")).to_be_visible()
    expect(page.locator("#cap_cha")).to_be_attached()

    response = page.request.post(WEB_LOGIN, data=_admin_credentials(), headers=_xsrf_headers(page))
    payload = _body(response)
    assert response.status == 412, json.dumps(payload)
    message = payload.get("message")
    assert isinstance(message, dict) and CAPTCHA_FIELD in message, json.dumps(payload)
    assert message[CAPTCHA_FIELD] == "The g-recaptcha-response field is required.", json.dumps(payload)


@pytest.mark.issue(16547)
def test_api_login_off_and_other_pages_with_settings_restored(page: Page, admin_page: Page, recaptcha_settings):
    """Automates: Login API works when reCAPTCHA is off, or on only for other pages (switched-off text, apply-for list, restore)."""
    recaptcha_settings(False, [])
    admin_page.goto("/recaptcha")
    expect(admin_page.get_by_test_id("recaptcha-current")).to_contain_text("reCAPTCHA is currently switched off.")
    _assert_token(_api_login(page, _admin_credentials()))

    saved = recaptcha_settings(True, ["forget_password"])
    assert "forget_password" in (saved.get("applyfor") or []), json.dumps(saved)
    assert "login_page" not in (saved.get("applyfor") or []), json.dumps(saved)
    _assert_token(_api_login(page, _admin_credentials()))

    original = recaptcha_settings.original
    restored = recaptcha_settings.restore()
    assert bool(restored.get("status")) == bool(original.get("status")), json.dumps(restored)
    assert set(restored.get("applyfor") or []) == set(original.get("applyfor") or []), json.dumps(restored)


@pytest.mark.issue(16547)
def test_api_login_with_recaptcha_v3_then_v2_on_login_page(page: Page, admin_page: Page, recaptcha_settings):
    """Automates: Login API with reCAPTCHA v3 on Login Page returns a token (v3, then back to v2)."""
    original = recaptcha_settings.original
    types = set(original.get("default_available_types") or [])
    if not original.get("default_available") or not {"v2", "v3"} <= types:
        pytest.skip("The bundled default reCAPTCHA does not offer both v2 and v3 keys")

    recaptcha_settings(True, ["login_page"], version="v3")
    admin_page.goto("/recaptcha")
    current = admin_page.get_by_test_id("recaptcha-current")
    expect(current).to_contain_text("Currently active:")
    expect(current).to_contain_text("v3")
    response = _api_login(page, _admin_credentials())
    assert CAPTCHA_FIELD not in response.text()
    _assert_token(response)

    recaptcha_settings(True, ["login_page"], version="v2")
    admin_page.goto("/recaptcha")
    expect(admin_page.get_by_test_id("recaptcha-current")).to_contain_text("v2")
    response = _api_login(page, _admin_credentials())
    assert CAPTCHA_FIELD not in response.text()
    _assert_token(response)
