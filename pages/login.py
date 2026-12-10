"""The sign-in page."""

import re

from playwright.sync_api import Page, expect

PATH = "/auth/login"
USERNAME_FIELD = "#login_form_user_name"
PASSWORD_FIELD = "#login_form_password"
SUBMIT_BUTTON = "#default-login-button"


def sign_in(page: Page, username: str, password: str) -> None:
    page.goto(PATH)
    page.locator(USERNAME_FIELD).fill(username)
    page.locator(PASSWORD_FIELD).fill(password)
    page.locator(SUBMIT_BUTTON).click()
    expect(page).not_to_have_url(re.compile(re.escape(PATH)))
