"""Issue 16547: v3 login API rejected with 'g-recaptcha-response field is required'
when reCAPTCHA is enabled for the Login Page.

The reCAPTCHA settings are changed through the same endpoints the
Admin Panel > Settings > reCAPTCHA page uses (GET api/admin/recaptcha,
POST store/recaptcha) and are restored after each test.
"""
import json
import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

JSON_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}
CAPTCHA_KEY = "g-recaptcha-response"


def _agent_credentials():
    return os.environ["FAVEO_AGENT_USERNAME"], os.environ["FAVEO_AGENT_PASSWORD"]


def _percent_decode(value):
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


def _web_headers(pg):
    """Headers for a web (session) request, carrying Laravel's XSRF token."""
    headers = {**JSON_HEADERS, "X-Requested-With": "XMLHttpRequest"}
    for cookie in pg.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = _percent_decode(cookie["value"])
    return headers


def _data(response):
    body = response.json()
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        return body["data"]
    return body if isinstance(body, dict) else {}


def _get_recaptcha(admin):
    resp = admin.request.get("/api/admin/recaptcha", headers=JSON_HEADERS)
    expect(resp).to_be_ok()
    return _data(resp)


def _save_recaptcha(admin, payload):
    resp = admin.request.post("/store/recaptcha", data=payload, headers=_web_headers(admin))
    expect(resp).to_be_ok()


def _has_own_keys(settings):
    return (not settings.get("is_default")) and bool(settings.get("googleServiceKey")) and bool(settings.get("hasSecretKey"))


def _restore(admin, orig):
    status = "1" if orig.get("status") else "0"
    apply_for = list(orig.get("applyfor") or [])
    if orig.get("is_default"):
        payload = {"is_default": True, "status": status, "type": orig.get("type") or "v3", "apply_for": apply_for}
    elif _has_own_keys(orig):
        # no google_secret_key: the stored (or parked) secret is kept by the backend
        payload = {"is_default": False, "status": status, "type": orig.get("type") or "v2",
                   "google_service_key": orig["googleServiceKey"], "apply_for": apply_for}
    else:
        types = orig.get("default_available_types") or ["v3"]
        payload = {"is_default": True, "status": "0", "type": types[0], "apply_for": apply_for}
    _save_recaptcha(admin, payload)


@pytest.fixture
def recaptcha_settings(admin_page: Page):
    """Returns a function that sets reCAPTCHA status/apply-for; restores the original afterwards."""
    admin_page.goto("/recaptcha")
    expect(admin_page.get_by_role("heading", name="reCAPTCHA", exact=True)).to_be_visible()
    orig = _get_recaptcha(admin_page)
    state = {"changed": False}

    def apply(status_on, apply_for):
        status = "1" if status_on else "0"
        if _has_own_keys(orig):
            payload = {"is_default": False, "status": status, "type": orig.get("type") or "v2",
                       "google_service_key": orig["googleServiceKey"], "apply_for": apply_for}
        elif orig.get("default_available"):
            types = orig.get("default_available_types") or ["v3"]
            type_ = orig.get("type") if orig.get("type") in types else types[0]
            payload = {"is_default": True, "status": status, "type": type_, "apply_for": apply_for}
        else:
            pytest.skip("No reCAPTCHA keys available on this installation; configure Advanced keys first")
        _save_recaptcha(admin_page, payload)
        state["changed"] = True

        now = _get_recaptcha(admin_page)
        assert bool(now.get("status")) == status_on
        assert sorted(now.get("applyfor") or []) == sorted(apply_for)

        admin_page.goto("/recaptcha")
        banner = "Currently active:" if status_on else "reCAPTCHA is currently switched off."
        expect(admin_page.get_by_text(banner)).to_be_visible()

    yield apply

    if state["changed"]:
        _restore(admin_page, orig)


def _api_login(visitor, payload):
    return visitor.request.post("/v3/api/login", data=payload, headers=JSON_HEADERS)


