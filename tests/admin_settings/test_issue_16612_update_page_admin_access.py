import re
import json

import pytest
from playwright.sync_api import Page, expect


UPDATE_PAGE = "/admin/check-updates"
JOB_SCHEDULER_PAGE = "/admin/job-scheduler"
UPDATE_ENTRY_NAME = re.compile(r"(system|application)\s+updates?", re.I)


def _json(response):
    try:
        return response.json()
    except Exception:
        return json.loads(response.text())


def _xsrf_headers(page: Page) -> dict:
    """Headers Laravel's web middleware accepts for a state-changing call from the signed-in session."""
    headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    for cookie in page.context.cookies():
        if cookie.get("name") == "XSRF-TOKEN":
            value = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
            headers["X-XSRF-TOKEN"] = value
    return headers


def _cron_jobs(page: Page) -> dict:
    response = page.request.get("/api/admin/get-cron-setting")
    assert response.ok, f"api/admin/get-cron-setting returned {response.status}"
    jobs = (_json(response).get("data") or {}).get("job_list") or []
    return {job["job"]: job for job in jobs if isinstance(job, dict) and "job" in job}


def _patch_cron(page: Page, job_list: dict):
    return page.request.post(
        "/api/admin/update-cron-setting",
        data={"_method": "PATCH", "job_list": job_list},
        headers=_xsrf_headers(page),
    )


def _job_payload(job: dict) -> dict:
    raw = str(job.get("value") or "")
    parts = raw.split(",", 1)
    payload = {"value": parts[0], "active": 1 if job.get("active") in (1, True, "1") else 0}
    if parts[0] == "dailyAt" and len(parts) == 2:
        payload["time"] = parts[1]
    return payload


def _pending_update_count(page: Page) -> int:
    response = page.request.get("/auto-update/notification")
    if not response.ok:
        return 0
    data = _json(response).get("data") or {}
    return int(data.get("count") or 0)


@pytest.mark.issue(16612)
def test_admin_navigation_has_entry_for_update_page(admin_page: Page):
    """Automates: 'Admin panel navigation has a permanent entry for the Application Updates page,
    even with no update pending' (API step). Fails until the admin panel navigation links to check-updates."""
    response = admin_page.request.get("/api/admin/navigation")
    assert response.ok, f"api/admin/navigation returned {response.status}"
    body = response.text()
    assert "check-updates" in body, (
        "The admin panel navigation has no entry pointing to the update page (check-updates)"
    )


@pytest.mark.issue(16612)
def test_admin_panel_entry_opens_update_page_without_pending_update(admin_page: Page):
    """Automates: 'Admin panel navigation has a permanent entry for the Application Updates page,
    even with no update pending', steps 1 to 3 (no navbar icon, the entry exists, clicking it opens the page)."""
    admin_page.goto("/admin")
    navbar_icon = admin_page.get_by_role("button", name="Application Updates")
    if _pending_update_count(admin_page) == 0:
        expect(navbar_icon).to_have_count(0)

    entry = admin_page.get_by_role("link", name=UPDATE_ENTRY_NAME).first
    expect(entry).to_be_visible()
    entry.click()

    expect(admin_page).to_have_url(re.compile(r"/admin/check-updates"))
    expect(admin_page.get_by_role("heading", name="Application Updates")).to_be_visible()
    expect(admin_page.get_by_role("heading", name="Plugin updates")).to_be_visible()


@pytest.mark.issue(16612)
def test_update_page_opens_directly_and_shows_refresh(admin_page: Page):
    """Automates: 'Update page can be opened at any time by URL and the update check can be run by hand',
    steps 1 and 5 (the page opens without a pending update and is never empty)."""
    admin_page.goto(UPDATE_PAGE)
    expect(admin_page.get_by_role("heading", name="Application Updates")).to_be_visible()
    expect(admin_page.get_by_role("heading", name="Plugin updates")).to_be_visible()
    expect(admin_page.get_by_role("button", name="Refresh").first).to_be_visible()


