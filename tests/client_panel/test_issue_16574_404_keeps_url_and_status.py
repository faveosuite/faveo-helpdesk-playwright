import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect


NOT_FOUND_HEADING = "Oops!"
NOT_FOUND_MESSAGE = "We are sorry, but the page you are looking for can not be found."
NOT_FOUND_TITLE = "Oops! Page not found"


def _unknown_path() -> str:
    # The hex suffix never contains 'p' or 'i', so the path cannot contain "api",
    # which the exception handler treats as an API request.
    return "/no-such-page-" + uuid.uuid4().hex[:10]


def _deep_unknown_path() -> str:
    # Six segments: more than the client catch-all web route (/{one}/.../{five?}) accepts.
    return "/aa1/bb2/cc3/dd4/ee5/ff6-" + uuid.uuid4().hex[:10]


def _assert_not_found_in_place(pg: Page, path: str, response) -> None:
    assert response is not None, "navigation returned no response"
    expect(pg.get_by_role("heading", name=NOT_FOUND_HEADING)).to_be_visible()
    expect(pg.get_by_text(NOT_FOUND_MESSAGE)).to_be_visible()
    expect(pg).to_have_url(re.compile(re.escape(path) + r"/?$"))
    assert response.request.redirected_from is None, (
        "the unknown address was redirected (to " + response.url + ") instead of being answered in place"
    )
    assert response.status == 404, "expected HTTP 404 for " + path + ", got " + str(response.status)


@pytest.mark.issue(16574)
def test_visitor_unknown_single_segment_returns_404_in_place(page: Page):
    """Automates: Unknown single-segment portal address keeps its URL and returns HTTP 404 (visitor)."""
    path = _unknown_path()
    response = page.goto(path)
    _assert_not_found_in_place(page, path, response)


@pytest.mark.issue(16574)
def test_visitor_unknown_single_segment_screen_elements_and_title(page: Page):
    """Automates: Unknown single-segment portal address keeps its URL and returns HTTP 404 (visitor) - steps 1 and 4: '404', 'Go to home' and tab title."""
    path = _unknown_path()
    response = page.goto(path)
    assert response is not None and response.status == 404, (
        "expected HTTP 404, got " + (str(response.status) if response else "no response")
    )
    expect(page.locator(".client-error-code")).to_have_text("404")
    expect(page.get_by_role("link", name="Go to home")).to_be_visible()
    expect(page).to_have_title(re.compile(re.escape(NOT_FOUND_TITLE)))
    expect(page).to_have_url(re.compile(re.escape(path) + r"/?$"))


@pytest.mark.issue(16574)
def test_visitor_deep_unknown_path_not_redirected_to_404(page: Page):
    """Automates: Deep unknown address (more than five segments) is not redirected to /404."""
    path = _deep_unknown_path()
    response = page.goto(path)
    _assert_not_found_in_place(page, path, response)


@pytest.mark.issue(16574)
def test_visitor_deep_unknown_path_shows_404_code(page: Page):
    """Automates: Deep unknown address (more than five segments) is not redirected to /404 - step 1: '404' is shown at the original URL."""
    path = _deep_unknown_path()
    page.goto(path)
    expect(page.locator(".client-error-code")).to_have_text("404")
    expect(page).to_have_url(re.compile(re.escape(path) + r"/?$"))


@pytest.mark.issue(16574)
def test_client_unknown_path_returns_404_in_place(client_page: Page):
    """Automates: Unknown portal address while signed in as a client."""
    path = _unknown_path()
    response = client_page.goto(path)
    _assert_not_found_in_place(client_page, path, response)
    client_page.locator("#go_to_home").click()
    expect(client_page).to_have_url(re.compile(r"/$"))


@pytest.mark.issue(16574)
def test_client_unknown_path_in_layout_and_still_signed_in(client_page: Page):
    """Automates: Unknown portal address while signed in as a client - top bar, footer, and the client is still signed in after 'Go to home'."""
    path = _unknown_path()
    response = client_page.goto(path)
    assert response is not None and response.status == 404, (
        "expected HTTP 404, got " + (str(response.status) if response else "no response")
    )
    expect(client_page.get_by_role("heading", name=NOT_FOUND_HEADING)).to_be_visible()
    expect(client_page.locator("header").first).to_be_visible()
    expect(client_page.locator("footer").first).to_be_visible()
    # The top bar shows the login link (#client_login) only to guests.
    expect(client_page.locator("#client_login")).to_have_count(0)
    expect(client_page).to_have_url(re.compile(re.escape(path) + r"/?$"))

    client_page.get_by_role("link", name="Go to home").click()
    expect(client_page).to_have_url(re.compile(r"/$"))
    expect(client_page.locator("header").first).to_be_visible()
    expect(client_page.locator("#client_login")).to_have_count(0)


@pytest.mark.issue(16574)
def test_missing_guest_ticket_keeps_url(page: Page):
    """Automates: Missing guest ticket conversation shows not-found without changing the URL."""
    path = "/ticket-conversation-guest/invalid-hash-" + uuid.uuid4().hex[:10]
    page.goto(path)
    expect(page.get_by_role("heading", name=NOT_FOUND_HEADING)).to_be_visible()
    expect(page).to_have_url(re.compile(re.escape(path) + r"/?$"))


