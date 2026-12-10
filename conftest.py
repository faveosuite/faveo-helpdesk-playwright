"""Fixtures shared by every test: where the instance is, and a signed-in page per role."""

from __future__ import annotations

import os
import re
from typing import Iterator

import pytest
from playwright.sync_api import Browser, Page, expect

LOGIN_PATH = "/auth/login"
USERNAME_FIELD = "#login_form_user_name"
PASSWORD_FIELD = "#login_form_password"
LOGIN_BUTTON = "#default-login-button"


@pytest.fixture(scope="session")
def base_url() -> str:
    """The instance under test. Replaces pytest-base-url's fixture so it comes from the environment."""
    url = os.environ.get("FAVEO_BASE_URL", "").rstrip("/")
    if not url:
        pytest.skip("FAVEO_BASE_URL is not set")
    return url


@pytest.fixture(scope="session")
def _sessions() -> dict[str, dict]:
    """The signed-in browser state of each role, filled the first time the role is needed."""
    return {}


def sign_in(page: Page, username: str, password: str) -> None:
    page.goto(LOGIN_PATH)
    page.locator(USERNAME_FIELD).fill(username)
    page.locator(PASSWORD_FIELD).fill(password)
    page.locator(LOGIN_BUTTON).click()
    expect(page).not_to_have_url(re.compile(re.escape(LOGIN_PATH)))


@pytest.fixture(scope="session", autouse=True)
def _instance(base_url: str) -> str:
    """Runs before anything else, so a run without an instance skips before a browser is started."""
    return base_url


def _signed_in_page(role: str, request: pytest.FixtureRequest) -> Iterator[Page]:
    sessions: dict[str, dict] = request.getfixturevalue("_sessions")
    if role not in sessions:
        username = os.environ.get(f"FAVEO_{role.upper()}_USERNAME", "")
        password = os.environ.get(f"FAVEO_{role.upper()}_PASSWORD", "")
        if not username or not password:
            pytest.skip(f"FAVEO_{role.upper()}_USERNAME and FAVEO_{role.upper()}_PASSWORD are not set")
    # Asked for only now, so a role without an account is skipped without starting a browser.
    browser: Browser = request.getfixturevalue("browser")
    context_args: dict = request.getfixturevalue("browser_context_args")
    if role not in sessions:
        context = browser.new_context(**context_args)
        try:
            sign_in(context.new_page(), username, password)
            sessions[role] = context.storage_state()
        finally:
            context.close()
    context = browser.new_context(**{**context_args, "storage_state": sessions[role]})
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.fixture
def admin_page(request: pytest.FixtureRequest) -> Iterator[Page]:
    yield from _signed_in_page("admin", request)


@pytest.fixture
def agent_page(request: pytest.FixtureRequest) -> Iterator[Page]:
    yield from _signed_in_page("agent", request)


@pytest.fixture
def client_page(request: pytest.FixtureRequest) -> Iterator[Page]:
    yield from _signed_in_page("client", request)
