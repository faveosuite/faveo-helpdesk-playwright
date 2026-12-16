import json
import re

import pytest
from playwright.sync_api import Page, expect

LOGS_PAGE = "/admin/smart-bonding/logs"
LOGS_API = "/smart-bonding/logs"
RECUR_LIST_AGENT = "/panel/agent/recur/list"
RECUR_RELATIONS_API = "/cloner/getRelationships/recurring"


def _first_page_logs(page: Page):
    resp = page.request.get(LOGS_API)
    expect(resp).to_be_ok()
    body = resp.json()
    return body.get("data", {}).get("data", [])


def _largest_payload_row(rows):
    with_payload = [r for r in rows if isinstance(r.get("payload"), (dict, list)) and r.get("payload")]
    if not with_payload:
        return None
    return max(with_payload, key=lambda r: len(json.dumps(r["payload"])))


def _open_detailed_log(page: Page, row):
    page.goto(LOGS_PAGE)
    expect(page.get_by_role("heading", name="Smart Bonding Request Log")).to_be_visible()
    badge = page.locator(f"#log-status-{row['id']}")
    expect(badge).to_be_visible()
    badge.click()
    dialog = page.get_by_role("dialog").filter(has_text="Detailed Log")
    expect(dialog).to_be_visible()
    return dialog


@pytest.mark.issue(16532)
def test_detailed_log_payload_is_readable(admin_page: Page):
    """Automates: Detailed Log popup shows the Smart Bonding payload in readable text."""
    row = _largest_payload_row(_first_page_logs(admin_page))
    if row is None:
        pytest.skip("No Smart Bonding log with a payload on the first page")
    dialog = _open_detailed_log(admin_page, row)
    expect(dialog.get_by_text("Payload", exact=True)).to_be_visible()
    payload_block = dialog.locator("dd pre")
    expect(payload_block).to_be_visible()
    first_key = next(iter(row["payload"])) if isinstance(row["payload"], dict) else None
    if first_key:
        expect(payload_block).to_contain_text(str(first_key))
    # The bug: the payload is rendered white on the light dialog, so it looks empty.
    expect(payload_block).not_to_have_css("color", "rgb(255, 255, 255)")


@pytest.mark.issue(16532)
def test_detailed_log_end_of_payload_is_reachable(admin_page: Page):
    """Automates: Detailed Log popup fits the screen and its whole payload can be reached."""
    admin_page.set_viewport_size({"width": 1366, "height": 768})
    row = _largest_payload_row(_first_page_logs(admin_page))
    if row is None:
        pytest.skip("No Smart Bonding log with a payload on the first page")
    dialog = _open_detailed_log(admin_page, row)
    payload_block = dialog.locator("dd pre")
    expect(payload_block).to_be_visible()
    # Scroll every scrollable ancestor so the end of the payload comes into view.
    payload_block.evaluate("el => el.scrollIntoView({block: 'end'})")
    bottom = payload_block.evaluate("el => el.getBoundingClientRect().bottom")
    viewport_height = admin_page.evaluate("() => window.innerHeight")
    assert bottom <= viewport_height + 1, (
        f"End of payload at {bottom}px is below the {viewport_height}px viewport and cannot be reached"
    )
    expect(dialog.get_by_text("Detailed Log")).to_be_visible()


@pytest.mark.issue(16532)
def test_agent_cannot_read_smart_bonding_logs(agent_page: Page):
    """Automates: Smart Bonding logs are refused to an agent without the plugin permission."""
    resp = agent_page.request.get(LOGS_API, max_redirects=0)
    if resp.status == 200:
        content_type = resp.headers.get("content-type", "")
        rows = []
        if "json" in content_type:
            data = resp.json().get("data")
            rows = data.get("data", []) if isinstance(data, dict) else []
        assert "json" not in content_type or not rows, "An agent received Smart Bonding log rows"
    else:
        assert resp.status in (301, 302, 401, 403), f"Unexpected status {resp.status}"


@pytest.mark.issue(16532)
def test_recurring_clone_relationships_exclude_attachment(admin_page: Page):
    """Automates: Clone popup of a recurring ticket does not offer Attachment (API step)."""
    resp = admin_page.request.get(RECUR_RELATIONS_API)
    expect(resp).to_be_ok()
    names = [r.get("name") for r in resp.json().get("message", [])]
    assert "Content" in names, f"Required 'Content' relation missing: {names}"
    assert "Attachment" not in names, f"Recurring clone still offers Attachment: {names}"


@pytest.mark.issue(16532)
def test_recurring_clone_popup_has_no_attachment_option(agent_page: Page):
    """Automates: Clone popup of a recurring ticket does not offer Attachment (UI steps)."""
    agent_page.goto(RECUR_LIST_AGENT)
    clone_buttons = agent_page.get_by_role("link", name="Clone")
    try:
        expect(clone_buttons.first).to_be_visible(timeout=10000)
    except AssertionError:
        pytest.skip("No recurring ticket with a Clone action for this agent")
    clone_buttons.first.click()
    dialog = agent_page.get_by_role("dialog").filter(has_text=re.compile("Clone"))
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role("checkbox", name="Content")).to_be_visible()
    expect(dialog.get_by_role("checkbox", name="Attachment")).to_have_count(0)
    # Leave without cloning: nothing is created.
    agent_page.keyboard.press("Escape")
