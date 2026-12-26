import datetime
import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect


AGENT_CATEGORY_LIST = "/panel/category/list"
CLIENT_KB_HOME = "/knowledgebase"
CHILD_LINK_PREFIX = "kb_category_box_child_link_"
ARTICLE_LINK_PREFIX = "kb_category_box_article_link_"
REORDER_HINT = "Drag the rows into the order you want, then save."


def _items(body):
    """Return the row list from either a successResponse(paginator) or successResponse('', paginator) body."""
    for key in ("message", "data"):
        value = body.get(key)
        if isinstance(value, dict) and isinstance(value.get("data"), list):
            return value["data"]
        if isinstance(value, list):
            return value
    return []


def _collect_published(nodes, out):
    for node in nodes or []:
        if int(node.get("publish") or 0) == 1:
            out.append(int(node["id"]))
        _collect_published(node.get("children") or [], out)


class KbSandbox:
    """Creates knowledge base data through the admin's session and puts everything back afterwards."""

    def __init__(self, admin_page: Page):
        self.page = admin_page
        self.api = admin_page.request
        admin_page.goto(AGENT_CATEGORY_LIST)
        token = admin_page.locator('meta[name="csrf-token"]').first.get_attribute("content")
        assert token, "csrf-token meta tag not found on the agent panel page"
        self.headers = {"X-CSRF-TOKEN": token, "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
        self.suffix = uuid.uuid4().hex[:8]
        self.created_categories = []
        self.created_articles = []
        self.settings_changed = False
        self._author_id = None

        rows = self.category_rows()
        self.original_order = [int(r["id"]) for r in rows]
        self.default_id = next(int(r["id"]) for r in rows if r.get("is_default"))

        settings = self.get_json("/api/category/get-category-setting").get("data") or {}
        self.original_sort = settings.get("category_order_by") or "default"
        self.original_show_sub = int(settings.get("show_subcategory") or 0)
        self.original_sub_count = int(settings.get("show_subcategory_count") or 0)
        published = []
        _collect_published(_items(self.get_json("/api/category/category-list", {"per_page": 1000})), published)
        self.original_published = published

    def get_json(self, url, params=None):
        response = self.api.get(url, params=params or {}, headers=self.headers)
        assert response.ok, f"GET {url} failed: {response.status} {response.text()[:300]}"
        return response.json()

    def post(self, url, form):
        response = self.api.post(url, form=form, headers=self.headers)
        assert response.ok, f"POST {url} failed: {response.status} {response.text()[:300]}"
        return response.json()

    def category_rows(self):
        return _items(self.get_json("/api/get-category-data", {"sort": "display_order", "order": "asc", "limit": 1000}))

    def category_order(self):
        return [int(r["id"]) for r in self.category_rows()]

    def _settings_form(self, sort_by, show_sub, sub_count, published_ids):
        form = {"sort_by": sort_by, "show_subcategory": str(show_sub), "subcategory_count": str(sub_count)}
        for i, cid in enumerate(published_ids):
            form[f"categories[{i}]"] = str(cid)
        return form

    def save_settings(self, sort_by, show_sub, extra_published=()):
        """Same call the Save button on /admin/kb-category makes (POST api/category/publish)."""
        ids = sorted(set(self.original_published) | set(extra_published) | set(self.created_categories))
        sub_count = self.original_sub_count if show_sub else 0
        self.settings_changed = True
        self.post("/api/category/publish", self._settings_form(sort_by, show_sub, sub_count, ids))

    def ensure_subcategories_shown(self, parent_id):
        sort_ok = self.original_sort in ("default", "display_order")
        parent_published = parent_id in self.created_categories or parent_id in self.original_published
        if self.original_show_sub != 1 or not sort_ok or not parent_published:
            self.save_settings(self.original_sort if sort_ok else "display_order", 1, extra_published=[parent_id])

    def author_id(self):
        if self._author_id is None:
            self._author_id = int(self.get_json("/api/get-auth-info")["data"]["user_data"]["id"])
        return self._author_id

    def create_category(self, label, parent_id=None):
        name = f"QA 11963 {label} {self.suffix}"
        slug = f"qa-11963-{label.replace(' ', '-')}-{self.suffix}".lower()
        body = self.post("/api/category/create", {
            "name": name,
            "slug": slug,
            "uniqueSlug": "true",
            "description": f"QA issue 11963 {label}",
            "status": "1",
            # the Create Category drawer sends '' for a top-level category
            "parent": str(parent_id) if parent_id else "",
        })
        cid = int(body["data"]["id"])
        self.created_categories.append(cid)
        return {"id": cid, "name": name, "slug": slug}

    def create_article(self, category_id, label):
        name = f"QA 11963 article {label} {self.suffix}"
        publish_time = (datetime.datetime.now() - datetime.timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
        self.post("/article", {
            "name": name,
            "slug": f"qa-11963-article-{label.replace(' ', '-')}-{self.suffix}".lower(),
            "uniqueSlug": "true",
            "description": f"<p>QA issue 11963 article {label}</p>",
            "summary": f"QA issue 11963 article {label}",
            "publish_time": publish_time,
            "author": str(self.author_id()),
            "type": "1",
            "visible_to": "all_users",
            "category_id": str(category_id),
        })
        for article in _items(self.get_json("/get-articles", {"categories": str(category_id)})):
            if article.get("name") == name:
                self.created_articles.append(int(article["id"]))
        return name

    def reorder(self, ids):
        form = {"type": "category"}
        for i, cid in enumerate(ids):
            form[f"enforcers[{i}][id]"] = str(cid)
        self.post("/api/reorder-enforcer-list", form)

    def move_to_top(self, first_ids):
        first_ids = list(first_ids)
        self.reorder(first_ids + [cid for cid in self.category_order() if cid not in first_ids])

    def cleanup(self):
        if self.original_order:
            form = {"type": "category"}
            for i, cid in enumerate(self.original_order):
                form[f"enforcers[{i}][id]"] = str(cid)
            self.api.post("/api/reorder-enforcer-list", form=form, headers=self.headers)
        for aid in self.created_articles:
            self.api.delete(f"/article/delete/{aid}", headers=self.headers)
        for cid in reversed(self.created_categories):
            self.api.delete(f"/category/delete/{cid}", headers=self.headers)
        if self.settings_changed:
            self.api.post("/api/category/publish", headers=self.headers, form=self._settings_form(
                self.original_sort, self.original_show_sub, self.original_sub_count, self.original_published))


@pytest.fixture
def kb_sandbox(admin_page: Page):
    sandbox = KbSandbox(admin_page)
    try:
        yield sandbox
    finally:
        sandbox.cleanup()


@pytest.fixture
def reordered_subcategories(kb_sandbox):
    """Three subcategories (each with a published article) under the default 'Uncategorized'
    category, reordered to the reverse of their creation order."""
    sb = kb_sandbox
    parent_id = sb.default_id
    subs = []
    for n in (1, 2, 3):
        sub = sb.create_category(f"sub {n}", parent_id)
        sb.create_article(sub["id"], str(n))
        subs.append(sub)
    sb.ensure_subcategories_shown(parent_id)
    # created 1, 2, 3 -> display order 3, 2, 1 (neither creation nor alphabetical order)
    expected = [s["id"] for s in reversed(subs)]
    sb.move_to_top([parent_id] + expected)
    yield {
        "parent_id": parent_id,
        "expected": expected,
        "names": {s["id"]: s["name"] for s in subs},
        "slugs": {s["id"]: s["slug"] for s in subs},
    }


def _own_parent(sb, count, move_first=True):
    """A new top-level category with `count` subcategories, each holding one published article."""
    parent = sb.create_category("parent")
    subs = []
    for n in range(1, count + 1):
        sub = sb.create_category(f"sub {n}", parent["id"])
        sb.create_article(sub["id"], str(n))
        subs.append(sub)
    sb.ensure_subcategories_shown(parent["id"])
    if move_first:
        sb.move_to_top([parent["id"]] + [s["id"] for s in subs])
    return parent, subs


def _child_links(page: Page, parent_id):
    return page.locator(f'a[id^="{CHILD_LINK_PREFIX}{parent_id}_"]')


def _expect_child_order(page: Page, parent_id, ids):
    links = _child_links(page, parent_id)
    expect(links).to_have_count(len(ids))
    for position, cid in enumerate(ids):
        expect(links.nth(position)).to_have_attribute("id", f"{CHILD_LINK_PREFIX}{parent_id}_{cid}")


def _api_category(request_context, parent_id):
    for page_no in range(1, 51):
        response = request_context.get("/api/category-list-with-articles", params={"page": str(page_no)})
        expect(response).to_be_ok()
        categories = response.json()["data"]["categories"]
        for category in categories.get("data", []):
            if int(category["id"]) == parent_id:
                return category
        if not categories.get("next_page_url"):
            break
    return None


def _open_reorder_list(admin_page: Page):
    admin_page.goto(AGENT_CATEGORY_LIST)
    admin_page.get_by_role("button", name="Reorder").click()
    panel = admin_page.locator("#my_category_reorder")
    expect(panel.get_by_text(REORDER_HINT)).to_be_visible()
    return panel


def _drag_below(source, target):
    box = target.bounding_box()
    source.drag_to(target, target_position={"x": box["width"] / 2, "y": box["height"] - 2})


@pytest.mark.issue(11963)
def test_reorder_is_saved_in_display_order(admin_page: Page, reordered_subcategories):
    """Automates 'Top-level category order and Sort By setting still work' (the reorder save itself):
    after Reorder, the agent category list returns the subcategories by display_order."""
    data = reordered_subcategories
    response = admin_page.request.get("/api/get-category-data",
                                      params={"sort": "display_order", "order": "asc", "limit": 1000})
    expect(response).to_be_ok()
    ids = [int(r["id"]) for r in _items(response.json())]
    ours = [cid for cid in ids if cid in data["expected"]]
    assert ours == data["expected"], f"agent list order {ours} != saved order {data['expected']}"


@pytest.mark.issue(11963)
def test_category_list_api_returns_children_in_display_order(page: Page, reordered_subcategories):
    """Automates 'Subcategory order in api/category-list-with-articles follows display_order' as a visitor."""
    data = reordered_subcategories
    children = None
    for page_no in range(1, 51):
        response = page.request.get("/api/category-list-with-articles", params={"page": str(page_no)})
        expect(response).to_be_ok()
        categories = response.json()["data"]["categories"]
        for category in categories.get("data", []):
            if int(category["id"]) == data["parent_id"]:
                children = category.get("children") or []
        if children is not None or not categories.get("next_page_url"):
            break
    assert children is not None, "parent category not returned by api/category-list-with-articles"
    ours = [int(c["id"]) for c in children if int(c["id"]) in data["expected"]]
    assert ours == data["expected"], f"children returned as {ours}, expected display order {data['expected']}"


@pytest.mark.issue(11963)
def test_client_kb_page_lists_subcategories_in_display_order(client_page: Page, reordered_subcategories):
    """Automates 'Reordered subcategories appear in display order on the Client Panel Knowledge Base page'."""
    data = reordered_subcategories
    parent_id = data["parent_id"]
    client_page.goto(CLIENT_KB_HOME)
    child_links = client_page.locator(f'a[id^="{CHILD_LINK_PREFIX}{parent_id}_"]')
    expect(child_links.first).to_be_visible()
    for position, sub_id in enumerate(data["expected"]):
        link = child_links.nth(position)
        expect(link).to_have_attribute("id", f"{CHILD_LINK_PREFIX}{parent_id}_{sub_id}")
        expect(link).to_have_text(re.compile(re.escape(data["names"][sub_id])))


@pytest.mark.issue(11963)
def test_reorder_ui_drag_and_save_changes_client_kb_order(admin_page: Page, client_page: Page, kb_sandbox):
    """Automates 'Reordered subcategories appear in display order on the Client Panel Knowledge Base page'
    through the Reorder screen: hint, Cancel/Save buttons, drag, Save, 'Successfully reordered', client order."""
    sb = kb_sandbox
    parent, (s1, s2, s3) = _own_parent(sb, 3)
    panel = _open_reorder_list(admin_page)
    expect(panel.get_by_role("button", name="Cancel", exact=True)).to_be_visible()
    save = panel.get_by_role("button", name="Save", exact=True)
    expect(save).to_be_visible()

    rows = panel.locator(".tree-node")
    expect(rows.nth(0)).to_contain_text(parent["name"])
    expect(rows.nth(1)).to_contain_text(s1["name"])
    expect(rows.nth(3)).to_contain_text(s3["name"])
    _drag_below(rows.filter(has_text=s1["name"]), rows.filter(has_text=s3["name"]))
    expect(rows.nth(1)).to_contain_text(s2["name"])
    expect(rows.nth(2)).to_contain_text(s3["name"])
    expect(rows.nth(3)).to_contain_text(s1["name"])

    save.click()
    expect(admin_page.get_by_text("Successfully reordered")).to_be_visible()
    expected = [s2["id"], s3["id"], s1["id"]]
    saved = [cid for cid in sb.category_order() if cid in expected]
    assert saved == expected, f"display order after Save is {saved}, expected {expected}"

    client_page.goto(CLIENT_KB_HOME)
    _expect_child_order(client_page, parent["id"], expected)


@pytest.mark.issue(11963)
def test_category_list_api_children_order_for_client_and_agent(client_page: Page, agent_page: Page,
                                                              reordered_subcategories):
    """Automates 'Subcategory order in api/category-list-with-articles follows display_order'
    step 3: the signed-in client and agent get the children in display order."""
    data = reordered_subcategories
    for role, context in (("client", client_page.request), ("agent", agent_page.request)):
        category = _api_category(context, data["parent_id"])
        assert category is not None, f"{role}: parent category not returned by api/category-list-with-articles"
        ours = [int(c["id"]) for c in (category.get("children") or []) if int(c["id"]) in data["expected"]]
        assert ours == data["expected"], f"{role}: children returned as {ours}, expected {data['expected']}"


@pytest.mark.issue(11963)
def test_visitor_kb_page_order_and_first_subcategory_link(page: Page, reordered_subcategories):
    """Automates 'Subcategory order on the Knowledge Base page for a visitor who is not signed in'."""
    data = reordered_subcategories
    parent_id = data["parent_id"]
    page.goto(CLIENT_KB_HOME)
    links = _child_links(page, parent_id)
    expect(links.first).to_be_visible()
    for position, sub_id in enumerate(data["expected"]):
        expect(links.nth(position)).to_have_attribute("id", f"{CHILD_LINK_PREFIX}{parent_id}_{sub_id}")

    first_id = data["expected"][0]
    links.nth(0).click()
    expect(page).to_have_url(re.compile(r"/category-list/" + re.escape(data["slugs"][first_id]) + r"([?#].*)?$"))
    expect(page.get_by_text(data["names"][first_id]).first).to_be_visible()


@pytest.mark.issue(11963)
def test_card_truncation_keeps_lowest_display_order(client_page: Page, kb_sandbox):
    """Automates 'Only the first subcategories by display order are shown when the card is truncated'.
    With one article on the parent the card shows 3 subcategories and that one article."""
    sb = kb_sandbox
    parent, subs = _own_parent(sb, 8, move_first=False)
    ids = [s["id"] for s in subs]
    expected_order = [ids[7], ids[6]] + ids[:6]
    sb.move_to_top([parent["id"]] + expected_order)

    client_page.goto(CLIENT_KB_HOME)
    _expect_child_order(client_page, parent["id"], expected_order[:6])

    sb.create_article(parent["id"], "parent")
    client_page.reload()
    _expect_child_order(client_page, parent["id"], expected_order[:3])
    expect(client_page.locator(f'a[id^="{ARTICLE_LINK_PREFIX}{parent["id"]}_"]')).to_have_count(1)


@pytest.mark.issue(11963)
def test_reorder_cancel_keeps_order(admin_page: Page, client_page: Page, kb_sandbox):
    """Automates 'Cancel in Reorder keeps the existing subcategory order'."""
    sb = kb_sandbox
    parent, (s1, s2, s3) = _own_parent(sb, 3)
    ids = [s1["id"], s2["id"], s3["id"]]
    before = [cid for cid in sb.category_order() if cid in ids]
    assert before == ids

    panel = _open_reorder_list(admin_page)
    rows = panel.locator(".tree-node")
    expect(rows.nth(1)).to_contain_text(s1["name"])
    _drag_below(rows.filter(has_text=s1["name"]), rows.filter(has_text=s3["name"]))
    expect(rows.nth(3)).to_contain_text(s1["name"])

    panel.get_by_role("button", name="Cancel", exact=True).click()
    expect(admin_page.get_by_role("button", name="Reorder")).to_be_visible()
    after = [cid for cid in sb.category_order() if cid in ids]
    assert after == before, f"display order changed after Cancel: {after} != {before}"

    client_page.goto(CLIENT_KB_HOME)
    _expect_child_order(client_page, parent["id"], before)


@pytest.mark.issue(11963)
def test_top_level_display_order_and_show_subcategories_off(client_page: Page, kb_sandbox):
    """Automates 'Top-level category order and Sort By setting still work'. Settings are saved through
    POST api/category/publish, the call behind the Save button on /admin/kb-category."""
    sb = kb_sandbox
    parent, (sub,) = _own_parent(sb, 1, move_first=False)
    sb.save_settings("display_order", 1, extra_published=[parent["id"]])
    settings = sb.get_json("/api/category/get-category-setting")["data"]
    assert settings["category_order_by"] == "display_order"

    sb.move_to_top([parent["id"]])
    client_page.goto(CLIENT_KB_HOME)
    expect(client_page.locator("#kb_category_box_category_link-0")).to_have_attribute("title", parent["name"])
    _expect_child_order(client_page, parent["id"], [sub["id"]])

    sb.save_settings("display_order", 0, extra_published=[parent["id"]])
    client_page.reload()
    expect(client_page.locator("#kb_category_box_category_link-0")).to_have_attribute("title", parent["name"])
    expect(_child_links(client_page, parent["id"])).to_have_count(0)
    category = _api_category(client_page.request, parent["id"])
    assert category is not None, "parent category not returned by api/category-list-with-articles"
    assert not category.get("children"), "children are still returned with Show Subcategories off"
