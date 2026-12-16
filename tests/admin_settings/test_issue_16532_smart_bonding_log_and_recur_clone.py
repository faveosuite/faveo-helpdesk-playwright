import json
import pytest
from playwright.sync_api import Page, expect


WHITE = "rgb(255, 255, 255)"


def _first_log_with_object_payload(page: Page):
    resp = page.request.get("/smart-bonding/logs?paginate=1&limit=25&sort-field=created_at&sort-order=desc")
    assert resp.ok, f"logs endpoint answered {resp.status}"
    body = resp.json()
    rows = body.get("data", {}).get("data", [])
    for row in rows:
        if isinstance(row.get("payload"), dict) and row["payload"]:
            return row
    return None


@pytest.mark.issue(16532)
def test_detailed_log_payload_is_readable(admin_page: Page):
    """Automates: Detailed Log popup shows the Smart Bonding payload in readable text."""
    row = _first_log_with_object_payload(admin_page)
    if row is None:
        pytest.skip("No Smart Bonding log with a JSON payload exists on this instance")

    admin_page.goto("/admin/smart-bonding/logs")
    badge = admin_page.locator(f"#log-status-{row['id']}")
    expect(badge).to_be_visible()
    badge.click()

    expect(admin_page.get_by_role("heading", name="Detailed Log")).to_be_visible()
    expect(admin_page.get_by_text("Payload", exact=True)).to_be_visible()

    payload_block = admin_page.locator("dd pre").first
    expect(payload_block).to_be_attached()
    first_key = next(iter(row["payload"].keys()))
    expect(payload_block).to_contain_text(first_key)
    # the payload must not be rendered white on the white popup
    expect(payload_block).not_to_have_css("color", WHITE)


@pytest.mark.issue(16532)
def test_recurring_clone_relationships_do_not_offer_attachment(admin_page: Page):
    """Automates (API part): Clone popup of a recurring ticket does not offer Attachment."""
    resp = admin_page.request.get("/cloner/getRelationships/recurring")
    assert resp.ok, f"relationships endpoint answered {resp.status}"
    names = [r.get("name") for r in resp.json().get("message", [])]
    assert "Content" in names, f"Content missing from {names}"
    assert "Attachment" not in names, f"Attachment is still offered for recurring clone: {names}"


@pytest.mark.issue(16532)
def test_recurring_clone_popup_has_no_attachment_checkbox(admin_page: Page):
    """Automates (UI part): Clone popup of a recurring ticket does not offer Attachment; Content stays required."""
    admin_page.goto("/panel/agent/recur/list")
    clone_buttons = admin_page.get_by_role("link", name="Clone")
    try:
        expect(clone_buttons.first).to_be_visible(timeout=10000)
    except AssertionError:
        pytest.skip("No clonable recurring ticket is listed for this user")

    clone_buttons.first.click()
    expect(admin_page.get_by_role("heading", name="Clone")).to_be_visible()
    content = admin_page.get_by_label("Content", exact=True)
    expect(content).to_be_visible()
    expect(content).to_be_checked()
    expect(content).to_be_disabled()
    expect(admin_page.get_by_label("Attachment", exact=True)).to_have_count(0)
    admin_page.get_by_role("button", name="Close").first.click()


@pytest.mark.issue(16532)
def test_agent_cannot_read_smart_bonding_logs(agent_page: Page):
    """Automates: Smart Bonding logs are refused to an agent without the plugin permission."""
    resp = agent_page.request.get("/smart-bonding/logs?paginate=1&limit=5", max_redirects=0)
    if resp.status == 200:
        try:
            body = resp.json()
        except Exception:
            body = {}
        assert not (isinstance(body, dict) and body.get("success") and isinstance(body.get("data"), dict) and "data" in body["data"]), "agent received Smart Bonding log data"
    else:
        assert resp.status in (301, 302, 401, 403), f"unexpected status {resp.status}"
