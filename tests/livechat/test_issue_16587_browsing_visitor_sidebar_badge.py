import re
import uuid

import pytest
from playwright.sync_api import Page, expect

INCOMING_PATH = "/panel/live-chat/connect/incoming"
LISTS_API = "/api/livechat/lists"
WIDGETS_API = "/api/livechat/settings/widgets"
LOGIN_API = "/api/livechat/post/login"
MESSAGE_API = "/api/livechat/message"
LEFT_API = "/api/livechat/left"

# From app/Plugins/LiveChat/views/js/components/Agent/WaitingBadge.vue
BADGE_SELECTOR = '[data-testid="lc-waiting-badge"]'
BADGE_WAITING_CLASS = re.compile(r"lc-rail-badge--waiting")
# From resources/assets/js/components/Navigation/NavigationLayout.vue (data-rail-parent = item name)
RAIL_ENTRY_SELECTOR = '#sidebar [data-rail-parent="Live Chat"]'

# The badge refreshes on realtime events and, failing those, polls every 60 s.
BADGE_REFRESH_TIMEOUT = 75000


def _first_widget_id(admin_page: Page) -> str:
    resp = admin_page.request.get(WIDGETS_API, params={"limit": 1})
    if resp.status != 200:
        pytest.skip(f"cannot list live chat widgets (HTTP {resp.status})")
    rows = resp.json().get("data", {}).get("data", [])
    if not rows:
        pytest.skip("no live chat widget configured")
    return str(rows[0]["id"])


def _inbox_total(agent_page: Page) -> int:
    resp = agent_page.request.get(LISTS_API, params={"category": "inbox", "page": 1, "limit": 1})
    if resp.status != 200:
        pytest.skip(f"agent cannot read live chat lists (HTTP {resp.status})")
    return int(resp.json().get("data", {}).get("total", 0))


def _open_panel_and_read_badge(agent_page: Page) -> int:
    """Open the Live chat screen, wait for the badge's first count read, return the shown number."""
    with agent_page.expect_response(
        lambda r: LISTS_API in r.url and "category=inbox" in r.url and "limit=1" in r.url
    ):
        agent_page.goto(INCOMING_PATH)
    expect(agent_page.locator(RAIL_ENTRY_SELECTOR)).to_be_visible()
    agent_page.wait_for_load_state("networkidle")
    badge = agent_page.locator(BADGE_SELECTOR)
    if badge.count() == 0:
        return 0
    text = badge.inner_text().strip()
    if not text.isdigit():
        pytest.skip(f"badge shows '{text}', cannot compare exactly")
    return int(text)


def _visitor_opens_widget(page: Page, widget_id: str) -> dict:
    """A signed-out visitor loads the widget; the widget logs in and creates (or resumes) a browsing chat."""
    try:
        with page.expect_response(
            lambda r: LOGIN_API in r.url and r.request.method == "POST", timeout=20000
        ) as info:
            page.goto(f"/api/livechat/widget/{widget_id}")
    except Exception:
        pytest.skip("widget did not log the visitor in (cookie consent, trusted domains or ban in place)")
    body = info.value.json()
    data = body.get("data") or {}
    if not data.get("cid"):
        pytest.skip(f"widget login returned no chat: {body}")
    return data


def _xsrf_header(page: Page) -> dict:
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            value = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
            return {"X-XSRF-TOKEN": value}
    pytest.skip("no XSRF-TOKEN cookie in the visitor session")


def _visitor_post(page: Page, path: str, widget_id: str, visitor: dict, payload: dict):
    """Send a widget command the way the widget does (session + encrypted visitor token)."""
    headers = {"Accept": "application/json"}
    headers.update(_xsrf_header(page))
    token = visitor.get(f"Faveo-Socket-User-ID-{widget_id}")
    if token:
        headers[f"Faveo-Socket-User-ID-{widget_id}"] = str(token)
    data = {"wid": widget_id, "cid": str(visitor["cid"])}
    data.update(payload)
    return page.request.post(path, data=data, headers=headers)


def _chat_row(agent_page: Page, cid: str):
    """The chat as the agent's list API returns it (no category = every chat this agent may see)."""
    resp = agent_page.request.get(
        LISTS_API, params={"page": 1, "limit": 100, "sort-field": "created_at", "sort-order": "desc"}
    )
    assert resp.status == 200, f"lists API returned {resp.status}"
    for row in resp.json()["data"]["data"]:
        if str(row.get("id")) == cid:
            return row
    return None


@pytest.mark.issue(16587)
def test_browsing_visitor_does_not_raise_sidebar_badge(admin_page: Page, agent_page: Page, page: Page):
    """Automates: 'Sidebar Live Chat badge does not count a visitor who only opened a page with the widget'."""
    widget_id = _first_widget_id(admin_page)
    _inbox_total(agent_page)  # skips when this agent lacks access_livechat

    baseline = _open_panel_and_read_badge(agent_page)

    _visitor_opens_widget(page, widget_id)

    # Reload so the badge re-reads its count (it does so on mount).
    with agent_page.expect_response(
        lambda r: LISTS_API in r.url and "category=inbox" in r.url and "limit=1" in r.url
    ):
        agent_page.reload()
    expect(agent_page.locator(RAIL_ENTRY_SELECTOR)).to_be_visible()
    agent_page.wait_for_load_state("networkidle")

    badge = agent_page.locator(BADGE_SELECTOR)
    if baseline == 0:
        expect(badge).to_have_count(0)
    else:
        expect(badge).to_have_text(str(baseline))


