import re

import pytest
from playwright.sync_api import Page, expect

from pages import login


def test_the_login_page_shows_the_form(page: Page):
    page.goto(login.PATH)
    expect(page.locator(login.USERNAME_FIELD)).to_be_visible()
    expect(page.locator(login.PASSWORD_FIELD)).to_be_visible()


@pytest.mark.parametrize("role", ["admin_page", "agent_page", "client_page"])
def test_each_role_can_sign_in(role: str, request: pytest.FixtureRequest):
    signed_in: Page = request.getfixturevalue(role)
    signed_in.goto("/")
    expect(signed_in).not_to_have_url(re.compile(re.escape(login.PATH)))
