import re
import pytest
from playwright.sync_api import Page, expect

FIELD_LABEL = "Only allow the following file types"
SECURITY_MSG = re.compile(r"not permitted due to security restrictions", re.I)


def _open_file_settings(page: Page):
    page.goto("/file-system-settings")
    expect(page.get_by_role("heading", name="File Settings")).to_be_visible()
    field = page.get_by_label(FIELD_LABEL)
    expect(field).to_be_visible()
    return field


def _saved_allowed_files(page: Page) -> str:
    resp = page.request.get("file-system-settings-values")
    expect(resp).to_be_ok()
    return resp.json()["data"]["allowed_files"]


@pytest.mark.issue(14391)
@pytest.mark.parametrize("value", ["pdf,php", "pdf,phtml", "pdf,phar", "pdf,html", "pdf,svg", "pdf,PHP5"])
def test_file_settings_refuses_script_and_markup_extensions(admin_page: Page, value):
    """Automates: File Settings refuses markup and script extensions in 'Only allow the following file types'."""
    before = _saved_allowed_files(admin_page)
    field = _open_file_settings(admin_page)
    field.fill(value)
    admin_page.get_by_role("button", name="Submit").click()
    expect(admin_page.get_by_text(SECURITY_MSG).first).to_be_visible()
    assert _saved_allowed_files(admin_page) == before


@pytest.mark.issue(14391)
def test_agent_without_permission_cannot_read_file_settings(agent_page: Page):
    """Automates: An agent without the file system permission cannot change the allowed file types."""
    resp = agent_page.request.get("file-system-settings-values", max_redirects=0)
    expect(resp).not_to_be_ok()
    agent_page.goto("/file-system-settings")
    expect(agent_page.get_by_label(FIELD_LABEL)).to_have_count(0)


@pytest.mark.issue(14391)
def test_ordinary_file_types_are_still_saved(admin_page: Page):
    """Automates the regression check: an ordinary document and image list is still accepted by File Settings."""
    before = _saved_allowed_files(admin_page)
    field = _open_file_settings(admin_page)
    try:
        field.fill("pdf,png,jpg,docx,txt")
        admin_page.get_by_role("button", name="Submit").click()
        expect(admin_page.get_by_text("Successfully saved").first).to_be_visible()
        assert _saved_allowed_files(admin_page) == "pdf,png,jpg,docx,txt"
    finally:
        field = _open_file_settings(admin_page)
        field.fill(before)
        admin_page.get_by_role("button", name="Submit").click()
        expect(admin_page.get_by_text("Successfully saved").first).to_be_visible()
