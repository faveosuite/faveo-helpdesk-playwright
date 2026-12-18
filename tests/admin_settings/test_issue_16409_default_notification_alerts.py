import pytest
from playwright.sync_api import Page, expect

# These tests check the DEFAULT alert settings and so must run against a freshly
# installed instance whose "Notification Alerts" settings have not been edited.
#
# Page structure (app/Notify/views/js/components/AlertSettings.vue): each alert is an
# <li> holding a status-switch <input type="checkbox" name="<scenario>">, alert-wide
# channel buttons, and an inner <ul> with one <li> per recipient. Each recipient
# channel button has aria-label=<recipient name> and aria-pressed="true"/"false".

ALERTS_API = "/notify/api/base-alerts"
ALERTS_PAGE = "/notify/manage/alerts"


def _alerts(page: Page) -> dict:
    resp = page.request.get(ALERTS_API)
    assert resp.ok, f"GET {ALERTS_API} returned {resp.status}"
    return resp.json()["data"]


def _channels(alerts: dict, scenario: str, person_key: str):
    """Channel ids enabled for one recipient of one alert, or None if that recipient is not listed."""
    assert scenario in alerts, f"alert {scenario} not returned by {ALERTS_API}"
    for associate in alerts[scenario]["associates"]:
        if associate["name"] == person_key:
            return associate["channels"]
    return None


def _enabled_people(alerts: dict, scenario: str) -> set:
    assert scenario in alerts, f"alert {scenario} not returned by {ALERTS_API}"
    return {a["name"] for a in alerts[scenario]["associates"] if a["channels"]}


def _open_alerts_page(page: Page):
    page.goto(ALERTS_PAGE)
    expect(page.get_by_role("heading", name="Notification Alerts")).to_be_visible()


def _switch(page: Page, scenario: str):
    return page.locator(f'input[type="checkbox"][name="{scenario}"]')


def _row(page: Page, scenario: str):
    row = page.locator("main li").filter(has=_switch(page, scenario))
    expect(row).to_have_count(1)
    return row


def _recipient_buttons(row, label_selector: str, pressed=None):
    """label_selector is an attribute test such as '="Requester"' or '^="Team lead"'."""
    sel = f"ul li button[aria-label{label_selector}]"
    if pressed is not None:
        sel += f'[aria-pressed="{pressed}"]'
    return row.locator(sel)


def _all_pressed(row):
    return row.locator('ul li button[aria-pressed="true"]')


# ---------------------------------------------------------------- API checks

@pytest.mark.issue(16409)
def test_alerts_proposed_off_are_off_by_default(admin_page: Page):
    """Automates: Fresh install: 'Ticket creation alert' is off, and 'New user registration', 'Rating submitted', 'Internal changes on ticket' are off."""
    alerts = _alerts(admin_page)
    for scenario in ("ticket_created_alert", "new_user_registration_alert",
                     "ticket_rating_submitted", "internal_change"):
        assert _enabled_people(alerts, scenario) == set(), (
            f"{scenario} should be off by default but is on for {_enabled_people(alerts, scenario)}"
        )
    assert _channels(alerts, "new_user_registration_confirmation", "requester_lang_key"), (
        "Registration confirmation alert should still reach the requester"
    )


@pytest.mark.issue(16409)
def test_ticket_creation_ack_not_sent_to_organization_managers(admin_page: Page):
    """Automates: Fresh install: ticket creation acknowledgements go to Requester (and Collaborators), not Organization managers."""
    alerts = _alerts(admin_page)
    for scenario in ("ticket_created_by_agents", "ticket_created_by_clients"):
        assert _channels(alerts, scenario, "requester_lang_key"), f"{scenario} should reach the requester"
        org = _channels(alerts, scenario, "organization_managers_lang_key")
        assert not org, f"{scenario} should not reach organization managers by default"


@pytest.mark.issue(16409)
def test_reply_alerts_not_sent_to_managers_or_team_leads(admin_page: Page):
    """Automates: Fresh install: reply alerts go only to Assigned agent and Requester & Collaborators."""
    alerts = _alerts(admin_page)
    for scenario in ("ticket_reply_by_agent", "ticket_reply_by_client"):
        assert not _channels(alerts, scenario, "department_managers_lang_key"), (
            f"{scenario} should not reach department managers by default"
        )
        assert not _channels(alerts, scenario, "team_leads_lang_key"), (
            f"{scenario} should not reach team leaders by default"
        )
        assert _channels(alerts, scenario, "assigned_agent_lang_key"), f"{scenario} should reach the assigned agent"


