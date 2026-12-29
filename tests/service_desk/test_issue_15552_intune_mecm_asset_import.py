"""Issue 15552 - SD: Microsoft Intune & MECM integration.

The integration itself does not exist yet, so its screens and labels are unknown.
These tests cover what is around it and must keep working: Service Desk CSV Asset
Import, and the RMM installer's GPO / SCCM / Intune MSI. A placeholder for the new
settings screen is skipped until the feature ships.
"""
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

ASSET_IMPORT_PATH = "/admin/service-desk/asset-importer/settings"
RMM_DEPLOYMENT_PATH = "/admin/rmm/settings/deployment"


def _csrf_headers(page: Page) -> dict:
    """Headers the RMM screens send with write calls (see RMM api.js)."""
    token = page.locator('meta[name="csrf-token"]').get_attribute("content") or ""
    return {
        "X-CSRF-TOKEN": token,
        "Accept": "application/json",
        "X-Requested-With": "XMLHttpRequest",
    }


@pytest.mark.issue(15552)
def test_asset_import_page_still_renders(admin_page: Page):
    """Automates 'Regression: CSV Asset Import still works', step 1."""
    admin_page.goto(ASSET_IMPORT_PATH)
    expect(admin_page.get_by_role("heading", name="Upload Spreadsheet")).to_be_visible()
    expect(admin_page.locator("#import_file")).to_be_attached()
    expect(admin_page.get_by_text("Import file")).to_be_visible()
    expect(admin_page.get_by_text("Asset type").first).to_be_visible()
    expect(admin_page.locator("#upload-btn")).to_be_visible()
    expect(admin_page.locator("#upload-btn")).to_have_text(re.compile(r"Upload"))


@pytest.mark.issue(15552)
def test_asset_import_upload_without_file_stays_on_upload(admin_page: Page):
    """Automates 'Regression: CSV Asset Import still works', step 2 (empty input)."""
    admin_page.goto(ASSET_IMPORT_PATH)
    heading = admin_page.get_by_role("heading", name="Upload Spreadsheet")
    expect(heading).to_be_visible()
    admin_page.locator("#upload-btn").click()
    # With no file the importer must not move on to the mapping step.
    expect(heading).to_be_visible()
    expect(admin_page.locator("#import_file")).to_be_attached()


@pytest.mark.issue(15552)
def test_asset_import_missing_file_shows_required_error(admin_page: Page):
    """Automates 'Regression: CSV Asset Import still works', step 2: the missing-file error.

    SdImportCsvUploadRequest answers 412 with 'Spreadsheet file is required.',
    which SdImporter shows in its alert. Needs a queue driver other than 'sync'.
    """
    admin_page.goto(ASSET_IMPORT_PATH)
    heading = admin_page.get_by_role("heading", name="Upload Spreadsheet")
    expect(heading).to_be_visible()
    with admin_page.expect_response(lambda r: "service-desk/asset-upload-csv" in r.url) as resp_info:
        admin_page.locator("#upload-btn").click()
    assert resp_info.value.status == 412, resp_info.value.text()
    expect(admin_page.get_by_text("Spreadsheet file is required.")).to_be_visible()
    expect(heading).to_be_visible()


@pytest.mark.issue(15552)
def test_asset_import_upload_csv_reaches_mapping(admin_page: Page):
    """Automates 'Regression: CSV Asset Import still works', step 3.

    Uploads a uniquely named CSV and checks that the mapping step opens. The
    test stops before Import, so no assets are created.
    """
    suffix = uuid.uuid4().hex[:8]
    csv_body = (
        "Name,Asset Type,Serial\n"
        f"qa-15552-device-{suffix},Desktop,SN-{suffix}\n"
    ).encode("utf-8")
    admin_page.goto(ASSET_IMPORT_PATH)
    heading = admin_page.get_by_role("heading", name="Upload Spreadsheet")
    expect(heading).to_be_visible()
    admin_page.locator("#import_file").set_input_files(
        {
            "name": f"qa-15552-{suffix}.csv",
            "mimeType": "text/csv",
            "buffer": csv_body,
        }
    )
    admin_page.locator("#upload-btn").click()
    # The upload block is rendered with v-if="!uploaded"; it goes away once the
    # mapper is shown.
    expect(heading).to_be_hidden(timeout=20000)
    expect(admin_page.locator("#upload-btn")).to_have_count(0)