def _api_logout(visitor, token):
    visitor.request.post("/v3/api/logout", headers={**JSON_HEADERS, "Authorization": f"Bearer {token}"})


def _assert_token_login(visitor, resp):
    body_text = resp.text()
    assert CAPTCHA_KEY not in body_text, f"login API demanded a captcha: {body_text}"
    expect(resp).to_be_ok()
    data = _data(resp)
    token = data.get("token")
    assert token, f"no token in login response: {body_text}"
    _api_logout(visitor, token)


@pytest.mark.issue(16547)
def test_api_login_with_email_returns_token_when_login_captcha_on(recaptcha_settings, page: Page):
    """Automates: Login API returns a token for email and password when reCAPTCHA is on for Login Page."""
    recaptcha_settings(True, ["login_page"])
    user, password = _agent_credentials()
    resp = _api_login(page, {"email": user, "password": password})
    _assert_token_login(page, resp)


@pytest.mark.issue(16547)
def test_api_login_with_user_name_returns_token_when_login_captcha_on(recaptcha_settings, page: Page):
    """Automates: Login API with user_name works when reCAPTCHA is on for Login Page."""
    recaptcha_settings(True, ["login_page"])
    user, password = _agent_credentials()
    resp = _api_login(page, {"user_name": user, "password": password})
    _assert_token_login(page, resp)


@pytest.mark.issue(16547)
def test_api_login_wrong_password_reports_credentials_not_captcha(recaptcha_settings, page: Page):
    """Automates: Wrong password over the login API reports a credentials error, not a captcha error."""
    recaptcha_settings(True, ["login_page"])
    user, _ = _agent_credentials()
    resp = _api_login(page, {"email": user, "password": f"wrong-password-{uuid.uuid4().hex[:8]}"})
    expect(resp).not_to_be_ok()
    body = resp.json()
    assert CAPTCHA_KEY not in json.dumps(body), f"captcha error instead of credentials error: {body}"
    assert not _data(resp).get("token")


@pytest.mark.issue(16547)
def test_api_login_empty_email_returns_only_email_error(recaptcha_settings, page: Page):
    """Automates: Empty email over the login API returns only the email-or-username error."""
    recaptcha_settings(True, ["login_page"])
    resp = _api_login(page, {"email": "", "password": "wrong-password"})
    assert resp.status == 412
    message = resp.json().get("message")
    assert isinstance(message, dict), f"unexpected body: {resp.text()}"
    assert "email" in message
    assert CAPTCHA_KEY not in message


@pytest.mark.issue(16547)
def test_web_login_endpoint_still_requires_captcha(recaptcha_settings, page: Page):
    """Automates: Browser login still requires reCAPTCHA when it is on for Login Page (session endpoint)."""
    recaptcha_settings(True, ["login_page"])
    page.goto("/")
    user, password = _agent_credentials()
    resp = page.request.post("/api/login", data={"email": user, "password": password}, headers=_web_headers(page))
    expect(resp).not_to_be_ok()
    message = resp.json().get("message")
    assert isinstance(message, dict) and CAPTCHA_KEY in message, f"web login accepted without captcha: {resp.text()}"


@pytest.mark.issue(16547)
def test_api_login_works_when_captcha_off(recaptcha_settings, page: Page):
    """Automates: Login API works when reCAPTCHA is off (control)."""
    recaptcha_settings(False, ["login_page"])
    user, password = _agent_credentials()
    _assert_token_login(page, _api_login(page, {"email": user, "password": password}))


@pytest.mark.issue(16547)
def test_api_login_works_when_captcha_only_on_other_pages(recaptcha_settings, page: Page):
    """Automates: Login API works when reCAPTCHA is on only for other pages (control)."""
    recaptcha_settings(True, ["forget_password"])
    user, password = _agent_credentials()
    _assert_token_login(page, _api_login(page, {"email": user, "password": password}))