@pytest.mark.issue(16409)
def test_assignment_alerts_limited_by_default(admin_page: Page):
    """Automates: Fresh install: assignment alerts go only to Assigned agent (agent assignment) and Team leaders (team assignment)."""
    alerts = _alerts(admin_page)
    assert _enabled_people(alerts, "ticket_assignment_agents") == {"assigned_agent_lang_key"}
    assert _enabled_people(alerts, "ticket_assignment_team") == {"team_leads_lang_key"}


@pytest.mark.issue(16409)
def test_plugin_alert_defaults_match_proposal(admin_page: Page):
    """Automates: Fresh install with ServiceDesk, Task, Thread and Contract modules: defaults match the proposed table (ServiceDesk, Task and Contract parts)."""
    alerts = _alerts(admin_page)
    servicedesk_present = "change_created_alert" in alerts
    task_present = "new_task" in alerts
    if not servicedesk_present and not task_present:
        pytest.skip("ServiceDesk and ProductivitySuite modules are not active on this instance")

    if servicedesk_present:
        for scenario in ("change_created_alert", "problem_created_alert", "release_created_alert"):
            assert _enabled_people(alerts, scenario) == set(), f"{scenario} should be off by default"
        for scenario in ("agent_assigned_to_change_agents", "note_added_to_problem_agents"):
            assert _enabled_people(alerts, scenario) == {"assigned_agent_lang_key"}, (
                f"{scenario} should reach only the assigned agent, got {_enabled_people(alerts, scenario)}"
            )
        for scenario in ("contract_approved_alert", "contract_rejected_alert"):
            assert _enabled_people(alerts, scenario) == {"contract_creator_lang_key"}, (
                f"{scenario} should reach only contract creators, got {_enabled_people(alerts, scenario)}"
            )

    if task_present:
        for scenario in ("new_task", "task_status_update"):
            assert _enabled_people(alerts, scenario) == set(), f"{scenario} should be off by default"
        assert _enabled_people(alerts, "task_assign") == {"assigned_agent_lang_key"}, (
            f"task_assign should reach only the assigned agent, got {_enabled_people(alerts, 'task_assign')}"
        )


# ---------------------------------------------------------------- page checks

@pytest.mark.issue(16409)
def test_manage_alerts_page_shows_ticket_creation_alert_off(admin_page: Page):
    """Automates: Fresh install: 'Ticket creation alert' is off for every recipient (UI check)."""
    admin_page.goto(ALERTS_PAGE)
    expect(admin_page.get_by_role("heading", name="Notification Alerts")).to_be_visible()
    expect(admin_page.get_by_text("Ticket creation alert", exact=True)).to_be_visible()
    expect(admin_page.locator('input[type="checkbox"][name="ticket_created_alert"]')).not_to_be_checked()
    expect(admin_page.locator('input[type="checkbox"][name="ticket_created_by_clients"]')).to_be_checked()


@pytest.mark.issue(16409)
def test_page_ticket_creation_alert_no_recipient_highlighted(admin_page: Page):
    """Automates: Fresh install: 'Ticket creation alert' is off for every recipient (recipient rows show no highlighted channel)."""
    _open_alerts_page(admin_page)
    row = _row(admin_page, "ticket_created_alert")
    expect(_switch(admin_page, "ticket_created_alert")).not_to_be_checked()
    # recipient rows are rendered
    expect(_recipient_buttons(row, '="Department managers"').first).to_be_visible()
    expect(_all_pressed(row)).to_have_count(0)