@pytest.mark.issue(16612)
def test_manual_check_for_updates_shows_a_result(admin_page: Page):
    """Automates: 'Update page can be opened at any time by URL and the update check can be run by hand',
    steps 2 to 4 (clicking Refresh runs api/check-updates and shows a result)."""
    admin_page.goto(UPDATE_PAGE)
    expect(admin_page.get_by_role("heading", name="Application Updates")).to_be_visible()

    refresh = admin_page.get_by_role("button", name="Refresh").first
    expect(refresh).to_be_enabled()
    with admin_page.expect_response(re.compile(r"/api/check-updates")) as resp_info:
        refresh.click()
    response = resp_info.value
    assert response.ok, f"api/check-updates returned {response.status}"

    payload = _json(response)
    details = payload.get("message") or {}
    assert "current" in details and "latest" in details, f"unexpected payload: {payload}"

    up_to_date = admin_page.get_by_text("You are already running the latest version.")
    update_tile = admin_page.locator("#latest_version_value")
    expect(up_to_date.or_(update_tile)).to_be_visible()

    if details["current"] == details["latest"]:
        expect(up_to_date).to_be_visible()
    else:
        expect(update_tile).to_have_text(str(details["latest"]))
        expect(admin_page.locator("#current_version_value")).to_have_text(str(details["current"]))
        expect(admin_page.get_by_role("button", name="Update", exact=True)).to_be_visible()


@pytest.mark.issue(16612)
def test_refresh_button_spins_and_is_disabled_while_checking(admin_page: Page):
    """Automates: 'Update page can be opened at any time by URL and the update check can be run by hand',
    step 2 (the icon spins and the Refresh button is disabled until the check finishes)."""
    admin_page.goto(UPDATE_PAGE)
    refresh = admin_page.get_by_role("button", name="Refresh").first
    expect(refresh).to_be_enabled()

    held = []
    admin_page.route(re.compile(r"/api/check-updates"), lambda route: held.append(route))
    try:
        refresh.click()
        expect(refresh).to_be_disabled()
        expect(refresh.locator(".animate-spin")).to_have_count(1)
        for _ in range(100):
            if held:
                break
            admin_page.evaluate("() => new Promise(r => requestAnimationFrame(() => r(true)))")
        assert held, "Clicking Refresh did not send api/check-updates"
    finally:
        admin_page.unroute(re.compile(r"/api/check-updates"))
        for route in held:
            route.continue_()

    expect(refresh).to_be_enabled()
    expect(refresh.locator(".animate-spin")).to_have_count(0)


@pytest.mark.issue(16612)
def test_update_page_after_reload_is_never_empty(admin_page: Page):
    """Automates: 'Update page can be opened at any time by URL and the update check can be run by hand',
    step 5 (after a reload the section shows the hint or a result, never an empty area)."""
    admin_page.goto(UPDATE_PAGE)
    admin_page.reload()
    expect(admin_page.get_by_role("heading", name="Application Updates")).to_be_visible()

    hint = admin_page.get_by_text("Click the refresh button to check for updates.")
    up_to_date = admin_page.get_by_text("You are already running the latest version.")
    update_tile = admin_page.locator("#latest_version_value")
    expect(hint.or_(up_to_date).or_(update_tile).first).to_be_visible()


@pytest.mark.issue(16612)
def test_scheduled_jobs_does_not_offer_update_check_setting(admin_page: Page):
    """Automates: 'Update-check cron job no longer appears in Scheduled Jobs and runs once a day' (API step).
    Fails while the 'check-updates' job is still listed as an editable scheduled job."""
    response = admin_page.request.get("/api/admin/get-cron-setting")
    assert response.ok, f"api/admin/get-cron-setting returned {response.status}"
    payload = _json(response)
    data = payload.get("data") or {}
    jobs = data.get("job_list") or []
    listed = [job.get("job") for job in jobs if isinstance(job, dict)]
    assert "check-updates" not in listed, (
        "The 'Check system updates' job is still offered in Scheduled Jobs"
    )


