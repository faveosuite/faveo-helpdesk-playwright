import re
import json
import uuid
import datetime

import pytest
from playwright.sync_api import Page, expect


def _csrf(page: Page, path: str) -> str:
    """Open a page of the SPA and read the Laravel CSRF token from its meta tag."""
    page.goto(path)
    meta = page.locator('meta[name="csrf-token"]')
    expect(meta).to_have_count(1)
    return meta.get_attribute("content")


def _headers(token: str) -> dict:
    return {"X-CSRF-TOKEN": token, "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


def _find_dicts_with_id(obj):
    """Return every dict carrying an 'id' key found anywhere in a JSON payload."""
    found = []
    if isinstance(obj, dict):
        if "id" in obj:
            found.append(obj)
        for value in obj.values():
            found.extend(_find_dicts_with_id(value))
    elif isinstance(obj, list):
        for value in obj:
            found.extend(_find_dicts_with_id(value))
    return found


def _publish_time(days: int) -> str:
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _article_fields(ctx: dict, article_type: int, comments: int) -> dict:
    return {
        "name": ctx["name"],
        "slug": ctx["slug"],
        "description": "<p>Body of " + ctx["name"] + "</p>",
        "summary": "Summary of " + ctx["name"],
        "category_id": str(ctx["category_id"]),
        "author": str(ctx["author_id"]),
        "template": "",
        "publish_time": ctx["publish_time"],
        "visible_to": "all_users",
        "organization_id": "",
        "type": str(article_type),
        "is_comment_enabled": str(comments),
        "seo_title": ctx["name"],
        "meta_description": "Meta of " + ctx["name"],
        "is_elea": "0",
    }


def _create_article_ctx(admin_page: Page, name: str, slug: str, article_type: int, comments: int, publish_days: int = -2) -> dict:
    """Create an article through POST /article (the call the Create Article page makes)."""
    token = _csrf(admin_page, "/article")

    categories = admin_page.request.get("/api/dependency/categories")
    expect(categories).to_be_ok()
    category_ids = _find_dicts_with_id(categories.json())
    if not category_ids:
        pytest.skip("Needs at least one knowledge base category")

    agents = admin_page.request.get("/api/dependency/agents?meta=true")
    expect(agents).to_be_ok()
    agent_ids = _find_dicts_with_id(agents.json())
    if not agent_ids:
        pytest.skip("Needs at least one agent to be the author")

    ctx = {
        "name": name,
        "slug": slug,
        "token": token,
        "category_id": category_ids[0]["id"],
        "author_id": agent_ids[0]["id"],
        "publish_time": _publish_time(publish_days),
    }
    fields = _article_fields(ctx, article_type, comments)
    fields["uniqueSlug"] = "true"
    response = admin_page.request.post("/article", headers=_headers(token), multipart=fields)
    expect(response).to_be_ok()

    listing = admin_page.request.get("/get-articles?sort-by=id&order=desc&pagination=50")
    expect(listing).to_be_ok()
    matches = [a for a in _find_dicts_with_id(listing.json()) if a.get("name") == name]
    assert matches, "The article just created is not in the agent article list"
    ctx["id"] = matches[0]["id"]
    ctx["slug"] = matches[0].get("slug", slug)
    return ctx


def _create_article(admin_page: Page, name: str, slug: str, article_type: int, comments: int):
    ctx = _create_article_ctx(admin_page, name, slug, article_type, comments)
    return ctx["id"], ctx["slug"], ctx["token"]


def _update_article(admin_page: Page, ctx: dict, article_type: int, comments: int):
    """Update an article through POST /article with articleid, as the edit page does."""
    fields = _article_fields(ctx, article_type, comments)
    fields["articleid"] = str(ctx["id"])
    response = admin_page.request.post("/article", headers=_headers(ctx["token"]), multipart=fields)
    expect(response).to_be_ok()


def _delete_article(admin_page: Page, article_id, token: str):
    admin_page.request.delete(f"/article/delete/{article_id}", headers=_headers(token))


def _article_from(response):
    if not response.ok:
        return None
    body = response.json()
    data = body.get("data", body) if isinstance(body, dict) else {}
    return data.get("article") if isinstance(data, dict) else None


def _create_tag(admin_page: Page, name: str):
    token = _csrf(admin_page, "/tag/list")
    created = admin_page.request.post(
        "/api/tag",
        headers={**_headers(token), "Content-Type": "application/json"},
        data=json.dumps({"name": name, "visible_to": ["all_users"], "description": "qa 16546"}),
    )
    expect(created).to_be_ok()
    return token


def _find_tag(admin_page: Page, search: str, name: str) -> dict:
    listing = admin_page.request.get(f"/api/tags-list?search-query={search}")
    expect(listing).to_be_ok()
    tags = [t for t in _find_dicts_with_id(listing.json()) if t.get("name") == name]
    assert tags, "The tag just created is not returned by api/tags-list"
    return tags[0]


@pytest.mark.issue(16546)
def test_tag_slug_from_name_ending_in_question_mark_has_no_trailing_hyphen(admin_page: Page):
    """Automates: Ticket tag URL built from a name ending in punctuation has no trailing hyphen."""
    uid = uuid.uuid4().hex[:8]
    name = f"Testing tag {uid} ?"
    token = _create_tag(admin_page, name)
    tag = _find_tag(admin_page, uid, name)
    try:
        slug = tag.get("slug") or ""
        assert slug.startswith(f"testing-tag-{uid}"), slug
        assert not slug.endswith("-"), f"Tag slug ends in a hyphen: {slug}"
    finally:
        admin_page.request.delete(f"/api/tag-delete/{tag['id']}", headers=_headers(token))


@pytest.mark.issue(16546)
def test_tag_edit_form_url_field_has_no_trailing_hyphen(admin_page: Page):
    """Automates: Ticket tag URL built from a name ending in punctuation has no trailing hyphen (edit form 'URL' field step)."""
    uid = uuid.uuid4().hex[:8]
    name = f"Testing tag {uid} ?"
    token = _create_tag(admin_page, name)
    tag = _find_tag(admin_page, uid, name)
    try:
        admin_page.goto(f"/tag/{tag['id']}/edit")
        url_field = admin_page.locator("#edit_slug")
        expect(url_field).to_contain_text(f"testing-tag-{uid}")
        expect(url_field).to_have_text(re.compile(rf"testing-tag-{uid}\s*$"))
    finally:
        admin_page.request.delete(f"/api/tag-delete/{tag['id']}", headers=_headers(token))


@pytest.mark.issue(16546)
def test_guest_cannot_read_draft_article(admin_page: Page, page: Page):
    """Automates: A guest cannot read a draft (unpublished) article."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA draft {uid}"
    article_id, slug, token = _create_article(admin_page, name, f"qa-draft-{uid}", article_type=0, comments=1)
    try:
        response = page.request.get(f"/api/article/{slug}", headers={"Accept": "application/json"})
        article = _article_from(response)
        assert article is None, "A guest received the content of a draft article"
    finally:
        _delete_article(admin_page, article_id, token)


@pytest.mark.issue(16546)
def test_guest_draft_portal_page_not_found_until_published(admin_page: Page, page: Page):
    """Automates: A guest cannot read a draft (unpublished) article (portal page, then publish and reopen)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA draft page {uid}"
    ctx = _create_article_ctx(admin_page, name, f"qa-draft-page-{uid}", article_type=0, comments=1)
    try:
        page.goto(f"/article-list/{ctx['slug']}")
        expect(page).to_have_url(re.compile(r"/not-found"))
        expect(page.get_by_role("heading", name=name)).to_have_count(0)

        _update_article(admin_page, ctx, article_type=1, comments=1)
        page.goto(f"/article-list/{ctx['slug']}")
        expect(page.get_by_role("heading", name=name)).to_be_visible()
    finally:
        _delete_article(admin_page, ctx["id"], ctx["token"])


@pytest.mark.issue(16546)
def test_client_cannot_read_draft_article(admin_page: Page, client_page: Page):
    """Automates: Draft article visibility for a client and an agent (client part)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA client draft {uid}"
    article_id, slug, token = _create_article(admin_page, name, f"qa-client-draft-{uid}", article_type=0, comments=1)
    try:
        response = client_page.request.get(f"/api/article/{slug}", headers={"Accept": "application/json"})
        assert _article_from(response) is None, "A signed-in client received a draft article"
    finally:
        _delete_article(admin_page, article_id, token)


@pytest.mark.issue(16546)
def test_client_draft_portal_page_hidden_and_agent_can_open_draft(admin_page: Page, client_page: Page):
    """Automates: Draft article visibility for a client and an agent (client portal page, agent edit view)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA client draft page {uid}"
    ctx = _create_article_ctx(admin_page, name, f"qa-client-draft-page-{uid}", article_type=0, comments=1)
    try:
        client_page.goto(f"/article-list/{ctx['slug']}")
        expect(client_page).to_have_url(re.compile(r"/not-found"))
        expect(client_page.get_by_role("heading", name=name)).to_have_count(0)

        edit = admin_page.request.get(f"/api/edit/article/{ctx['id']}")
        expect(edit).to_be_ok()
        assert name in edit.text(), "The agent edit view did not return the draft"
    finally:
        _delete_article(admin_page, ctx["id"], ctx["token"])


@pytest.mark.issue(16546)
def test_future_published_article_hidden_from_guest(admin_page: Page, page: Page):
    """Automates: Draft article visibility for a client and an agent (future publish time step)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA future {uid}"
    ctx = _create_article_ctx(admin_page, name, f"qa-future-{uid}", article_type=1, comments=1, publish_days=2)
    try:
        response = page.request.get(f"/api/article/{ctx['slug']}", headers={"Accept": "application/json"})
        assert _article_from(response) is None, "A guest received an article whose publish time is in the future"
    finally:
        _delete_article(admin_page, ctx["id"], ctx["token"])


@pytest.mark.issue(16546)
def test_guest_still_reads_published_article(admin_page: Page, page: Page):
    """Automates: A guest cannot read a draft article (last step: a published article is still shown)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA published {uid}"
    article_id, slug, token = _create_article(admin_page, name, f"qa-published-{uid}", article_type=1, comments=1)
    try:
        response = page.request.get(f"/api/article/{slug}", headers={"Accept": "application/json"})
        expect(response).to_be_ok()
        article = _article_from(response)
        assert article is not None and article.get("name") == name
        page.goto(f"/article-list/{slug}")
        expect(page.get_by_text(name).first).to_be_visible()
    finally:
        _delete_article(admin_page, article_id, token)


@pytest.mark.issue(16546)
def test_comment_refused_when_commenting_disabled(admin_page: Page, page: Page):
    """Automates: A comment is refused when commenting is disabled for the article."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA no comments {uid}"
    article_id, slug, token = _create_article(admin_page, name, f"qa-no-comments-{uid}", article_type=1, comments=0)
    try:
        guest_token = _csrf(page, "/knowledgebase")
        response = page.request.post(
            f"/postcomment/{slug}",
            headers=_headers(guest_token),
            form={"name": "QA Guest", "email": f"qa-{uid}@example.com", "comment": f"comment {uid}"},
        )
        expect(response).not_to_be_ok()
    finally:
        _delete_article(admin_page, article_id, token)


@pytest.mark.issue(16546)
def test_add_comment_button_hidden_when_disabled_and_form_posts_when_enabled(admin_page: Page, page: Page):
    """Automates: A comment is refused when commenting is disabled for the article (portal button, then enable and post through the form)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA comment toggle {uid}"
    ctx = _create_article_ctx(admin_page, name, f"qa-comment-toggle-{uid}", article_type=1, comments=0)
    try:
        page.goto(f"/article-list/{ctx['slug']}")
        expect(page.get_by_role("heading", name=name)).to_be_visible()
        expect(page.locator("#kb_add_comment")).to_have_count(0)

        _update_article(admin_page, ctx, article_type=1, comments=1)
        page.goto(f"/article-list/{ctx['slug']}")
        expect(page.get_by_role("heading", name=name)).to_be_visible()
        comments_tab = page.locator("#kb_article_tab_comments")
        if comments_tab.count() > 0:
            comments_tab.click()
        page.get_by_role("button", name="Add Comment").click()
        expect(page.get_by_text("Leave a reply")).to_be_visible()
        page.locator("#kb_comment_name").fill("QA Guest")
        page.locator("#kb_comment_email").fill(f"qa-{uid}@example.com")
        page.locator("#kb_comment_desc").fill(f"comment {uid}")
        page.get_by_role("button", name="Post comment").click()
        expect(page.get_by_text("Comment posted successfully and needs approval from admin").first).to_be_visible()
    finally:
        _delete_article(admin_page, ctx["id"], ctx["token"])


@pytest.mark.issue(16546)
def test_comment_accepted_when_commenting_enabled(admin_page: Page, page: Page):
    """Automates: A comment is refused when commenting is disabled (last step: enabled articles still take comments)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA comments on {uid}"
    article_id, slug, token = _create_article(admin_page, name, f"qa-comments-on-{uid}", article_type=1, comments=1)
    try:
        guest_token = _csrf(page, "/knowledgebase")
        response = page.request.post(
            f"/postcomment/{slug}",
            headers=_headers(guest_token),
            form={"name": "QA Guest", "email": f"qa-{uid}@example.com", "comment": f"comment {uid}"},
        )
        expect(response).to_be_ok()
        assert "needs approval" in response.text()
    finally:
        _delete_article(admin_page, article_id, token)


@pytest.mark.issue(16546)
def test_comments_listed_under_article_without_opening_a_tab(admin_page: Page, page: Page):
    """Automates: Portal article page: comments under the article, count link, pagination, empty state (first step: comments not behind a tab)."""
    uid = uuid.uuid4().hex[:8]
    name = f"QA comments layout {uid}"
    ctx = _create_article_ctx(admin_page, name, f"qa-comments-layout-{uid}", article_type=1, comments=1)
    try:
        page.goto(f"/article-list/{ctx['slug']}")
        expect(page.get_by_role("heading", name=name)).to_be_visible()
        expect(page.locator("#p_desc")).to_be_visible()
        # Without clicking anything, the comments area must already be on the page under the body.
        expect(page.locator("#comments")).to_be_visible()
        expect(page.get_by_role("button", name="Add Comment")).to_be_visible()
    finally:
        _delete_article(admin_page, ctx["id"], ctx["token"])