@pytest.mark.issue(16587)
def test_browsing_visitor_still_listed_in_traffic(admin_page: Page, agent_page: Page, page: Page):
    """Automates: 'Browsing visitors are still listed in Live Chat > Traffic' (surrounding feature)."""
    widget_id = _first_widget_id(admin_page)
    _inbox_total(agent_page)

    visitor = _visitor_opens_widget(page, widget_id)
    cid = str(visitor["cid"])

    resp = agent_page.request.get(
        LISTS_API, params={"category": "inbox", "page": 1, "limit": 100, "sort-field": "created_at", "sort-order": "desc"}
    )
    assert resp.status == 200
    rows = resp.json()["data"]["data"]
    if cid not in [str(r.get("id")) for r in rows]:
        # The fix may move browsing visitors out of 'inbox'; they must still be in Traffic somewhere.
        agent_page.goto(INCOMING_PATH)
        browsing_tab = agent_page.get_by_text("Browsing", exact=True).first
        expect(browsing_tab).to_be_visible()
        browsing_tab.click()
        expect(agent_page.get_by_text(str(visitor.get("user_name", ""))).first).to_be_visible()
    else:
        agent_page.goto(INCOMING_PATH)
        expect(agent_page.get_by_text("Browsing", exact=True).first).to_be_visible()


@pytest.mark.issue(16587)
def test_chat_lists_refused_without_login(page: Page):
    """Automates part of: 'Badge for an agent who has no access to the Live Chat lists' (signed-out request)."""
    marker = uuid.uuid4().hex[:8]
    resp = page.request.get(LISTS_API, params={"category": "inbox", "limit": 1, "search-query": marker}, max_redirects=0)
    assert resp.status in (302, 401, 403, 419), f"unexpected status {resp.status}"
    if resp.status == 302:
        assert re.search(r"login", resp.headers.get("location", ""), re.I)


@pytest.mark.issue(16587)
def test_badge_rises_when_visitor_starts_chat(admin_page: Page, agent_page: Page, page: Page):
    """Automates: 'Sidebar badge appears or goes up once the visitor starts the chat'.

    The visitor is already on the widget page when the baseline is read, so while the
    bug exists the browsing visitor is already in the baseline and sending a message
    does not raise the badge: the +1 assertion then fails.
    """
    widget_id = _first_widget_id(admin_page)
    _inbox_total(agent_page)

    visitor = _visitor_opens_widget(page, widget_id)
    baseline = _open_panel_and_read_badge(agent_page)
    if baseline >= 99:
        pytest.skip("badge already at 99+, a +1 cannot be seen")

    marker = uuid.uuid4().hex[:8]
    resp = _visitor_post(page, MESSAGE_API, widget_id, visitor, {
        "message": f"Hello {marker}",
        "formData": [],
        "identifier": f"qa-16587-{marker}",
    })
    assert resp.status == 200, f"visitor message refused: HTTP {resp.status} {resp.text()[:200]}"

    badge = agent_page.locator(BADGE_SELECTOR)
    # No reload: the badge must pick the change up by itself.
    expect(badge).to_have_text(str(baseline + 1), timeout=BADGE_REFRESH_TIMEOUT)
    expect(badge).to_have_class(BADGE_WAITING_CLASS, timeout=BADGE_REFRESH_TIMEOUT)
    expect(badge).to_have_attribute("title", re.compile(r"\b[1-9]\d* waiting for a reply"))


@pytest.mark.issue(16587)
def test_browsing_tab_lists_visitor_left_and_resume_without_duplicate(admin_page: Page, agent_page: Page, page: Page):
    """Automates: 'Browsing visitors are still listed in Live Chat > Traffic' (Browsing tab, left state, no duplicate on return)."""
    widget_id = _first_widget_id(admin_page)
    _inbox_total(agent_page)

    visitor = _visitor_opens_widget(page, widget_id)
    cid = str(visitor["cid"])
    name = str(visitor.get("user_name") or "")
    assert name, "widget login returned no visitor name"

    # Browsing tab lists the visitor.
    agent_page.goto(INCOMING_PATH)
    browsing_tab = agent_page.get_by_role("tab", name=re.compile(r"^\s*Browsing\b"))
    expect(browsing_tab).to_be_visible()
    browsing_tab.click()
    expect(browsing_tab).to_have_attribute("aria-selected", "true")
    expect(agent_page.locator("#lc-traffic").get_by_text(name).first).to_be_visible()

    row = _chat_row(agent_page, cid)
    assert row is not None, "browsing visitor's chat is missing from the agent's chat list"
    assert row.get("visitor_left_at") is None

    # The visitor leaves the site (what the widget's page-hide beacon sends).
    resp = _visitor_post(page, LEFT_API, widget_id, visitor, {})
    assert resp.status == 200, f"visitor-left refused: HTTP {resp.status}"
    row = _chat_row(agent_page, cid)
    assert row is not None
    assert row.get("visitor_left_at"), "chat is not marked as left after the visitor left"

    # Same visitor session comes back: the same chat resumes, no second row.
    return_page = page.context.new_page()
    returned = _visitor_opens_widget(return_page, widget_id)
    assert str(returned["cid"]) == cid, "a returning visitor got a second chat row"
    row = _chat_row(agent_page, cid)
    assert row is not None
    assert row.get("visitor_left_at") is None, "left state not cleared when the visitor came back"
    return_page.close()
