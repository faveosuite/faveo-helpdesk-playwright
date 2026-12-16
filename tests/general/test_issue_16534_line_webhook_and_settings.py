import json
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

WEBHOOK = "/line-webhook"


def _skip_if_plugin_missing(resp):
    if resp.status == 404:
        pytest.skip("Line plugin is not active on this instance")


def _single_json(resp):
    text = resp.text()
    try:
        return json.loads(text)
    except ValueError:
        pytest.fail("Webhook response is not one JSON document: %r" % text[:500])


@pytest.mark.issue(16534)
def test_unsigned_webhook_call_is_refused_with_invalid_request(page: Page):
    """Automates: Unsigned or wrongly signed call to the Line webhook is refused with "invalid request" (step 1).
    While the webhook sends an early 200 'success' before checking the signature, this fails."""
    resp = page.request.post(
        WEBHOOK,
        form={"from": "4545556666", "Body": "This is Hacker.. " + uuid.uuid4().hex},
    )
    _skip_if_plugin_missing(resp)
    assert resp.status == 400, "expected 400 for an unsigned call, got %s: %r" % (resp.status, resp.text()[:300])
    body = _single_json(resp)
    assert body.get("message") == "invalid request"


@pytest.mark.issue(16534)
def test_wrongly_signed_event_gets_one_json_response(page: Page):
    """Automates: Calls to the Line webhook do not log "Cannot modify header information - headers already sent" (step 3)
    and Unsigned or wrongly signed call ... (step 2): one well-formed JSON body, status 400."""
    payload = json.dumps({
        "destination": "qa-" + uuid.uuid4().hex,
        "events": [{
            "type": "message",
            "source": {"userId": "qa-" + uuid.uuid4().hex},
            "message": {"type": "text", "id": uuid.uuid4().hex, "text": "QA 16534"},
        }],
    })
    resp = page.request.post(
        WEBHOOK,
        data=payload,
        headers={"Content-Type": "application/json", "x-line-signature": "wrong-signature"},
    )
    _skip_if_plugin_missing(resp)
    assert "headers already sent" not in resp.text()
    assert resp.status == 400, "expected 400, got %s: %r" % (resp.status, resp.text()[:300])
    body = _single_json(resp)
    assert body.get("message") == "invalid request"


@pytest.mark.issue(16534)
def test_wrongly_signed_empty_events_is_refused(page: Page):
    """Automates: Unsigned or wrongly signed call to the Line webhook is refused with "invalid request" (step 3)."""
    resp = page.request.post(
        WEBHOOK,
        data=json.dumps({"destination": "qa-" + uuid.uuid4().hex, "events": []}),
        headers={"Content-Type": "application/json", "x-line-signature": "wrong-signature"},
    )
    _skip_if_plugin_missing(resp)
    assert resp.status == 400
    body = _single_json(resp)
    assert body.get("message") == "invalid request"


@pytest.mark.issue(16534)
def test_line_settings_page_lists_configurations_and_webhook_url(admin_page: Page):
    """Automates: Line settings page still lists configurations and the Webhook URL."""
    admin_page.goto("/admin/line/settings")
    expect(admin_page.get_by_role("heading", name="Line", exact=True)).to_be_visible()
    webhook = admin_page.locator("#webhook_url")
    expect(webhook).to_be_visible()
    expect(webhook).to_have_value(re.compile(r"/line-webhook$"))
    expect(webhook).to_be_disabled()
    expect(admin_page.get_by_role("button", name="Add Line Account")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Acknowledgement Template")).to_be_visible()

    api = admin_page.request.get("/line/api/lineApiList")
    assert api.status == 200


@pytest.mark.issue(16534)
def test_agent_cannot_read_line_settings_api(agent_page: Page):
    """Automates: Line settings are only reachable with the Line plugin permission (agent step)."""
    resp = agent_page.request.get("/line/api/lineApiList", max_redirects=0)
    _skip_if_plugin_missing(resp)
    refused = resp.status != 200
    if not refused:
        try:
            refused = json.loads(resp.text()).get("success") is False
        except ValueError:
            refused = True
    assert refused, "agent without the Line permission could read Line settings"


@pytest.mark.issue(16534)
def test_client_cannot_read_line_settings_api(client_page: Page):
    """Automates: Line settings are only reachable with the Line plugin permission (client step)."""
    resp = client_page.request.get("/line/api/lineApiList", max_redirects=0)
    _skip_if_plugin_missing(resp)
    refused = resp.status != 200
    if not refused:
        try:
            refused = json.loads(resp.text()).get("success") is False
        except ValueError:
            refused = True
    assert refused, "client could read Line settings"
