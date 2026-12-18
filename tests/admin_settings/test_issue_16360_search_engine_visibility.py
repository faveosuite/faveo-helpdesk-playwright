import re
import uuid

import pytest
from playwright.sync_api import Page, expect


DEFAULT_DISALLOWS = ["Disallow: /admin/", "Disallow: /api/", "Disallow: /panel/"]
SUB_SITEMAPS = [
    "sitemap-home.xml",
    "sitemap-articles.xml",
    "sitemap-categories.xml",
    "sitemap-tags.xml",
    "sitemap-pages.xml",
]
SEO_LIST = "/admin/seo-settings/list"
SEO_DATA = "/api/seo-data?paginate=1&sort-field=id&sort-order=asc&page=1&limit=10&search-query="
SUCCESS_TEXT = "Meta Details Updated Successfully"


def _xsrf_token(p: Page) -> str:
    """The XSRF-TOKEN cookie, URL-decoded, as the app's axios setup sends it in X-XSRF-TOKEN."""
    for cookie in p.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
    return ""


def _seo_rows(p: Page) -> list:
    response = p.request.get(SEO_DATA)
    assert response.status == 200
    return response.json()["data"]["data"]


def _edit_first_meta_title(p: Page, new_title: str) -> None:
    p.goto(SEO_LIST)
    expect(p.locator("#seo-settings")).to_be_visible()
    p.locator("#seo-settings").get_by_role("button", name="Edit").first.click()
    title_input = p.locator("input[name='meta_title']")
    expect(title_input).to_be_visible()
    title_input.fill(new_title)
    p.get_by_role("button", name="Save").click()
    expect(p.get_by_text(SUCCESS_TEXT)).to_be_visible()


@pytest.mark.issue(16360)
def test_robots_txt_default_rules_when_setting_off(page: Page):
    """Automates 'Turning on the search-engine visibility setting blocks the whole site in robots.txt',
    step 1, and step 4 of 'Only an admin with SEO permission can change the setting':
    with the setting off (the default), robots.txt keeps its current rules and does not block the whole site."""
    response = page.request.get("/robots.txt")
    assert response.status == 200
    assert "text/plain" in response.headers.get("content-type", "")
    body = response.text()
    assert "User-agent: *" in body
    for rule in DEFAULT_DISALLOWS:
        assert rule in body
    assert re.search(r"Sitemap:.*sitemap\.xml", body)
    lines = [line.strip() for line in body.splitlines()]
    assert "Disallow: /" not in lines


@pytest.mark.issue(16360)
def test_login_page_has_no_noindex_meta_when_setting_off(page: Page):
    """Automates 'Turning the setting on adds a noindex,nofollow robots meta tag to public pages', step 1:
    with the setting off, the public login page carries no noindex robots meta tag."""
    page.goto("/login")
    noindex = page.locator('meta[name="robots"][content*="noindex"]')
    expect(noindex).to_have_count(0)


@pytest.mark.issue(16360)
def test_seo_settings_page_still_loads_for_admin(admin_page: Page):
    """Automates 'SEO Settings and the sitemap still work after the change', step 1:
    the SEO Settings page still opens for an admin."""
    admin_page.goto(SEO_LIST)
    expect(admin_page.get_by_role("heading", name="SEO Settings")).to_be_visible()
    expect(admin_page.locator("#seo-settings")).to_be_visible()
    response = admin_page.request.get("/api/seo-data")
    assert response.status == 200


@pytest.mark.issue(16360)
def test_sitemap_still_served(page: Page):
    """Automates 'SEO Settings and the sitemap still work after the change', step 3:
    the sitemap index is still served to visitors."""
    response = page.request.get("/sitemap.xml")
    assert response.status == 200
    assert "sitemap" in response.text().lower()


@pytest.mark.issue(16360)
def test_sitemap_index_lists_reachable_sub_sitemaps(page: Page):
    """Automates 'SEO Settings and the sitemap still work after the change', step 3 in full:
    the sitemap index lists every sub-sitemap, and each of them answers 200."""
    index = page.request.get("/sitemap.xml")
    assert index.status == 200
    body = index.text()
    for name in SUB_SITEMAPS:
        assert name in body, f"{name} missing from sitemap index"
        sub = page.request.get("/" + name)
        assert sub.status == 200, f"{name} returned {sub.status}"


