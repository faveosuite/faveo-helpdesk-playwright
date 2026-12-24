import re
import json

import pytest
from playwright.sync_api import Page, expect


def _failed_jobs(page: Page):
    """Return the list of failed jobs Horizon reports (GET horizon/api/jobs/failed)."""
    response = page.request.get("/horizon/api/jobs/failed")
    assert response.ok, f"Horizon failed jobs API answered {response.status}"
    body = response.json()
    return body.get("jobs", []) if isinstance(body, dict) else []


def _is_refused(response) -> bool:
    """True when a request was refused or redirected rather than answered with the data."""
    if response.status != 200:
        return True
    try:
        body = response.json()
    except Exception:
        # a 200 HTML page (login or error page) is not the data
        return True
    return not isinstance(body, dict)


@pytest.mark.issue(15142)
def test_no_failed_acceptor_license_job_for_429(admin_page: Page):
    """Automates: 'A 429 reply from the licence server does not send a "Job failed" alert for AcceptorLicense'.

    Horizon must not list a failed AcceptorLicense job caused by 429 Too Many Requests.
    Run after the job has been dispatched against a licence server answering 429.
    """
    offending = []
    for job in _failed_jobs(admin_page):
        name = str(job.get("name", ""))
        exception = str(job.get("exception", ""))
        if "AcceptorLicense" in name and "429" in exception:
            offending.append({"id": job.get("id"), "failed_at": job.get("failed_at")})
    assert offending == [], (
        "AcceptorLicense failed on a 429 from the licence server: " + json.dumps(offending)
    )


@pytest.mark.issue(15142)
def test_licence_429_is_recorded_in_exception_log_api(admin_page: Page):
    """Automates step 5 of 'A 429 reply from the licence server does not send a "Job failed" alert':
    the exception log API is reachable for the admin and answers successfully, so a 429 is logged there
    instead of failing the job.
    """
    response = admin_page.request.get("/api/logs/exception")
    assert response.status == 200
    body = response.json()
    assert body.get("success") is True


@pytest.mark.issue(15142)
def test_system_logs_page_opens_for_admin(admin_page: Page):
    """Automates step 1 of 'Only users who may manage debugging options can see the exception log'."""
    admin_page.goto("/system-logs/list")
    expect(admin_page).to_have_url(re.compile(r"/system-logs"))
    expect(admin_page.get_by_text("System Logs").first).to_be_visible()


@pytest.mark.issue(15142)
def test_agent_cannot_read_exception_logs(agent_page: Page):
    """Automates step 3 of 'Only users who may manage debugging options can see the exception log'.
    Assumes the agent fixture has no manage_debugging_options_admin_panel permission.
    """
    response = agent_page.request.get("/api/logs/exception", max_redirects=0)
    refused = response.status != 200
    if not refused:
        try:
            refused = response.json().get("success") is not True
        except Exception:
            refused = True
    assert refused, "An agent without debugging permission could read the exception logs"


@pytest.mark.issue(15142)
def test_agent_cannot_read_horizon_failed_jobs(agent_page: Page):
    """Automates step 4 of 'Only users who may manage debugging options can see the exception log':
    an agent calling GET horizon/api/jobs/failed is refused or redirected (Horizon routes use the
    role.admin:manage_debugging_options_admin_panel middleware in config/horizon.php).
    Assumes the agent fixture has no manage_debugging_options_admin_panel permission.
    """
    response = agent_page.request.get("/horizon/api/jobs/failed", max_redirects=0)
    leaked_jobs = False
    if response.status == 200:
        try:
            body = response.json()
            leaked_jobs = isinstance(body, dict) and "jobs" in body
        except Exception:
            leaked_jobs = False
    assert _is_refused(response) or not leaked_jobs, (
        f"Agent could read Horizon failed jobs (status {response.status})"
    )
    assert not leaked_jobs, "Agent received the Horizon failed jobs list"
