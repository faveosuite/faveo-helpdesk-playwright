import re

import pytest
from playwright.sync_api import Page, expect


HEALTH_ALERTS_PAGE = "/health-check/alerts"
HEALTH_ALERTS_API = "/health/check/alerts"
SYSTEM_ALERTS_API = "/health/system/alerts"
AGENT_DASHBOARD = "/dashboard"
LICENCE_RE = re.compile(r"licen[cs]e", re.IGNORECASE)
# an expiry date in any common form: 2027-06-30, 30/06/2027, 30-06-2027, June 30, 2027, 30 Jun 2027
DATE_RE = re.compile(
    r"\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|"
    r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4}",
    re.IGNORECASE,
)


def _alert_checks(page: Page):
    response = page.request.get(HEALTH_ALERTS_API)
    assert response.ok, f"GET {HEALTH_ALERTS_API} returned {response.status}"
    body = response.json()
    assert body.get("success") is True
    data = body.get("data") or []
    assert isinstance(data, list)
    return data


def _json_or_none(response):
    try:
        return response.json()
    except Exception:
        return None


def _assert_refused(response, what: str):
    """Refused means: not a 200 JSON answer carrying success true with data."""
    body = _json_or_none(response) if response.status == 200 else None
    granted = isinstance(body, dict) and body.get("success") is True and bool(body.get("data"))
    assert not granted, f"{what} was answered with data: {response.status} {body}"


@pytest.mark.issue(15469)
def test_health_alerts_include_offline_license_expiry_check(admin_page: Page):
    """Automates: Admins are warned in Health Alerts and in the helpdesk before the offline licence expires (steps 1 and 3).

    Health Alerts has no licence check today, so this fails until the feature adds one.
    """
    checks = _alert_checks(admin_page)
    names = [str(item.get("check", "")) for item in checks]
    assert any(LICENCE_RE.search(name) for name in names), (
        f"No licence expiry check among health alerts: {names}"
    )

    admin_page.goto(HEALTH_ALERTS_PAGE)
    expect(admin_page.get_by_role("heading", name="Health Alerts")).to_be_visible()
    expect(admin_page.get_by_role("cell", name=LICENCE_RE).first).to_be_visible()


@pytest.mark.issue(15469)
def test_health_monitor_warns_of_offline_license_expiry_with_date(admin_page: Page):
    """Automates: Admins are warned in Health Alerts and in the helpdesk before the offline licence expires (step 4).

    Needs the case's precondition: an offline licence that expires within the warning window,
    with its alert switched on in Health Alerts.
    """
    response = admin_page.request.get(SYSTEM_ALERTS_API)
    assert response.ok, f"GET {SYSTEM_ALERTS_API} returned {response.status}"
    body = response.json()
    assert body.get("success") is True
    active = body.get("data") or []
    licence_alerts = [a for a in active if LICENCE_RE.search(str(a.get("check", "")))]
    assert licence_alerts, f"No active licence expiry alert: {active}"
    assert any(DATE_RE.search(str(a.get("value") or "")) for a in licence_alerts), (
        f"Licence alert does not give the expiry date: {licence_alerts}"
    )

    admin_page.goto(AGENT_DASHBOARD)
    monitor = admin_page.get_by_role("button", name="Health Monitor")
    expect(monitor).to_be_visible()
    monitor.click()
    panel = admin_page.get_by_role("dialog", name="Needing Attention")
    expect(panel).to_be_visible()
    expect(panel).to_contain_text(LICENCE_RE)
    expect(panel).to_contain_text(DATE_RE)


@pytest.mark.issue(15469)
def test_agent_without_debugging_permission_cannot_read_health_alerts(agent_page: Page):
    """Automates: An agent without debugging permission cannot manage the licence alert (steps 1 and 2).

    Assumes the agent fixture's role does not have manage_debugging_options_admin_panel.
    """
    response = agent_page.request.get(HEALTH_ALERTS_API, max_redirects=0)
    _assert_refused(response, f"GET {HEALTH_ALERTS_API} as agent")

    agent_page.goto(HEALTH_ALERTS_PAGE)
    expect(agent_page.get_by_role("button", name="Update")).to_have_count(0)
    expect(agent_page.get_by_role("cell", name="Cron status")).to_have_count(0)


@pytest.mark.issue(15469)
def test_client_sees_no_health_or_licence_warning(client_page: Page):
    """Automates: An agent without debugging permission cannot manage the licence alert (step 4: the client sees no licence warning)."""
    response = client_page.request.get(SYSTEM_ALERTS_API, max_redirects=0)
    _assert_refused(response, f"GET {SYSTEM_ALERTS_API} as client")

    client_page.goto("/")
    expect(client_page.locator("body")).to_be_visible()
    expect(client_page.locator("#health-sidebar")).to_have_count(0)
    expect(client_page.get_by_role("dialog", name="Needing Attention")).to_have_count(0)


@pytest.mark.issue(15469)
def test_health_alerts_page_still_lists_existing_checks(admin_page: Page):
    """Automates: Regression: without an offline licence file, the existing online licence flow is unchanged (step 5)."""
    checks = _alert_checks(admin_page)
    assert len(checks) > 0, "Health Alerts returned no checks"

    admin_page.goto(HEALTH_ALERTS_PAGE)
    expect(admin_page.get_by_role("heading", name="Health Alerts")).to_be_visible()
    first_name = str(checks[0].get("check", ""))
    if first_name:
        expect(admin_page.get_by_role("cell", name=first_name).first).to_be_visible()


@pytest.mark.issue(15469)
def test_health_alerts_cron_status_listed_and_saving_succeeds(admin_page: Page):
    """Automates: Regression: without an offline licence file, the existing online licence flow is unchanged (step 5: Cron status listed, alerts can be saved).

    Saves the alerts unchanged, so the settings are left as they were found.
    """
    before = _alert_checks(admin_page)
    assert any(str(c.get("check", "")) == "Cron status" for c in before), (
        f"Cron status missing from health alerts: {[c.get('check') for c in before]}"
    )

    admin_page.goto(HEALTH_ALERTS_PAGE)
    expect(admin_page.get_by_role("heading", name="Health Alerts")).to_be_visible()
    expect(admin_page.get_by_role("cell", name="Cron status").first).to_be_visible()

    with admin_page.expect_response(
        lambda r: r.url.endswith("/api/health/alerts") and r.request.method == "POST"
    ) as saved:
        admin_page.get_by_role("button", name="Update").click()
    assert saved.value.ok, f"POST api/health/alerts returned {saved.value.status}"
    expect(admin_page.get_by_text("Health check alert saved successfully")).to_be_visible()

    after = _alert_checks(admin_page)
    before_map = {c.get("id"): (str(c.get("value")), c.get("display")) for c in before}
    after_map = {c.get("id"): (str(c.get("value")), c.get("display")) for c in after}
    assert after_map == before_map, "Saving unchanged alerts altered their values"
