import re
import uuid

import pytest
from playwright.sync_api import Page, expect

SETTINGS_PATH = "/time-track/settings"
WORKTIME_ERROR = "Work Time: Required before you can send"
TYPE_PROMPT = "Type a reply to enable Send"
SETTING_KEYS = (
    "additional",
    "require_thread_worktime",
    "show_worktime_type_field",
    "require_worktime_type_field",
)

REQUIRED_ON = dict(additional=1, require_thread_worktime=1,
                   show_worktime_type_field=1, require_worktime_type_field=1)
AGENT_REQUIRED = dict(additional=1, require_thread_worktime=1,
                      show_worktime_type_field=0, require_worktime_type_field=0)


def read_settings(admin_page: Page) -> dict:
    response = admin_page.request.get("/time-track/get-settings")
    assert response.ok, response.text()
    data = response.json()["data"]
    return {key: 1 if data.get(key) else 0 for key in SETTING_KEYS}


def apply_settings(admin_page: Page, additional: int, require_thread_worktime: int,
                   show_worktime_type_field: int, require_worktime_type_field: int) -> None:
    admin_page.goto(SETTINGS_PATH)
    expect(admin_page.get_by_role("heading", name="Time Track Settings")).to_be_visible()
    show_type = admin_page.locator(f'input[name="show_worktime_type_field"][value="{show_worktime_type_field}"]')
    expect(show_type).to_be_visible()
    show_type.check()
    if show_worktime_type_field:
        admin_page.locator(
            f'input[name="require_worktime_type_field"][value="{require_worktime_type_field}"]'
        ).check()
    admin_page.locator(f'input[name="require_thread_worktime"][value="{require_thread_worktime}"]').check()
    admin_page.locator('input[name="additional"]').set_checked(bool(additional))
    admin_page.get_by_role("button", name="Save").click()
    expect(admin_page.get_by_text("Time Track settings successfully saved")).to_be_visible()


@pytest.fixture
def worktime_settings(admin_page: Page):
    original = read_settings(admin_page)

    def _apply(**values):
        apply_settings(admin_page, **values)

    yield _apply
    apply_settings(admin_page, **original)


def _rows(payload):
    data = payload.get("data", payload)
    if isinstance(data, dict):
        for key in ("data", "tickets"):
            if isinstance(data.get(key), list):
                return data[key]
            if isinstance(data.get(key), dict) and isinstance(data[key].get("data"), list):
                return data[key]["data"]
    return data if isinstance(data, list) else []


def ticket_rows(page: Page, list_path: str) -> list:
    response = page.request.get(list_path)
    assert response.ok, response.text()
    return _rows(response.json())


def open_ticket_id(page: Page, list_path: str) -> int:
    rows = ticket_rows(page, list_path)
    assert rows, "the account needs at least one ticket"
    for row in rows:
        status = ((row.get("statuses") or {}).get("name") or "").lower()
        if status not in ("closed", "resolved", "deleted"):
            return row["id"]
    return rows[0]["id"]


def editor_body(page: Page):
    body = page.frame_locator(".tox-tinymce iframe").first.locator("body")
    expect(body).to_be_visible()
    return body


def type_in_editor(page: Page, text: str) -> None:
    editor_body(page).click()
    page.keyboard.type(text)


def send_button(page: Page):
    return page.get_by_role("button", name="Send", exact=True)


def expect_no_worktime_field(page: Page) -> None:
    expect(page.get_by_role("group", name="Work Time")).to_have_count(0)
    expect(page.get_by_label("Hrs", exact=True)).to_have_count(0)
    expect(page.get_by_label("Mins", exact=True)).to_have_count(0)


def open_client_ticket(page: Page) -> int:
    ticket_id = open_ticket_id(page, "/api/client/ticket-list")
    page.goto(f"/check-ticket/{ticket_id}")
    editor_body(page)
    return ticket_id


def open_agent_ticket(page: Page) -> int:
    ticket_id = open_ticket_id(page, "/api/agent/ticket-list")
    page.goto(f"/thread/{ticket_id}")
    editor_body(page)
    return ticket_id


@pytest.mark.issue(16555)
def test_client_can_reply_when_worktime_required(worktime_settings, admin_page: Page, client_page: Page):
    """Automates: End user can reply in the client portal when Work Time is required for replies."""
    worktime_settings(**REQUIRED_ON)
    assert read_settings(admin_page) == REQUIRED_ON
    open_client_ticket(client_page)
    expect_no_worktime_field(client_page)
    reply_text = f"portal reply {uuid.uuid4().hex[:10]}"
    type_in_editor(client_page, reply_text)
    send = send_button(client_page)
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    expect(send).to_be_enabled()
    send.click()
    expect(client_page.get_by_text(reply_text).first).to_be_visible()