@pytest.mark.issue(15552)
def test_asset_import_upload_success_message_and_mapping_columns(admin_page: Page):
    """Automates 'Regression: CSV Asset Import still works', step 3: the success message and
    the System Fields / CSV Fields mapping headings. Stops before Import.
    """
    suffix = uuid.uuid4().hex[:8]
    csv_body = (
        "Name,Asset Type,Serial\n"
        f"qa-15552-map-{suffix},Desktop,SN-{suffix}\n"
    ).encode("utf-8")
    admin_page.goto(ASSET_IMPORT_PATH)
    expect(admin_page.get_by_role("heading", name="Upload Spreadsheet")).to_be_visible()
    admin_page.locator("#import_file").set_input_files(
        {"name": f"qa-15552-map-{suffix}.csv", "mimeType": "text/csv", "buffer": csv_body}
    )
    with admin_page.expect_response(lambda r: "service-desk/asset-upload-csv" in r.url) as resp_info:
        admin_page.locator("#upload-btn").click()
    response = resp_info.value
    assert response.status == 200, response.text()
    body = response.json()
    assert body.get("data", {}).get("import_id"), body
    expect(admin_page.get_by_text("File Uploaded Successfully")).to_be_visible()
    expect(admin_page.get_by_text("System Fields", exact=True)).to_be_visible(timeout=20000)
    expect(admin_page.get_by_text("CSV Fields", exact=True)).to_be_visible()


@pytest.mark.issue(15552)
def test_service_desk_enabled_endpoint_responds(admin_page: Page):
    """Supports all cases: Service Desk, which the integration builds on, reports its status."""
    response = admin_page.request.get("/api/service-desk/is-enabled")
    assert response.status == 200, response.text()


@pytest.mark.issue(15552)
def test_rmm_install_dialog_offers_gpo_sccm_intune_msi(admin_page: Page):
    """Automates 'Regression: the RMM agent installer still offers the GPO / SCCM / Intune MSI'.

    Creates a uniquely labelled deployment link, opens its install dialog,
    expands the GPO options, checks the msiexec command and the downloaded
    file name, then deletes the link. Requires the GPO MSI to be built on the
    server (Deployment Links readiness).
    """
    label = f"qa-15552-{uuid.uuid4().hex[:8]}"
    admin_page.goto(RMM_DEPLOYMENT_PATH)
    expect(admin_page.get_by_role("heading", name="RMM Deployment Links")).to_be_visible()
    headers = _csrf_headers(admin_page)
    created = admin_page.request.post(
        "/api/rmm/deployment-links", data={"label": label}, headers=headers
    )
    assert created.status == 201, created.text()
    link_uuid = created.json().get("data", {}).get("uuid")
    assert link_uuid, created.text()
    try:
        admin_page.reload()
        install_btn = admin_page.locator(
            f'button[data-action="showDeployLink"][data-label="{label}"]'
        )
        expect(install_btn).to_be_visible(timeout=20000)
        install_btn.click()

        tabs = admin_page.locator("#deploy-tabs")
        expect(tabs.get_by_role("button", name="Windows")).to_be_visible()
        expect(tabs.get_by_role("button", name="Linux")).to_be_visible()
        expect(tabs.get_by_role("button", name="macOS")).to_be_visible()

        admin_page.get_by_text("More options (silent / GPO / SCCM)").click()
        expect(admin_page.get_by_text("GPO / SCCM / Intune", exact=True)).to_be_visible()
        expect(
            admin_page.get_by_text(
                re.compile(r'msiexec /i FaveoRMM-GPO\.msi /qn SERVERURL="[^"]+" TOKEN="[^"]+"')
            )
        ).to_be_visible()

        with admin_page.expect_download() as download_info:
            admin_page.get_by_role("link", name="Download GPO MSI").click()
        filename = download_info.value.suggested_filename
        assert re.match(r"^FaveoRMM-GPO.*\.msi$", filename), filename
    finally:
        admin_page.request.delete(f"/api/rmm/deployment-links/{link_uuid}", headers=headers)


@pytest.mark.issue(15552)
@pytest.mark.skip(reason="Intune/MECM settings screen not built yet; set its path and labels when it ships")
def test_agent_cannot_open_intune_settings(agent_page: Page):
    """Automates 'Only users with permission can manage the Intune/MECM integration', step 1."""
    agent_page.goto("/admin/service-desk/intune")
    expect(agent_page.get_by_text(re.compile(r"permission|403|denied", re.I)).first).to_be_visible()
