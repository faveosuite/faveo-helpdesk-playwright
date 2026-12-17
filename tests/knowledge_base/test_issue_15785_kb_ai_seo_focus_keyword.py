import re
import uuid

import pytest
from playwright.sync_api import Page, expect


CREATE_ARTICLE = "/article/create"
FOCUS_LABEL = re.compile(r"focus(ed)?\s+keyword", re.I)
ANALYSIS_AREA = re.compile(r"seo score|title readability|content readability|keyword analysis", re.I)


def _open_seo_section(page: Page):
    page.goto(CREATE_ARTICLE)
    expect(page.get_by_role("heading", name="Create Article")).to_be_visible()
    seo_toggle = page.get_by_role("button", name="SEO", exact=True)
    expect(seo_toggle).to_be_visible()
    if seo_toggle.get_attribute("aria-expanded") != "true":
        seo_toggle.click()
    expect(seo_toggle).to_have_attribute("aria-expanded", "true")
    return seo_toggle


def _elea_enabled(page: Page) -> bool:
    resp = page.request.get("/api/plugin-status-check/EleaAssistant")
    assert resp.ok, f"plugin status check failed: {resp.status}"
    return bool(resp.json().get("data", {}).get("status"))


@pytest.mark.issue(15785)
def test_focus_keyword_field_in_seo_section(admin_page: Page):
    """Automates: Focus keyword field is shown in the SEO section of Create Article.

    Fails until the requested focus keyword field and its analysis area are built.
    """
    _open_seo_section(admin_page)

    # step 1: the rail sections
    expect(admin_page.get_by_role("button", name="Templates", exact=True)).to_be_visible()
    expect(admin_page.get_by_role("button", name="Article Properties", exact=True)).to_be_visible()

    # step 2: existing SEO fields
    expect(admin_page.locator("[name='seo_title']")).to_be_visible()
    expect(admin_page.locator("[name='meta_description']")).to_be_visible()
    keywords = admin_page.get_by_label("Keywords", exact=True)
    expect(keywords).to_be_visible()

    # step 3: a separate focus keyword field
    focus = admin_page.get_by_label(FOCUS_LABEL).first
    expect(focus).to_be_visible()
    expect(focus).not_to_have_attribute("aria-label", "Keywords")

    # step 4: it accepts a keyword and an analysis area appears
    focus.fill("reset password")
    expect(focus).to_have_value("reset password")
    expect(admin_page.get_by_text(ANALYSIS_AREA).first).to_be_visible()


@pytest.mark.issue(15785)
def test_existing_keywords_pills_still_work(admin_page: Page):
    """Automates: Regression: existing SEO fields and Keywords pills still work on Create Article."""
    _open_seo_section(admin_page)
    expect(admin_page.locator("[name='seo_title']")).to_be_visible()
    expect(admin_page.locator("[name='meta_description']")).to_be_visible()

    keywords = admin_page.get_by_label("Keywords", exact=True)
    expect(keywords).to_be_visible()
    expect(admin_page.get_by_text("Type and press enter to add...")).to_be_visible()

    keyword = f"kw-{uuid.uuid4().hex[:8]}"
    keywords.fill(keyword)
    keywords.press("Enter")
    pill = admin_page.locator("[data-pill]", has_text=keyword)
    expect(pill).to_have_count(1)

    keywords.fill(keyword)
    keywords.press("Enter")
    expect(admin_page.get_by_text("This keyword already exists.")).to_be_visible()
    expect(pill).to_have_count(1)

    # leave the unsaved form clean
    pill.locator("[data-pill-remove]").click()
    expect(pill).to_have_count(0)


@pytest.mark.issue(15785)
def test_no_ai_seo_controls_when_elea_disabled(admin_page: Page):
    """Automates (step 2 of): AI SEO analysis is not offered when Elea is disabled or no AI provider is configured.

    Read-only: runs only on an instance where the Elea AI plugin is already disabled,
    because switching the plugin off is a global change.
    """
    if _elea_enabled(admin_page):
        pytest.skip("Elea AI plugin is enabled on this instance; this case needs it disabled")

    _open_seo_section(admin_page)

    # no AI scan / Generate controls and no analysis area
    expect(admin_page.get_by_role("button", name="Generate")).to_have_count(0)
    expect(admin_page.get_by_text(ANALYSIS_AREA)).to_have_count(0)

    # the existing SEO fields still work
    seo_title = admin_page.locator("[name='seo_title']")
    seo_title.fill("Reset password in Faveo")
    expect(seo_title).to_have_value("Reset password in Faveo")
    meta = admin_page.locator("[name='meta_description']")
    meta.fill("How to reset password")
    expect(meta).to_have_value("How to reset password")

    keywords = admin_page.get_by_label("Keywords", exact=True)
    keyword = f"kw-{uuid.uuid4().hex[:8]}"
    keywords.fill(keyword)
    keywords.press("Enter")
    pill = admin_page.locator("[data-pill]", has_text=keyword)
    expect(pill).to_have_count(1)
    pill.locator("[data-pill-remove]").click()
    expect(pill).to_have_count(0)


@pytest.mark.issue(15785)
def test_focus_keyword_html_shown_as_plain_text(admin_page: Page):
    """Automates (step 4 of): Focus keyword boundary and invalid input - HTML entered is kept as plain text.

    Fails until the focus keyword field exists.
    """
    _open_seo_section(admin_page)
    focus = admin_page.get_by_label(FOCUS_LABEL).first
    expect(focus).to_be_visible()

    marker = uuid.uuid4().hex[:6]
    raw = f'<b>reset{marker}</b> & "pwd"'
    focus.fill(raw)
    expect(focus).to_have_value(raw)
    # the markup must not be rendered anywhere on the page
    expect(admin_page.locator("b", has_text=f"reset{marker}")).to_have_count(0)