@pytest.mark.issue(16555)
def test_client_empty_editor_shows_normal_prompt(worktime_settings, client_page: Page):
    """Automates: Client portal reply with an empty editor keeps Send disabled and shows the normal prompt."""
    worktime_settings(**REQUIRED_ON)
    open_client_ticket(client_page)
    send = send_button(client_page)
    expect(send).to_be_disabled()
    expect(client_page.get_by_text(TYPE_PROMPT)).to_be_visible()
    expect(client_page.locator(".replybox-hint-error")).to_have_count(0)
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)

    type_in_editor(client_page, "     ")
    expect(send).to_be_disabled()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)

    type_in_editor(client_page, "temporary text")
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    editor_body(client_page).click()
    client_page.keyboard.press("Control+A")
    client_page.keyboard.press("Backspace")
    expect(send).to_be_disabled()
    expect(client_page.get_by_text(TYPE_PROMPT)).to_be_visible()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)


@pytest.mark.issue(16555)
def test_client_reply_when_worktime_not_required(worktime_settings, client_page: Page):
    """Automates: Client portal reply is unaffected when 'Make Worktime field required' is No."""
    worktime_settings(additional=1, require_thread_worktime=0,
                      show_worktime_type_field=1, require_worktime_type_field=1)
    open_client_ticket(client_page)
    expect_no_worktime_field(client_page)
    reply_text = f"portal check {uuid.uuid4().hex[:10]}"
    type_in_editor(client_page, reply_text)
    send = send_button(client_page)
    expect(send).to_be_enabled()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    send.click()
    expect(client_page.get_by_text(reply_text).first).to_be_visible()


@pytest.mark.issue(16555)
def test_agent_reply_still_requires_worktime(worktime_settings, agent_page: Page):
    """Automates: Agent reply still requires Work Time when the setting is Yes (regression)."""
    worktime_settings(**AGENT_REQUIRED)
    open_agent_ticket(agent_page)
    panel = agent_page.get_by_role("group", name="Work Time")
    expect(panel).to_be_visible()
    expect(panel.locator(".wtp-required")).to_have_text("*")
    expect(panel.get_by_label("Hrs", exact=True)).to_be_visible()
    expect(panel.get_by_label("Mins", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="Done")).to_be_visible()

    reply_text = f"agent reply {uuid.uuid4().hex[:10]}"
    type_in_editor(agent_page, reply_text)
    send = send_button(agent_page)
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_be_visible()
    expect(send).to_be_disabled()
    panel.get_by_label("Mins", exact=True).fill("1")
    panel.get_by_role("button", name="Done").click()
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    expect(send).to_be_enabled()
    send.click()
    expect(agent_page.get_by_text(reply_text).first).to_be_visible()


@pytest.mark.issue(16555)
def test_agent_internal_note_still_requires_worktime(worktime_settings, agent_page: Page):
    """Automates: Agent internal note still requires Work Time when the setting is Yes (regression)."""
    worktime_settings(**AGENT_REQUIRED)
    open_agent_ticket(agent_page)
    agent_page.get_by_role("button", name="Reply", exact=True).first.click()
    agent_page.get_by_text(re.compile(r"^Internal note$", re.IGNORECASE)).first.click()
    panel = agent_page.get_by_role("group", name="Work Time")
    expect(panel).to_be_visible()
    expect(panel.get_by_label("Hrs", exact=True)).to_be_visible()
    expect(panel.get_by_label("Mins", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="Done")).to_be_visible()

    note_text = f"agent note {uuid.uuid4().hex[:10]}"
    type_in_editor(agent_page, note_text)
    send = send_button(agent_page)
    expect(send).to_be_disabled()
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_be_visible()
    panel.get_by_label("Hrs", exact=True).fill("1")
    panel.get_by_label("Mins", exact=True).fill("0")
    panel.get_by_role("button", name="Done").click()
    expect(send).to_be_enabled()
    send.click()
    expect(agent_page.get_by_text(note_text).first).to_be_visible()


