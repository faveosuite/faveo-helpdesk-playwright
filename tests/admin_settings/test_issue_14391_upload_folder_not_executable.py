import re
import uuid

import pytest
from playwright.sync_api import Page, expect


CSRF_JS = """() => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    const m = document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]*)/);
    return {
        csrf: meta ? meta.getAttribute('content') : null,
        xsrf: m ? decodeURIComponent(m[1]) : null,
    };
}"""


def _headers(page: Page) -> dict:
    """Headers Laravel's web middleware needs for a state-changing request from the signed-in page."""
    tokens = page.evaluate(CSRF_JS)
    headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
    if tokens.get("csrf"):
        headers["X-CSRF-TOKEN"] = tokens["csrf"]
    if tokens.get("xsrf"):
        headers["X-XSRF-TOKEN"] = tokens["xsrf"]
    return headers


def _allowed_files(page: Page) -> str:
    resp = page.request.get("/file-system-settings-values", headers={"Accept": "application/json"})
    assert resp.ok, f"file-system-settings-values returned {resp.status}"
    return resp.json()["data"]["allowed_files"]


@pytest.mark.issue(14391)
def test_svg_widget_upload_is_not_rendered_inline_from_storage_url(admin_page: Page):
    """Automates: SVG with embedded script uploaded as a widget image is not rendered inline from its direct /storage URL."""
    admin_page.goto("/file-system-settings")
    expect(admin_page.get_by_role("heading", name="File Settings")).to_be_visible()
    headers = _headers(admin_page)

    name = f"xss14391{uuid.uuid4().hex[:10]}.svg"
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert('svg-14391')</script></svg>"
    upload = admin_page.request.post(
        "/file-manager/upload",
        headers=headers,
        multipart={
            "files[]": {"name": name, "mimeType": "image/svg+xml", "buffer": svg},
            "type": "widget",
            "files_count": "1",
        },
    )
    assert upload.ok, f"upload failed with {upload.status}"
    result = upload.json()["result"]
    assert result["status"] == "success", result
    stored = f"{result['path']}/{name}"

    try:
        direct = admin_page.request.get(f"/storage/{stored}", max_redirects=0)
        if direct.status == 200:
            disposition = direct.headers.get("content-disposition", "").lower()
            csp = direct.headers.get("content-security-policy", "").lower()
            assert "attachment" in disposition or "sandbox" in csp, (
                "An uploaded SVG with a script is served inline from /storage on the helpdesk origin "
                f"(content-type={direct.headers.get('content-type')}, disposition={disposition!r})"
            )
            assert direct.headers.get("x-content-type-options", "").lower() == "nosniff"
        else:
            assert direct.status in (403, 404), f"unexpected status {direct.status}"
    finally:
        admin_page.request.post(
            "/file-manager/delete",
            headers=headers,
            data={"items": [{"path": stored, "type": "file"}], "force": True},
        )


@pytest.mark.issue(14391)
@pytest.mark.parametrize(
    "typed, shown",
    [
        ("pdf,html", "The extension html is not permitted due to security restrictions."),
        ("pdf,svg,phtml", "The extensions svg, phtml are not permitted due to security restrictions."),
    ],
)
def test_file_settings_page_refuses_markup_and_script_types(admin_page: Page, typed: str, shown: str):
    """Automates: File Settings refuses markup and script extensions in 'Only allow the following file types'."""
    admin_page.goto("/file-system-settings")
    expect(admin_page.get_by_role("heading", name="File Settings")).to_be_visible()
    before = _allowed_files(admin_page)

    field = admin_page.locator("input[name='allowedFiles']")
    expect(field).to_be_visible()
    field.fill(typed)
    admin_page.locator("#agent-submit").click()

    expect(admin_page.get_by_text(shown).first).to_be_visible()
    after = _allowed_files(admin_page)
    if after != before:
        admin_page.request.put(
            "/file-system-settings",
            headers=_headers(admin_page),
            data={"allowedFiles": before, "showPublicDiskWithDefaultDisk": 0},
        )
    assert after == before


@pytest.mark.issue(14391)
@pytest.mark.parametrize("ext", ["php5", "phtml", "phar", "pht", "PHP", "shtml", "xhtml", "htm", "svg", "htaccess"])
def test_api_refuses_dangerous_extension_in_allowed_list(admin_page: Page, ext: str):
    """Automates: PUT file-system-settings rejects every PHP-type and markup extension, including boundary variants."""
    admin_page.goto("/file-system-settings")
    expect(admin_page.get_by_role("heading", name="File Settings")).to_be_visible()
    before = _allowed_files(admin_page)

    resp = admin_page.request.put(
        "/file-system-settings",
        headers=_headers(admin_page),
        data={"allowedFiles": f"pdf,{ext}", "showPublicDiskWithDefaultDisk": 0},
    )
    after = _allowed_files(admin_page)
    if after != before:
        admin_page.request.put(
            "/file-system-settings",
            headers=_headers(admin_page),
            data={"allowedFiles": before, "showPublicDiskWithDefaultDisk": 0},
        )
    assert resp.status == 422, f"{ext} was accepted with status {resp.status}"
    assert re.search(r"not permitted due to security restrictions", resp.text())
    assert after == before


@pytest.mark.issue(14391)
def test_agent_cannot_change_allowed_file_types(agent_page: Page, admin_page: Page):
    """Automates: An agent without the file system permission cannot change the allowed file types."""
    admin_page.goto("/file-system-settings")
    expect(admin_page.get_by_role("heading", name="File Settings")).to_be_visible()
    before = _allowed_files(admin_page)

    agent_page.goto("/")
    resp = agent_page.request.put(
        "/file-system-settings",
        headers=_headers(agent_page),
        data={"allowedFiles": f"pdf,png,zz{uuid.uuid4().hex[:6]}", "showPublicDiskWithDefaultDisk": 0},
        max_redirects=0,
    )
    after = _allowed_files(admin_page)
    if after != before:
        admin_page.request.put(
            "/file-system-settings",
            headers=_headers(admin_page),
            data={"allowedFiles": before, "showPublicDiskWithDefaultDisk": 0},
        )
    assert resp.status != 200, "an agent without manage_file_system_admin_panel changed File Settings"
    assert after == before
