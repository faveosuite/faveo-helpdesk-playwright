import json
import os
import re

import pytest
from playwright.sync_api import Page, expect

CAPTCHA_FIELD = "g-recaptcha-response"


def _decode(value):
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


def _web_headers(pg):
    """Headers the Vue app sends with a session request, including the XSRF token from the cookie."""
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }
    for cookie in pg.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = _decode(cookie["value"])
    return headers


def _get_settings(admin_page):
    resp = admin_page.request.get("/api/admin/recaptcha", headers={"Accept": "application/json"})
    expect(resp).to_be_ok()
    return resp.json()["data"]


def _payload(original, status, apply_for):
    """Build a store/recaptcha payload that keeps the admin's mode and keys where possible."""
    if not original.get("is_default") and original.get("googleServiceKey") and original.get("hasSecretKey"):
        # Advanced mode with the admin's own keys: omitting the secret keeps the stored one.
        return {
            "is_default": False,
            "status": status,
            "type": original.get("type") or "v2",
            "google_service_key": original["googleServiceKey"],
            "apply_for": apply_for,
        }
    types = original.get("default_available_types") or []
    if original.get("default_available") and types:
        chosen = original.get("type") if original.get("is_default") and original.get("type") in types else types[0]
        return {"is_default": True, "status": status, "type": chosen, "apply_for": apply_for}
    pytest.skip("No bundled (Default) reCAPTCHA and no saved Advanced keys: reCAPTCHA cannot be enabled from a test")


def _store(admin_page, payload):
    return admin_page.request.post(
        "/store/recaptcha", data=json.dumps(payload), headers=_web_headers(admin_page)
    )


@pytest.fixture
def login_captcha(admin_page: Page):
    """Yields a function that sets reCAPTCHA status with 'login_page' applied; restores the original settings after."""
    original = _get_settings(admin_page)
    original_apply = list(original.get("applyfor") or [])
    changed = {"value": False}

    def configure(status):
        apply_for = sorted(set(original_apply) | {"login_page"})
        resp = _store(admin_page, _payload(original, status, apply_for))
        changed["value"] = True
        expect(resp).to_be_ok()
        current = _get_settings(admin_page)
        assert bool(current.get("status")) is status
        assert "login_page" in (current.get("applyfor") or [])

    yield configure

    if not changed["value"]:
        return
    status = bool(original.get("status"))
    if original.get("is_default"):
        restore = {"is_default": True, "status": status, "type": original.get("type"), "apply_for": original_apply}
    elif original.get("googleServiceKey"):
        restore = {
            "is_default": False,
            "status": status,
            "type": original.get("type") or "v2",
            "google_service_key": original["googleServiceKey"],
            "apply_for": original_apply,
        }
    else:
        # nothing was configured before: switch it off again with the original pages
        restore = {"is_default": True, "status": False, "apply_for": original_apply}
    expect(_store(admin_page, restore)).to_be_ok()


def _api_login(pg, body):
    return pg.request.post(
        "/v3/api/login",
        data=json.dumps(body),
        headers={"Accept": "application/json", "Content-Type": "application/json"},
    )


def _api_logout(pg, token):
    pg.request.post(
        "/v3/api/logout",
        headers={"Accept": "application/json", "Authorization": "Bearer " + token},
    )


def _agent_credentials():
    return os.environ["FAVEO_AGENT_USERNAME"], os.environ["FAVEO_AGENT_PASSWORD"]


@pytest.mark.issue(16547)
def test_api_login_returns_token_when_login_recaptcha_active(page: Page, login_captcha):
    """Automates: API login (v3) returns a token when reCAPTCHA is active for the Login Page."""
    login_captcha(True)
    user, password = _agent_credentials()

    resp = _api_login(page, {"user_name": user, "password": password})

    assert CAPTCHA_FIELD not in resp.text(), "API login was rejected for a missing reCAPTCHA token: " + resp.text()
    expect(resp).to_be_ok()
    data = resp.json()["data"]
    assert data.get("token"), "no token returned"

    me = page.request.get(
        "/v3/api/get-auth-info",
        headers={"Accept": "application/json", "Authorization": "Bearer " + data["token"]},
    )
    expect(me).to_be_ok()
    _api_logout(page, data["token"])


@pytest.mark.issue(16547)
def test_api_login_wrong_password_gives_no_recaptcha_error(page: Page, login_captcha):
    """Automates: API login with wrong or missing credentials gives credential errors, not a reCAPTCHA error (wrong password)."""
    login_captcha(True)
    user, _ = _agent_credentials()

    resp = _api_login(page, {"user_name": user, "password": "wrong-password"})

    expect(resp).not_to_be_ok()
    assert CAPTCHA_FIELD not in resp.text(), resp.text()


@pytest.mark.issue(16547)
def test_api_login_missing_password_reports_only_password(page: Page, login_captcha):
    """Automates: API login with wrong or missing credentials gives credential errors, not a reCAPTCHA error (missing password)."""
    login_captcha(True)
    user, _ = _agent_credentials()

    resp = _api_login(page, {"user_name": user})

    assert resp.status == 412, resp.text()
    message = resp.json().get("message")
    assert isinstance(message, dict) and "password" in message, resp.text()
    assert CAPTCHA_FIELD not in message, resp.text()


@pytest.mark.issue(16547)
def test_api_login_returns_token_when_recaptcha_switched_off(page: Page, login_captcha):
    """Automates: API login returns a token when reCAPTCHA is switched off (baseline)."""
    login_captcha(False)
    user, password = _agent_credentials()

    resp = _api_login(page, {"user_name": user, "password": password})

    expect(resp).to_be_ok()
    token = resp.json()["data"]["token"]
    assert token
    _api_logout(page, token)


@pytest.mark.issue(16547)
def test_web_login_still_requires_recaptcha(page: Page, login_captcha):
    """Automates: Web login page still enforces reCAPTCHA after the API fix (regression)."""
    login_captcha(True)

    page.goto("/login")
    expect(page.get_by_label("Username/Email")).to_be_visible()
    expect(page.locator("#cap_cha")).to_be_attached()

    user, _ = _agent_credentials()
    resp = page.request.post(
        "/api/login",
        data=json.dumps({"user_name": user, "password": "wrong-password"}),
        headers=_web_headers(page),
    )

    assert resp.status == 412, resp.text()
    assert CAPTCHA_FIELD in resp.text(), resp.text()
