"""Issue #16554: on a fresh install whose server cannot reach Google reCAPTCHA,
the default reCAPTCHA must stay switched off.

The tests marked 'blocked install' must be run against an instance that was
freshly installed on a server whose firewall blocks outbound access to
www.google.com, with the bundled default reCAPTCHA keys configured. The
browser running the tests may or may not reach Google; that does not matter.
"""
import re

import pytest
from playwright.sync_api import Page, expect


RECAPTCHA_SETTINGS_PAGE = "/admin/recaptcha"
RECAPTCHA_SETTINGS_API = "/api/admin/recaptcha"
LOGIN_PAGE = "/auth/login"


def _recaptcha_settings(page: Page) -> dict:
    response = page.request.get(RECAPTCHA_SETTINGS_API)
    assert response.ok, f"GET {RECAPTCHA_SETTINGS_API} returned {response.status}"
    return response.json()["data"]


@pytest.mark.issue(16554)
def test_blocked_install_recaptcha_status_is_off_in_api(admin_page: Page):
    """Automates 'Fresh install on a server that cannot reach Google: reCAPTCHA is left switched off' (API step)."""
    data = _recaptcha_settings(admin_page)
    assert not data.get("status"), (
        "reCAPTCHA was switched on although the server cannot reach Google"
    )


@pytest.mark.issue(16554)
def test_blocked_install_settings_page_shows_switched_off(admin_page: Page):
    """Automates 'Fresh install on a server that cannot reach Google: reCAPTCHA is left switched off' (settings page step)."""
    admin_page.goto(RECAPTCHA_SETTINGS_PAGE)
    expect(admin_page.get_by_role("heading", name="reCAPTCHA", exact=True)).to_be_visible()
    current = admin_page.get_by_test_id("recaptcha-current")
    expect(current).to_have_text(re.compile(r"reCAPTCHA is currently switched off\."))
    expect(admin_page.get_by_test_id("recaptcha-active-pill")).to_have_count(0)


@pytest.mark.issue(16554)
def test_blocked_install_visitor_can_log_in_without_captcha(page: Page):
    """Automates 'Visitor can log in on the blocked install without solving a captcha'."""
    page.goto(LOGIN_PAGE)
    user_field = page.get_by_label("Username/Email")
    expect(user_field).to_be_visible()
    user_field.fill(os.environ["FAVEO_ADMIN_USERNAME"])
    page.get_by_label("Password", exact=True).fill(os.environ["FAVEO_ADMIN_PASSWORD"])

    with page.expect_response(
        lambda r: "/login/" in r.url and r.request.method == "POST"
    ) as login_info:
        page.get_by_role("button", name="Login", exact=True).click()

    body = login_info.value.text()
    assert "Invalid ReCaptcha" not in body, "login was rejected by the reCAPTCHA check"
    expect(page.get_by_text("Invalid ReCaptcha")).to_have_count(0)
    expect(page).not_to_have_url(re.compile(r"/auth/login/?$"))


@pytest.mark.issue(16554)
def test_agent_cannot_read_recaptcha_settings(agent_page: Page):
    """Automates 'Agent without reCAPTCHA permission cannot read or change the settings' (API step)."""
    response = agent_page.request.get(RECAPTCHA_SETTINGS_API, max_redirects=0)
    is_settings_json = False
    if response.status == 200:
        try:
            is_settings_json = "recaptchaOptions" in json.dumps(response.json())
        except Exception:
            is_settings_json = False
    assert not is_settings_json, "an agent without permission received the reCAPTCHA settings"


@pytest.mark.issue(16554)
def test_regression_settings_page_and_api_still_work(admin_page: Page):
    """Automates 'Regression: admin can still switch the Default reCAPTCHA on and off after install' (read-only part)."""
    data = _recaptcha_settings(admin_page)
    option_values = [option["value"] for option in data["recaptchaOptions"]]
    assert "login_page" in option_values

    admin_page.goto(RECAPTCHA_SETTINGS_PAGE)
    expect(admin_page.get_by_role("heading", name="reCAPTCHA", exact=True)).to_be_visible()
    expect(admin_page.get_by_text("Apply For", exact=True)).to_be_visible()
    expect(admin_page.get_by_text("Sign-in", exact=True)).to_be_visible()
    expect(admin_page.get_by_role("button", name=re.compile(r"Save"))).to_be_visible()
    if data.get("default_available"):
        expect(admin_page.get_by_role("tab", name=re.compile(r"Default"))).to_be_visible()
        expect(admin_page.get_by_role("tab", name=re.compile(r"Advanced"))).to_be_visible()


import os  # noqa: E402  (kept at the end only for readability of the header)
import json  # noqa: E402
