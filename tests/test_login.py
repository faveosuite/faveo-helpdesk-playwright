import re

import pytest
from playwright.sync_api import Page, expect

from conftest import LOGIN_PATH, PASSWORD_FIELD, USERNAME_FIELD


def test_the_login_page_shows_the_form(page: Page):
    page.goto(LOGIN_PATH)
    expect(page.locator(USERNAME_FIELD)).to_be_visible()
    expect(page.locator(PASSWORD_FIELD)).to_be_visible()


@pytest.mark.parametrize("role", ["admin_page", "agent_page", "client_page"])
def test_each_role_can_sign_in(role: str, request: pytest.FixtureRequest):
    signed_in: Page = request.getfixturevalue(role)
    signed_in.goto("/")
    expect(signed_in).not_to_have_url(re.compile(re.escape(LOGIN_PATH)))