@pytest.mark.issue(16574)
def test_missing_guest_ticket_api_fails_with_message(page: Page):
    """Automates: Missing guest ticket conversation shows not-found without changing the URL - step 2: the API call fails with an error message."""
    hash_value = "invalid-hash-" + uuid.uuid4().hex[:10]
    path = "/ticket-conversation-guest/" + hash_value
    with page.expect_response(
        lambda r: ("/api/ticket-conversation-guest/" + hash_value) in r.url
    ) as response_info:
        page.goto(path)
    api_response = response_info.value
    assert not api_response.ok, "expected the ticket request to fail, got " + str(api_response.status)
    body = api_response.json()
    assert isinstance(body, dict) and body.get("message"), "expected an error message, got " + json.dumps(body)
    expect(page.get_by_role("heading", name=NOT_FOUND_HEADING)).to_be_visible()
    expect(page).to_have_url(re.compile(re.escape(path) + r"/?$"))


@pytest.mark.issue(16574)
def test_agent_unknown_panel_path_keeps_url(agent_page: Page):
    """Automates: Unknown agent panel address keeps its URL (URL and screen only; status scope is checked by hand)."""
    path = "/panel/no-such-page-" + uuid.uuid4().hex[:10]
    agent_page.goto(path)
    expect(agent_page.get_by_role("heading", name="Oops! Page not found.")).to_be_visible()
    expect(agent_page.get_by_text("We could not find the page you were looking for.")).to_be_visible()
    expect(agent_page).to_have_url(re.compile(re.escape(path) + r"/?$"))


@pytest.mark.issue(16574)
def test_agent_unknown_panel_path_404_and_return_to_dashboard(agent_page: Page):
    """Automates: Unknown agent panel address keeps its URL - steps 1 and 4: '404' is shown and 'Return to dashboard' opens the dashboard."""
    path = "/panel/no-such-page-" + uuid.uuid4().hex[:10]
    agent_page.goto(path)
    expect(agent_page.get_by_text("404", exact=True)).to_be_visible()
    expect(agent_page).to_have_url(re.compile(re.escape(path) + r"/?$"))
    agent_page.get_by_role("link", name=re.compile("Return to dashboard")).click()
    expect(agent_page).to_have_url(re.compile(r"/dashboard/?$"))
    expect(agent_page.get_by_role("heading", name="Oops! Page not found.")).to_have_count(0)


@pytest.mark.issue(16574)
def test_unknown_api_endpoint_still_returns_json_error(page: Page):
    """Automates: Unknown API endpoint still answers with a JSON error."""
    response = page.request.get(
        "/api/no-such-endpoint-" + uuid.uuid4().hex[:10],
        headers={"Accept": "application/json"},
        max_redirects=0,
    )
    assert 400 <= response.status < 500, "expected a 4xx status, got " + str(response.status)
    body = response.json()
    assert "Invalid API end-point" in json.dumps(body)


@pytest.mark.issue(16574)
def test_ajax_request_to_unknown_web_path_gets_json_error(page: Page):
    """Automates: Unknown API endpoint still answers with a JSON error - step 4: an XMLHttpRequest to an unknown non-API path gets JSON, not a redirect to /404."""
    # A path deeper than the client catch-all web route, so the server itself finds no route.
    response = page.request.get(
        _deep_unknown_path(),
        headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"},
        max_redirects=0,
    )
    assert not (300 <= response.status < 400), (
        "expected no redirect, got " + str(response.status) + " to " + str(response.headers.get("location"))
    )
    assert 400 <= response.status < 500, "expected a 4xx status, got " + str(response.status)
    assert "application/json" in response.headers.get("content-type", "")
    body = response.json()
    assert isinstance(body, dict) and body.get("message"), "expected a JSON error message, got " + json.dumps(body)


@pytest.mark.issue(16574)
def test_regression_real_pages_still_200(page: Page):
    """Automates: Regression: real portal pages still load with HTTP 200."""
    response = page.goto("/")
    assert response is not None and response.status == 200
    expect(page.get_by_role("heading", name=NOT_FOUND_HEADING)).to_have_count(0)

    path = _unknown_path()
    page.goto(path)
    expect(page.locator("#go_to_home")).to_be_visible()
    page.locator("#go_to_home").click()
    expect(page).to_have_url(re.compile(r"/$"))


@pytest.mark.issue(16574)
def test_regression_login_page_still_200(page: Page):
    """Automates: Regression: real portal pages still load with HTTP 200 - step 2: /auth/login loads with 200 and no not-found screen."""
    response = page.goto("/auth/login")
    assert response is not None and response.status == 200, (
        "expected HTTP 200, got " + (str(response.status) if response else "no response")
    )
    expect(page).to_have_url(re.compile(r"/auth/login/?$"))
    expect(page.get_by_role("heading", name=NOT_FOUND_HEADING)).to_have_count(0)
    expect(page.locator(".client-error-code")).to_have_count(0)
