import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

# The failure test needs a server whose download from the update store is
# throttled or cut short (see the test case precondition). It changes the
# installation, so it runs only when the environment says it is prepared.
FAILURE_ENV = os.environ.get("FAVEO_UPDATE_FAILURE_ENV", "")

STEP_TIMEOUT_MS = 15 * 60 * 1000


@pytest.mark.issue(16563)
def test_files_step_fails_when_update_download_is_incomplete(admin_page: Page):
    """Automates: Core update: Replace Files step fails when the update file download is cut short."""
    if FAILURE_ENV != "incomplete_download":
        pytest.skip("Needs a server whose update download is cut short (FAVEO_UPDATE_FAILURE_ENV=incomplete_download)")

    page = admin_page
    page.goto("/admin/check-updates")
    expect(page.get_by_text("Application Updates").first).to_be_visible()

    page.get_by_role("button", name=re.compile(r"^\s*Update\s*$")).click()
    page.get_by_role("button", name=re.compile("Proceed to Backup Config")).click()
    page.get_by_label("Skip backup").check()
    page.locator("#backup_config_start").click()

    expect(page).to_have_url(re.compile(r"/admin/update-progress/[0-9a-f-]+"), timeout=60_000)
    process_id = page.url.rstrip("/").split("/")[-1]

    completed = page.get_by_text("Update Completed Successfully")
    stopped = page.get_by_role("alert").filter(has_text="The update stopped before it finished")
    expect(completed.or_(stopped)).to_be_visible(timeout=STEP_TIMEOUT_MS)

    # While the bug exists the run reports success although no new files arrived.
    expect(completed).not_to_be_visible()
    files_row = page.locator("li").filter(has_text="Replace Files")
    expect(files_row.get_by_text("Failed", exact=True)).to_be_visible()
    expect(page.locator("li").filter(has_text="Update Database").get_by_text("Pending", exact=True)).to_be_visible()

    status = page.request.get(f"/update/process/{process_id}/status")
    assert status.status == 200
    data = status.json()["data"]
    assert data["status"] == "failed"
    files_step = next(s for s in data["steps"] if s["key"] == "files")
    assert files_step["status"] == "failed"
    assert data["error_message"]

    # Leave the installation as it was: lift maintenance and cancel the run.
    page.on("dialog", lambda dialog: dialog.accept())
    files_row.get_by_role("button", name=re.compile("Exit maintenance & cancel")).click()


@pytest.mark.issue(16563)
def test_status_of_unknown_update_process_returns_404(admin_page: Page):
    """Automates: Status of an unknown update process returns not found (steps 1-3)."""
    missing_id = str(uuid.uuid4())
    response = admin_page.request.get(f"/update/process/{missing_id}/status")
    assert response.status == 404

    admin_page.goto(f"/admin/update-progress/{missing_id}")
    expect(admin_page.get_by_text("Failed to load update")).to_be_visible()


@pytest.mark.issue(16563)
def test_updates_page_loads_after_unknown_update_process(admin_page: Page):
    """Automates: Status of an unknown update process returns not found (step 4: the updates page still loads)."""
    missing_id = str(uuid.uuid4())
    admin_page.goto(f"/admin/update-progress/{missing_id}")
    expect(admin_page.get_by_text("Failed to load update")).to_be_visible()

    admin_page.goto("/admin/check-updates")
    expect(admin_page).to_have_url(re.compile(r"/admin/check-updates"))
    expect(admin_page.get_by_text("Application Updates").first).to_be_visible()
    expect(admin_page.get_by_text("Current Version").first).to_be_visible()
    expect(admin_page.locator("#current_version_value")).not_to_be_empty()
    expect(admin_page.get_by_text("Failed to load update")).to_have_count(0)


@pytest.mark.issue(16563)
def test_application_updates_page_still_loads(admin_page: Page):
    """Automates the page-load part of: Regression: a normal core update still completes."""
    admin_page.goto("/admin/check-updates")
    expect(admin_page.get_by_text("Application Updates").first).to_be_visible()
    expect(admin_page.get_by_text("Current Version").first).to_be_visible()
    expect(admin_page.locator("#current_version_value")).not_to_be_empty()