@pytest.mark.issue(16360)
def test_admin_can_edit_and_restore_meta_title(admin_page: Page):
    """Automates 'SEO Settings and the sitemap still work after the change', steps 2 and 4:
    an admin edits a page's SEO Title, api/seo-data returns it, and the original title is put back."""
    admin_page.goto(SEO_LIST)
    rows = _seo_rows(admin_page)
    assert rows, "SEO Settings has no pages to edit"
    page_name = rows[0]["page_name"]
    original_title = rows[0]["meta_title"]
    new_title = f"QA16360 {uuid.uuid4().hex[:8]}"

    _edit_first_meta_title(admin_page, new_title)
    try:
        updated = {row["page_name"]: row for row in _seo_rows(admin_page)}
        assert updated[page_name]["meta_title"] == new_title
    finally:
        _edit_first_meta_title(admin_page, original_title)

    restored = {row["page_name"]: row for row in _seo_rows(admin_page)}
    assert restored[page_name]["meta_title"] == original_title


@pytest.mark.issue(16360)
def test_agent_cannot_reach_seo_settings(agent_page: Page):
    """Automates 'Only an admin with SEO permission can change the setting', steps 1 and 2:
    an agent without the SEO permission cannot open SEO Settings or read the SEO data."""
    agent_page.goto(SEO_LIST)
    expect(agent_page.locator("#seo-settings")).to_have_count(0)
    response = agent_page.request.get("/api/seo-data", max_redirects=0)
    assert response.status != 200


@pytest.mark.issue(16360)
def test_agent_cannot_save_seo_settings(agent_page: Page, admin_page: Page):
    """Automates 'Only an admin with SEO permission can change the setting', step 2 (save side):
    an agent's save to api/seo-store, sent with a valid CSRF token, is refused and the stored title is unchanged.
    The new visibility setting's own save endpoint does not exist yet; api/seo-store is the SEO save route today."""
    admin_page.goto(SEO_LIST)
    before = _seo_rows(admin_page)[0]
    agent_page.goto("/")
    response = agent_page.request.post(
        "/api/seo-store",
        data={
            "page_name": before["page_name"],
            "meta_title": f"QA16360 agent {uuid.uuid4().hex[:8]}",
            "meta_description": "QA16360 agent attempt",
        },
        headers={"X-XSRF-TOKEN": _xsrf_token(agent_page), "Accept": "application/json"},
        max_redirects=0,
    )
    assert response.status != 200
    after = {row["page_name"]: row for row in _seo_rows(admin_page)}
    assert after[before["page_name"]]["meta_title"] == before["meta_title"]


@pytest.mark.issue(16360)
def test_client_cannot_reach_or_save_seo_settings(client_page: Page, admin_page: Page):
    """Automates 'Only an admin with SEO permission can change the setting', step 3:
    a client cannot open SEO Settings, read api/seo-data or save through api/seo-store."""
    client_page.goto(SEO_LIST)
    expect(client_page.locator("#seo-settings")).to_have_count(0)
    read = client_page.request.get("/api/seo-data", max_redirects=0)
    assert read.status != 200

    admin_page.goto(SEO_LIST)
    before = _seo_rows(admin_page)[0]
    client_page.goto("/")
    save = client_page.request.post(
        "/api/seo-store",
        data={
            "page_name": before["page_name"],
            "meta_title": f"QA16360 client {uuid.uuid4().hex[:8]}",
            "meta_description": "QA16360 client attempt",
        },
        headers={"X-XSRF-TOKEN": _xsrf_token(client_page), "Accept": "application/json"},
        max_redirects=0,
    )
    assert save.status != 200
    after = {row["page_name"]: row for row in _seo_rows(admin_page)}
    assert after[before["page_name"]]["meta_title"] == before["meta_title"]