@pytest.mark.issue(16555)
def test_client_reply_when_only_type_required(worktime_settings, admin_page: Page, client_page: Page):
    """Automates: Client portal reply works when only 'Make Worktime Type field required' is Yes."""
    settings = dict(additional=1, require_thread_worktime=0,
                    show_worktime_type_field=1, require_worktime_type_field=1)
    worktime_settings(**settings)
    assert read_settings(admin_page) == settings
    open_client_ticket(client_page)
    expect_no_worktime_field(client_page)
    expect(client_page.get_by_role("button", name="Worktime type")).to_have_count(0)
    reply_text = f"portal type check {uuid.uuid4().hex[:10]}"
    type_in_editor(client_page, reply_text)
    send = send_button(client_page)
    expect(send).to_be_enabled()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    send.click()
    expect(client_page.get_by_text(reply_text).first).to_be_visible()


@pytest.mark.issue(16555)
def test_required_worktime_ignored_when_reply_tracking_off(worktime_settings, agent_page: Page, client_page: Page):
    """Automates: Required Work Time is not enforced when reply time tracking is switched off."""
    worktime_settings(additional=0, require_thread_worktime=1,
                      show_worktime_type_field=0, require_worktime_type_field=0)

    agent_ticket_id = open_ticket_id(agent_page, "/api/agent/ticket-list")
    response = agent_page.request.get(f"/api/agent/action-list?ticket_id={agent_ticket_id}")
    assert response.ok, response.text()
    actions = response.json()["data"]["actions"]
    assert actions["show_thread_worktime"] is False
    assert actions["require_thread_worktime"] is True

    open_client_ticket(client_page)
    type_in_editor(client_page, f"portal off check {uuid.uuid4().hex[:8]}")
    expect(send_button(client_page)).to_be_enabled()
    expect(client_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)

    agent_page.goto(f"/thread/{agent_ticket_id}")
    editor_body(agent_page)
    expect(agent_page.get_by_role("group", name="Work Time")).to_have_count(0)
    reply_text = f"agent off check {uuid.uuid4().hex[:10]}"
    type_in_editor(agent_page, reply_text)
    send = send_button(agent_page)
    expect(send).to_be_enabled()
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    send.click()
    expect(agent_page.get_by_text(reply_text).first).to_be_visible()


@pytest.mark.issue(16555)
def test_agent_worktime_boundary(worktime_settings, agent_page: Page):
    """Automates: Agent Work Time boundary: 0 minutes is refused, 1 minute is accepted."""
    worktime_settings(**AGENT_REQUIRED)
    open_agent_ticket(agent_page)
    type_in_editor(agent_page, f"agent boundary {uuid.uuid4().hex[:8]}")
    send = send_button(agent_page)
    expect(send).to_be_disabled()
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_be_visible()

    panel = agent_page.get_by_role("group", name="Work Time")
    hours = panel.get_by_label("Hrs", exact=True)
    minutes = panel.get_by_label("Mins", exact=True)
    done = panel.get_by_role("button", name="Done")
    hours.fill("0")
    minutes.fill("00")
    expect(done).to_be_disabled()
    expect(send).to_be_disabled()

    minutes.fill("")
    minutes.press_sequentially("ab")
    expect(minutes).not_to_have_value(re.compile(r"[A-Za-z]"))
    expect(done).to_be_disabled()
    expect(send).to_be_disabled()

    minutes.fill("1")
    done.click()
    expect(send).to_be_enabled()
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)


@pytest.mark.issue(16555)
def test_agent_replying_from_client_portal_not_asked_for_worktime(worktime_settings, agent_page: Page):
    """Automates: Agent account replying from the client portal is not asked for Work Time."""
    worktime_settings(**REQUIRED_ON)
    rows = ticket_rows(agent_page, "/api/client/ticket-list")
    if not rows:
        pytest.skip("the agent account is not the requester of any ticket in the client portal")
    agent_page.goto("/mytickets")
    ticket_id = open_ticket_id(agent_page, "/api/client/ticket-list")
    agent_page.goto(f"/check-ticket/{ticket_id}")
    editor_body(agent_page)
    expect_no_worktime_field(agent_page)
    reply_text = f"agent portal reply {uuid.uuid4().hex[:10]}"
    type_in_editor(agent_page, reply_text)
    send = send_button(agent_page)
    expect(send).to_be_enabled()
    expect(agent_page.get_by_text(WORKTIME_ERROR)).to_have_count(0)
    send.click()
    expect(agent_page.get_by_text(reply_text).first).to_be_visible()