@pytest.mark.issue(16409)
def test_page_ticket_creation_ack_recipients(admin_page: Page):
    """Automates: Fresh install: ticket creation acknowledgements go to Requester (and Collaborators), not Organization managers (page check)."""
    _open_alerts_page(admin_page)

    row = _row(admin_page, "ticket_created_by_agents")
    expect(_switch(admin_page, "ticket_created_by_agents")).to_be_checked()
    expect(_recipient_buttons(row, '="Requester"', "true").first).to_be_visible()
    expect(_recipient_buttons(row, '="Collaborators"', "true").first).to_be_visible()
    expect(_recipient_buttons(row, '="Organization managers"').first).to_be_visible()
    expect(_recipient_buttons(row, '="Organization managers"', "true")).to_have_count(0)

    row = _row(admin_page, "ticket_created_by_clients")
    expect(_switch(admin_page, "ticket_created_by_clients")).to_be_checked()
    expect(_recipient_buttons(row, '="Requester"', "true").first).to_be_visible()
    expect(_recipient_buttons(row, '="Organization managers"', "true")).to_have_count(0)


@pytest.mark.issue(16409)
def test_page_reply_alert_recipients(admin_page: Page):
    """Automates: Fresh install: reply alerts go only to Assigned agent and Requester & Collaborators (page check)."""
    _open_alerts_page(admin_page)
    for scenario in ("ticket_reply_by_agent", "ticket_reply_by_client"):
        row = _row(admin_page, scenario)
        expect(_recipient_buttons(row, '="Department managers"').first).to_be_visible()
        expect(_recipient_buttons(row, '="Department managers"', "true")).to_have_count(0)
        # core label is "Team leaders"; prefix match also covers "Team leads"
        expect(_recipient_buttons(row, '^="Team lead"', "true")).to_have_count(0)
        expect(_recipient_buttons(row, '="Assigned agent"', "true").first).to_be_visible()

    row = _row(admin_page, "ticket_reply_by_agent")
    expect(_recipient_buttons(row, '^="Requester"', "true").first).to_be_visible()


@pytest.mark.issue(16409)
def test_page_assignment_alert_recipients(admin_page: Page):
    """Automates: Fresh install: assignment alerts go only to Assigned agent (agent assignment) and Team leaders (team assignment) (page check)."""
    _open_alerts_page(admin_page)

    row = _row(admin_page, "ticket_assignment_agents")
    expect(_recipient_buttons(row, '="Assigned agent"', "true").first).to_be_visible()
    expect(row.locator('ul li button[aria-pressed="true"]:not([aria-label="Assigned agent"])')).to_have_count(0)

    row = _row(admin_page, "ticket_assignment_team")
    expect(_recipient_buttons(row, '^="Team lead"', "true").first).to_be_visible()
    expect(row.locator('ul li button[aria-pressed="true"]:not([aria-label^="Team lead"])')).to_have_count(0)


@pytest.mark.issue(16409)
def test_page_registration_rating_internal_change_switches(admin_page: Page):
    """Automates: Fresh install: 'New user registration', 'Rating submitted' and 'Internal changes on ticket' are off; 'Registration confirmation alert' is unchanged (page check)."""
    _open_alerts_page(admin_page)

    row = _row(admin_page, "new_user_registration_alert")
    expect(_switch(admin_page, "new_user_registration_alert")).not_to_be_checked()
    expect(_recipient_buttons(row, '="Admins"').first).to_be_visible()
    expect(_recipient_buttons(row, '="Admins"', "true")).to_have_count(0)

    expect(_switch(admin_page, "ticket_rating_submitted")).not_to_be_checked()
    expect(_switch(admin_page, "internal_change")).not_to_be_checked()

    row = _row(admin_page, "new_user_registration_confirmation")
    expect(_switch(admin_page, "new_user_registration_confirmation")).to_be_checked()
    expect(_recipient_buttons(row, '="Requester"', "true").first).to_be_visible()


# ---------------------------------------------------------------- permissions

@pytest.mark.issue(16409)
def test_agent_cannot_read_alert_settings(agent_page: Page):
    """Automates: Agent without notify permission cannot read or change the alert settings."""
    resp = agent_page.request.get(ALERTS_API)
    assert "ticket_created_alert" not in resp.text(), "agent must not receive alert settings"


