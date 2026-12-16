import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

WEBHOOK = "/line-webhook"
LINE_LIST_API = "/line/api/lineApiList"
AJAX_HEADERS = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}


def _text_event_body(text):
    return json.dumps({
        "destination": "Uqa" + uuid.uuid4().hex,
        "events": [{
            "type": "message",
            "source": {"userId": "Uqa" + uuid.uuid4().hex},
            "message": {"type": "text", "id": uuid.uuid4().hex[:12], "text": text},
        }],
    })


@pytest.mark.issue(16534)
@pytest.mark.parametrize("signature", [None, "wrong-signature"])
def test_unsigned_or_wrongly_signed_webhook_call_is_refused(page: Page, signature):
    """Automates: Unsigned or wrongly signed call to the Line webhook is refused with "invalid request".
    Also covers the single-response part of: Calls to the Line webhook do not log
    "Cannot modify header information - headers already sent"."""
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if signature:
        headers["x-line-signature"] = signature
    resp = page.request.post(WEBHOOK, data=_text_event_body("qa-16534-" + uuid.uuid4().hex), headers=headers)
    expect(resp).not_to_be_ok()
    assert resp.status == 400, "webhook answered %s before checking the signature" % resp.status
    text = resp.text()
    assert "headers already sent" not in text
    try:
        body = json.loads(text)
    except json.JSONDecodeError:
        pytest.fail("webhook response is not one JSON document: %r" % text[:300])
    assert body.get("message") == "invalid request"


@pytest.mark.issue(16534)
def test_line_settings_page_still_lists_configurations_and_webhook_url(admin_page: Page):
    """Automates: Line settings page still lists configurations and the Webhook URL
    (heading, Template and Create buttons, full Webhook URL, Create drawer title and fields, list endpoint)."""
    admin_page.goto("/admin/line/settings")
    expect(admin_page.get_by_role("heading", name="Line", exact=True)).to_be_visible()

    template_button = admin_page.get_by_role("button", name="Acknowledgement Template")
    expect(template_button).to_be_visible()
    expect(template_button).to_contain_text("Template")
    create_button = admin_page.get_by_role("button", name="Add Line Account")
    expect(create_button).to_be_visible()
    expect(create_button).to_contain_text("Create")

    base_url = admin_page.locator('meta[name="api-base-url"]').get_attribute("content")
    assert base_url, "page has no api-base-url meta to compare the Webhook URL with"
    webhook = admin_page.locator("#webhook_url")
    expect(webhook).to_be_disabled()
    expect(webhook).to_have_value(base_url.rstrip("/") + "/line-webhook")
    expect(webhook).to_have_value(re.compile(r"^https?://.+/line-webhook$"))

    create_button.click()
    drawer = admin_page.get_by_role("dialog", name="Create Line Configuration")
    expect(drawer).to_be_visible()
    expect(drawer.locator("#name")).to_be_visible()
    expect(drawer.get_by_label("Channel ID")).to_be_visible()
    expect(drawer.locator("#channelAccessToken")).to_be_visible()
    expect(drawer.locator("#channelAccessToken")).to_have_attribute("type", "password")
    expect(drawer.locator("#channel_secret")).to_be_visible()
    expect(drawer.get_by_text("New ticket interval", exact=True)).to_be_visible()
    expect(drawer.get_by_text("Which department do you want to create ticket for?", exact=True)).to_be_visible()

    resp = admin_page.request.get(LINE_LIST_API, headers=AJAX_HEADERS)
    expect(resp).to_be_ok()
    assert resp.status == 200
    json.loads(resp.text())


@pytest.mark.issue(16534)
@pytest.mark.parametrize("role_fixture", ["agent_page", "client_page"])
def test_line_settings_api_refused_without_line_permission(request, role_fixture):
    """Automates: Line settings are only reachable with the Line plugin permission (agent and client steps)."""
    role_page = request.getfixturevalue(role_fixture)
    resp = role_page.request.get(LINE_LIST_API, headers=AJAX_HEADERS)
    expect(resp).not_to_be_ok()
    assert resp.status == 403


@pytest.mark.issue(16534)
def test_line_settings_api_refused_when_signed_out(page: Page):
    """Automates: Line settings are only reachable with the Line plugin permission (signed-out step)."""
    resp = page.request.get(LINE_LIST_API, headers=AJAX_HEADERS, max_redirects=0)
    expect(resp).not_to_be_ok()
    assert resp.status == 401
    text = resp.text()
    for secret_field in ("channel_secret", "channelAccessToken", "channel_id"):
        assert secret_field not in text, "signed-out response leaks configuration data"
