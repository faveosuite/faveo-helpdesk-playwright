import re
import uuid

import pytest
from playwright.sync_api import Page, expect

SEARCH_PLACEHOLDER = "Type and press enter to search..."
XSS_PAYLOAD = '"><image/src/onerror=prompt(document.domain)>'
CSS_PAYLOAD = '"><style>*{color:red}</style>'


def _search(page: Page, text: str):
    box = page.get_by_placeholder(SEARCH_PLACEHOLDER)
    expect(box).to_be_visible()
    box.fill(text)
    with page.expect_response(lambda r: "api/agent/ticket-list" in r.url) as resp_info:
        box.press("Enter")
    return resp_info.value


@pytest.mark.issue(15356)
def test_xss_payload_in_inbox_search_does_not_execute(agent_page: Page):
    """Automates: XSS payload typed into the agent inbox search does not run (Meilisearch active)."""
    dialogs = []
    agent_page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    agent_page.goto("/tickets")

    response = _search(agent_page, XSS_PAYLOAD)

    # the list request must not fail with an error that echoes the payload
    assert response.status == 200, f"ticket-list returned {response.status}"
    # no injected element may appear inside the alert toast
    expect(agent_page.locator("#alert-message img, #alert-message image")).to_have_count(0)
    expect(agent_page.locator("img[onerror], image[onerror]")).to_have_count(0)
    expect(agent_page.get_by_placeholder(SEARCH_PLACEHOLDER)).to_be_visible()
    assert dialogs == [], f"a dialog was opened by the search payload: {dialogs}"


@pytest.mark.issue(15356)
def test_css_payload_in_inbox_search_does_not_restyle_page(agent_page: Page):
    """Automates: CSS injection payload in the inbox search does not restyle the page."""
    agent_page.goto("/tickets")

    response = _search(agent_page, CSS_PAYLOAD)
    assert response.status == 200, f"ticket-list returned {response.status}"

    expect(agent_page.locator("#alert-message style")).to_have_count(0)
    injected = agent_page.evaluate(
        "() => Array.from(document.querySelectorAll('style')).some(s => s.textContent.includes('*{color:red}'))"
    )
    assert injected is False, "the injected <style> element is present in the page"
    body_color = agent_page.evaluate("() => getComputedStyle(document.body).color")
    assert body_color != "rgb(255, 0, 0)"


@pytest.mark.issue(15356)
@pytest.mark.parametrize("payload", [XSS_PAYLOAD, CSS_PAYLOAD, 'a"b\\c', "<>" * 500])
def test_ticket_list_api_does_not_reflect_payload_in_error(agent_page: Page, payload: str):
    """Automates the API steps of the XSS / CSS injection cases: api/agent/ticket-list answers 200 and does not echo markup."""
    response = agent_page.request.get(
        "/api/agent/ticket-list",
        params={"search-query": payload, "category": "all"},
    )
    assert response.status == 200, f"status {response.status}: {response.text()[:300]}"
    body = response.json()
    message = str(body.get("message", ""))
    assert "<image" not in message and "<style" not in message


@pytest.mark.issue(15356)
def test_ordinary_search_still_works(agent_page: Page):
    """Automates: Ordinary inbox search still works after the fix (empty and normal input)."""
    agent_page.goto("/tickets")

    response = _search(agent_page, f"no-such-ticket-{uuid.uuid4().hex}")
    assert response.status == 200
    expect(agent_page.get_by_text("No tickets found")).to_be_visible()

    response = _search(agent_page, "")
    assert response.status == 200
    expect(agent_page.get_by_placeholder(SEARCH_PLACEHOLDER)).to_be_visible()


@pytest.mark.issue(15356)
def test_login_page_has_no_wildcard_cors_and_single_frame_options(page: Page):
    """Automates: Login page does not send wildcard CORS or duplicate X-Frame-Options headers."""
    response = page.request.get("/login", headers={"Origin": "null"})
    assert response.status < 500

    headers = response.headers_array()
    acao = [h["value"] for h in headers if h["name"].lower() == "access-control-allow-origin"]
    assert "*" not in acao, f"wildcard CORS origin sent: {acao}"
    assert "null" not in acao, f"untrusted origin echoed: {acao}"

    acah = [h for h in headers if h["name"].lower() == "access-control-allow-headers"]
    assert acah == [], "login page should not send Access-Control-Allow-Headers"

    xfo = [h["value"] for h in headers if h["name"].lower() == "x-frame-options"]
    joined = ",".join(xfo)
    assert len(xfo) == 1, f"expected one X-Frame-Options header, got {xfo}"
    assert re.fullmatch(r"\s*SAMEORIGIN\s*", joined, re.IGNORECASE), f"X-Frame-Options is {joined}"


@pytest.mark.issue(15356)
def test_public_kb_search_never_sends_wildcard_origin(page: Page):
    """Automates: Public knowledge-base endpoints echo only allowed origins (no '*' value)."""
    response = page.request.get("/api/search", headers={"Origin": "null"})
    acao = [h["value"] for h in response.headers_array() if h["name"].lower() == "access-control-allow-origin"]
    assert "*" not in acao, f"wildcard CORS origin sent: {acao}"