@pytest.mark.issue(16409)
def test_agent_refused_on_page_get_and_patch(agent_page: Page, admin_page: Page):
    """Automates: Agent without notify permission cannot read or change the alert settings (page, GET status, PATCH, admin settings unchanged)."""
    before = _alerts(admin_page)

    # page: the settings must not be rendered
    agent_page.goto(ALERTS_PAGE)
    agent_page.wait_for_load_state("networkidle")
    expect(_switch(agent_page, "ticket_created_alert")).to_have_count(0)
    expect(agent_page.get_by_text("Ticket creation alert", exact=True)).to_have_count(0)

    # GET is refused with 403 (CheckRoleAdmin)
    resp = agent_page.request.get(ALERTS_API, headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
    assert resp.status == 403, f"expected 403 for agent GET, got {resp.status}"

    # PATCH is refused with 403. The body re-sends current values so nothing would change even if accepted.
    associate = before["ticket_created_alert"]["associates"][0]
    body = {"alerts": [{"associate": associate["associate_id"],
                        "channels": [{"channel_id": c} for c in associate["channels"]]}]}
    token = agent_page.evaluate(
        "() => { const m = document.querySelector('meta[name=\"csrf-token\"]'); return m ? m.content : ''; }"
    )
    resp = agent_page.request.patch(
        ALERTS_API,
        data=body,
        headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest", "X-CSRF-TOKEN": token},
    )
    assert resp.status == 403, f"expected 403 for agent PATCH, got {resp.status}"

    after = _alerts(admin_page)
    assert after == before, "alert settings changed after the agent's refused requests"


# ---------------------------------------------------------------- regression

@pytest.mark.issue(16409)
def test_admin_can_turn_alert_on_and_back_off(admin_page: Page):
    """Automates: Regression: admin can turn a default-off alert back on and the change is saved."""
    admin_page.goto(ALERTS_PAGE)
    switch = admin_page.locator('input[type="checkbox"][name="ticket_created_alert"]')
    expect(switch).to_be_attached()
    was_on = switch.is_checked()
    slider = switch.locator("xpath=..")

    slider.click()
    expect(switch).to_be_checked(checked=not was_on)
    admin_page.locator("#submitter").click()
    expect(admin_page.get_by_text("Notify alerts updated successfully")).to_be_visible()

    admin_page.reload()
    switch = admin_page.locator('input[type="checkbox"][name="ticket_created_alert"]')
    expect(switch).to_be_checked(checked=not was_on)

    switch.locator("xpath=..").click()
    expect(switch).to_be_checked(checked=was_on)
    admin_page.locator("#submitter").click()
    expect(admin_page.get_by_text("Notify alerts updated successfully")).to_be_visible()
    admin_page.reload()
    expect(admin_page.locator('input[type="checkbox"][name="ticket_created_alert"]')).to_be_checked(checked=was_on)


@pytest.mark.issue(16409)
def test_turning_alert_on_highlights_recipient_channels(admin_page: Page):
    """Automates: Regression: admin can turn a default-off alert back on and the change is saved (channel buttons become highlighted)."""
    _open_alerts_page(admin_page)
    switch = _switch(admin_page, "ticket_created_alert")
    expect(switch).not_to_be_checked()
    row = _row(admin_page, "ticket_created_alert")
    expect(_all_pressed(row)).to_have_count(0)

    switch.locator("xpath=..").click()
    expect(switch).to_be_checked()
    # turning the alert on enables every allowed channel for every recipient
    expect(_all_pressed(row).first).to_be_visible()
    expect(row.locator('ul li button[aria-pressed="false"]')).to_have_count(0)

    admin_page.locator("#submitter").click()
    expect(admin_page.get_by_text("Notify alerts updated successfully")).to_be_visible()
    admin_page.reload()
    row = _row(admin_page, "ticket_created_alert")
    expect(_switch(admin_page, "ticket_created_alert")).to_be_checked()
    expect(_all_pressed(row).first).to_be_visible()

    # restore: turn it off and save
    _switch(admin_page, "ticket_created_alert").locator("xpath=..").click()
    expect(_switch(admin_page, "ticket_created_alert")).not_to_be_checked()
    expect(_all_pressed(row)).to_have_count(0)
    admin_page.locator("#submitter").click()
    expect(admin_page.get_by_text("Notify alerts updated successfully")).to_be_visible()
    admin_page.reload()
    expect(_switch(admin_page, "ticket_created_alert")).not_to_be_checked()