@pytest.mark.issue(16612)
def test_scheduled_jobs_page_has_no_update_check_row_and_still_saves(admin_page: Page):
    """Automates: 'Update-check cron job no longer appears in Scheduled Jobs and runs once a day',
    steps 1, 2 and 5 (no 'Check system updates' card; saving the page still succeeds)."""
    admin_page.goto(JOB_SCHEDULER_PAGE)
    save = admin_page.get_by_role("button", name="Save")
    expect(save).to_be_visible()

    job_names = admin_page.locator(".job-name")
    expect(job_names.first).to_be_visible()
    expect(job_names.filter(has_text=re.compile(r"^\s*Check system updates\s*$"))).to_have_count(0)

    with admin_page.expect_response(re.compile(r"/api/admin/update-cron-setting")) as resp_info:
        save.click()
    assert resp_info.value.ok, f"Saving Scheduled Jobs returned {resp_info.value.status}"
    expect(admin_page.get_by_text("Job scheduler updated successfully.")).to_be_visible()


@pytest.mark.issue(16612)
def test_api_cannot_change_update_check_schedule(admin_page: Page):
    """Automates: 'API cannot change the update-check schedule once the setting is hidden',
    steps 1, 3 and 4 (both PATCH calls leave the job unchanged; the other jobs keep their values)."""
    before = _cron_jobs(admin_page)
    original = before.get("check-updates")
    others_before = {name: _job_payload(job) for name, job in before.items() if name != "check-updates"}

    try:
        first = _patch_cron(admin_page, {"check-updates": {"value": "everyMinute", "active": 0}})
        second = _patch_cron(admin_page, {"check-updates": {"value": "dailyAt", "time": "25:99", "active": 1}})
        assert second.status >= 400 or second.ok, f"unexpected status {second.status}"
        assert first.status >= 400 or first.ok, f"unexpected status {first.status}"

        after = _cron_jobs(admin_page)
        others_after = {name: _job_payload(job) for name, job in after.items() if name != "check-updates"}
        assert others_after == others_before, "Other scheduled jobs changed"

        changed = after.get("check-updates")
        if changed is not None:
            assert _job_payload(changed) == {"value": "daily", "active": 1}, (
                f"The update-check schedule was changed through the API: {changed.get('value')}, active={changed.get('active')}"
            )
        assert changed is None, "The 'Check system updates' job is still listed in Scheduled Jobs"

        admin_page.goto(JOB_SCHEDULER_PAGE)
        expect(admin_page.get_by_role("button", name="Save")).to_be_visible()
        expect(admin_page.locator(".job-name").filter(has_text=re.compile(r"^\s*Check system updates\s*$"))).to_have_count(0)
    finally:
        if original is not None:
            _patch_cron(admin_page, {"check-updates": _job_payload(original)})


@pytest.mark.issue(16612)
def test_agent_cannot_open_update_page(agent_page: Page):
    """Automates: 'Non-admin users cannot open the update page or see its navigation entry', step 1."""
    agent_page.goto(UPDATE_PAGE)
    expect(agent_page.get_by_role("heading", name="Plugin updates")).to_have_count(0)
    expect(agent_page.get_by_role("heading", name="Application Updates")).to_have_count(0)


@pytest.mark.issue(16612)
def test_agent_navigation_has_no_update_entry(agent_page: Page):
    """Automates: 'Non-admin users cannot open the update page or see its navigation entry', step 2."""
    response = agent_page.request.get("/api/agent/navigation")
    assert response.ok, f"api/agent/navigation returned {response.status}"
    assert "check-updates" not in response.text(), "The agent navigation links to the update page"

    agent_page.goto("/agent")
    expect(agent_page.get_by_role("link", name=UPDATE_ENTRY_NAME)).to_have_count(0)


@pytest.mark.issue(16612)
def test_client_cannot_open_update_page(client_page: Page):
    """Automates: 'Non-admin users cannot open the update page or see its navigation entry', step 4."""
    client_page.goto(UPDATE_PAGE)
    expect(client_page.get_by_role("heading", name="Plugin updates")).to_have_count(0)
    expect(client_page.get_by_role("heading", name="Application Updates")).to_have_count(0)


@pytest.mark.issue(16612)
def test_visitor_is_sent_to_login_from_update_page(page: Page):
    """Automates: 'Non-admin users cannot open the update page or see its navigation entry', step 5."""
    page.goto(UPDATE_PAGE)
    expect(page).to_have_url(re.compile(r"login"))
    expect(page.get_by_role("heading", name="Application Updates")).to_have_count(0)
