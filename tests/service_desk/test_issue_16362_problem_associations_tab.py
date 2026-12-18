import re

import pytest
from playwright.sync_api import Page, expect


PROBLEM_LIST_API = "/service-desk/api/problem-list?limit=50&sort-field=id&sort-order=desc"
ASSOCIATION_FLAGS = ("associated_asset", "associated_change", "associated_ticket")
ASSOCIATIONS_TAB = re.compile(r"^\s*Associations")
ASSOCIATIONS_TAB_NONZERO = re.compile(r"^\s*Associations\s*[1-9]\d*\s*$")
PROBLEM_SEPARATE_TABS = ("Associated Changes", "Associated Tickets", "Associated Assets")


# ---------------------------------------------------------------- helpers

def _api_headers(page: Page):
    """Headers the agent SPA's axios sends; Laravel checks X-XSRF-TOKEN on writes."""
    headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = (
                cookie["value"].replace("%3D", "=").replace("%2B", "+").replace("%2F", "/")
            )
    return headers


def _list_ids(page: Page, url: str, key: str):
    resp = page.request.get(url)
    if not resp.ok:
        return []
    data = resp.json().get("data", {})
    items = data.get(key, []) if isinstance(data, dict) else []
    return [item["id"] for item in items if isinstance(item, dict) and "id" in item]


def _problem_ids(page: Page):
    resp = page.request.get(PROBLEM_LIST_API)
    assert resp.ok, f"problem list failed: {resp.status}"
    body = resp.json()
    return [p["id"] for p in body.get("data", {}).get("problems", [])]


def _record_actions(page: Page, url: str):
    resp = page.request.get(url)
    if not resp.ok:
        return {}
    data = resp.json().get("data", {})
    return data.get("actions", {}) if isinstance(data, dict) else {}


def _actions(page: Page, problem_id):
    return _record_actions(page, f"/service-desk/api/problem-action/{problem_id}")


def _find_problem(page: Page, min_types: int):
    """Return (id, actions) of a problem with at least `min_types` kinds of linked items."""
    for problem_id in _problem_ids(page):
        actions = _actions(page, problem_id)
        linked = sum(1 for flag in ASSOCIATION_FLAGS if actions.get(flag))
        if linked >= min_types:
            return problem_id, actions
    return None, None


def _find_problem_with(page: Page, flags):
    for problem_id in _problem_ids(page):
        actions = _actions(page, problem_id)
        if all(actions.get(flag) for flag in flags):
            return problem_id, actions
    return None, None


def _problem_record(page: Page, problem_id):
    resp = page.request.get(f"/service-desk/api/problem/{problem_id}")
    assert resp.ok, f"problem fetch failed: {resp.status}"
    return resp.json().get("data", {})


def _open_problem(page: Page, problem_id):
    """Open the problem view and wait until its tab list has been resolved."""
    with page.expect_response(lambda r: "/service-desk/api/problem-action/" in r.url):
        page.goto(f"/service-desk/problem/{problem_id}/show")
    expect(page.get_by_role("tab", name="Details")).to_be_visible()
    expect(page.get_by_role("tab", name="Activity Log")).to_be_visible()


def _associations_count(page: Page) -> int:
    tab = page.get_by_role("tab", name=ASSOCIATIONS_TAB)
    if tab.count() == 0:
        return 0
    match = re.search(r"(\d+)", tab.first.inner_text())
    return int(match.group(1)) if match else 0


def _expect_associations_count(page: Page, count: int):
    if count == 0:
        expect(page.get_by_role("tab", name=ASSOCIATIONS_TAB_NONZERO)).to_have_count(0)
    else:
        expect(
            page.get_by_role("tab", name=re.compile(rf"^\s*Associations\s*{count}\s*$"))
        ).to_be_visible()


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16362)
def test_problem_view_has_single_associations_tab(admin_page: Page):
    """Automates: Problem view shows one Associations tab in place of the separate Associated tabs."""
    problem_id, actions = _find_problem(admin_page, min_types=2)
    if problem_id is None:
        pytest.skip("Needs a problem with at least two kinds of linked items (change/ticket/asset).")

    admin_page.goto(f"/service-desk/problem/{problem_id}/show")

    expect(admin_page.get_by_role("tab", name="Details")).to_be_visible()

    associations_tab = admin_page.get_by_role("tab", name=ASSOCIATIONS_TAB)
    expect(associations_tab).to_be_visible()

    for separate in PROBLEM_SEPARATE_TABS:
        expect(admin_page.get_by_role("tab", name=separate, exact=True)).to_have_count(0)

    associations_tab.click()
    expect(associations_tab).to_have_attribute("aria-selected", "true")


@pytest.mark.issue(16362)
def test_problem_associations_tab_lists_linked_change(admin_page: Page):
    """Automates: Associations tab with all association types linked to a problem (change section shown)."""
    found = None
    for problem_id in _problem_ids(admin_page):
        if _actions(admin_page, problem_id).get("associated_change"):
            found = problem_id
            break
    if found is None:
        pytest.skip("Needs a problem with a linked change.")

    admin_page.goto(f"/service-desk/problem/{found}/show")

    associations_tab = admin_page.get_by_role("tab", name=ASSOCIATIONS_TAB)
    expect(associations_tab).to_be_visible()
    expect(admin_page.get_by_role("tab", name="Associated Changes", exact=True)).to_have_count(0)

    associations_tab.click()
    expect(admin_page.get_by_role("tabpanel").filter(has_text=re.compile(r"#CHN-\d+")).first).to_be_visible()


@pytest.mark.issue(16362)
def test_problem_view_details_and_activity_tabs_still_work(admin_page: Page):
    """Automates: Regression - Details and Activity Log tabs still work on the problem view."""
    ids = _problem_ids(admin_page)
    if not ids:
        pytest.skip("Needs at least one problem.")

    admin_page.goto(f"/service-desk/problem/{ids[0]}/show")

    details_tab = admin_page.get_by_role("tab", name="Details")
    expect(details_tab).to_be_visible()
    expect(details_tab).to_have_attribute("aria-selected", "true")

    activity_tab = admin_page.get_by_role("tab", name="Activity Log")
    expect(activity_tab).to_be_visible()
    activity_tab.click()
    expect(activity_tab).to_have_attribute("aria-selected", "true")

    details_tab.click()
    expect(details_tab).to_have_attribute("aria-selected", "true")


@pytest.mark.issue(16362)
def test_problem_associations_tab_change_and_ticket_full(admin_page: Page):
    """Automates: Problem view shows one Associations tab in place of the separate Associated tabs
    (API flags, counted tab, change item in the pane, change link opens the change view)."""
    problem_id, actions = _find_problem_with(admin_page, ("associated_change", "associated_ticket"))
    if problem_id is None:
        pytest.skip("Needs a problem with a linked change and a linked ticket.")

    assert actions["associated_change"] is True
    assert actions["associated_ticket"] is True

    change = _problem_record(admin_page, problem_id).get("change") or {}
    if not change.get("id") or not change.get("subject"):
        pytest.skip("Problem record did not return its linked change.")

    _open_problem(admin_page, problem_id)

    # one change + at least one ticket: the count on the single tab is at least 2
    associations_tab = admin_page.get_by_role("tab", name=re.compile(r"^\s*Associations\s*([2-9]|\d{2,})\s*$"))
    expect(associations_tab).to_be_visible()
    for separate in PROBLEM_SEPARATE_TABS:
        expect(admin_page.get_by_role("tab", name=separate, exact=True)).to_have_count(0)

    associations_tab.click()
    expect(associations_tab).to_have_attribute("aria-selected", "true")

    pane = admin_page.get_by_role("tabpanel")
    expect(pane).to_contain_text(change["subject"])

    change_link = pane.get_by_role("link", name=re.compile(re.escape(change["subject"]))).first
    expect(change_link).to_have_attribute(
        "href", re.compile(rf"/service-desk/changes/{change['id']}/show")
    )

    with admin_page.context.expect_page() as new_page_info:
        change_link.click()
    new_page = new_page_info.value
    expect(new_page).to_have_url(re.compile(rf"/service-desk/changes/{change['id']}/show"))
    new_page.close()


@pytest.mark.issue(16362)
def test_problem_associations_count_updates_on_ticket_attach_detach(admin_page: Page):
    """Automates: Associations tab count and sections update after attach and detach."""
    ids = _problem_ids(admin_page)
    if not ids:
        pytest.skip("Needs at least one problem.")
    problem_id = ids[0]

    resp = admin_page.request.get(
        f"/service-desk/api/dependency/tickets_based_on_problem?supplements={problem_id}"
    )
    assert resp.ok, f"ticket options failed: {resp.status}"
    tickets = resp.json().get("data", {}).get("tickets", [])
    if not tickets:
        pytest.skip("Needs an open ticket that is not linked to the problem.")
    ticket = tickets[0]
    number_match = re.match(r"^\(([^)]*)\)", ticket.get("name", ""))
    ticket_number = number_match.group(1) if number_match else ""

    had_tickets_before = bool(_actions(admin_page, problem_id).get("associated_ticket"))

    _open_problem(admin_page, problem_id)
    before = _associations_count(admin_page)

    headers = _api_headers(admin_page)
    attach = admin_page.request.post(
        f"/service-desk/api/problem-attach-ticket/{problem_id}",
        data={"ticket_ids": [ticket["id"]]},
        headers=headers,
    )
    assert attach.ok, f"attach failed: {attach.status}"
    detached = False
    try:
        _open_problem(admin_page, problem_id)
        _expect_associations_count(admin_page, before + 1)

        admin_page.get_by_role("tab", name=ASSOCIATIONS_TAB).click()
        if ticket_number:
            expect(admin_page.get_by_role("tabpanel")).to_contain_text(ticket_number)

        detach = admin_page.request.delete(
            f"/service-desk/api/problem-detach-ticket/{problem_id}/{ticket['id']}",
            headers=headers,
        )
        assert detach.ok, f"detach failed: {detach.status}"
        detached = True

        _open_problem(admin_page, problem_id)
        _expect_associations_count(admin_page, before)

        if not had_tickets_before:
            assert _actions(admin_page, problem_id).get("associated_ticket") is False
    finally:
        if not detached:
            admin_page.request.delete(
                f"/service-desk/api/problem-detach-ticket/{problem_id}/{ticket['id']}",
                headers=headers,
            )


@pytest.mark.issue(16362)
def test_problem_associations_all_types_and_change_detach(admin_page: Page):
    """Automates: Associations tab with all association types linked to a problem
    (single counted tab, change shown, count drops by one after the change is detached and the
    Associate menu offers Attach Existing Change again)."""
    problem_id, _ = _find_problem_with(admin_page, ASSOCIATION_FLAGS)
    if problem_id is None:
        pytest.skip("Needs a problem with a change, assets and tickets linked.")

    change = _problem_record(admin_page, problem_id).get("change") or {}
    if not change.get("id"):
        pytest.skip("Problem record did not return its linked change.")

    _open_problem(admin_page, problem_id)
    for separate in PROBLEM_SEPARATE_TABS:
        expect(admin_page.get_by_role("tab", name=separate, exact=True)).to_have_count(0)

    # change + at least one asset + at least one ticket
    expect(
        admin_page.get_by_role("tab", name=re.compile(r"^\s*Associations\s*([3-9]|\d{2,})\s*$"))
    ).to_be_visible()
    before = _associations_count(admin_page)

    admin_page.get_by_role("tab", name=ASSOCIATIONS_TAB).click()
    if change.get("subject"):
        expect(admin_page.get_by_role("tabpanel")).to_contain_text(change["subject"])

    headers = _api_headers(admin_page)
    detach = admin_page.request.delete(
        f"/service-desk/api/problem-detach-change/{problem_id}/{change['id']}", headers=headers
    )
    assert detach.ok, f"detach change failed: {detach.status}"
    try:
        _open_problem(admin_page, problem_id)
        _expect_associations_count(admin_page, before - 1)

        admin_page.get_by_role("button", name="Associate", exact=True).first.click()
        expect(admin_page.get_by_role("menuitem", name="Attach Existing Change")).to_be_visible()
    finally:
        reattach = admin_page.request.post(
            f"/service-desk/api/problem-attach-change/{problem_id}/{change['id']}", headers=headers
        )
        assert reattach.ok, f"re-attach change failed: {reattach.status}"


@pytest.mark.issue(16362)
def test_problem_associations_read_only_for_agent_without_permission(agent_page: Page):
    """Automates: Agent without attach/detach permission sees associations read-only."""
    problem_id, actions = _find_problem(agent_page, min_types=1)
    if problem_id is None:
        pytest.skip("Agent sees no problem with linked items.")
    if actions.get("problem_attach_detach"):
        pytest.skip("The agent fixture has the attach/detach permission; needs a restricted agent.")

    assert actions.get("problem_attach_detach") is False

    _open_problem(agent_page, problem_id)

    associations_tab = agent_page.get_by_role("tab", name=ASSOCIATIONS_TAB_NONZERO)
    expect(associations_tab).to_be_visible()
    expect(agent_page.get_by_role("button", name="Associate", exact=True)).to_have_count(0)

    associations_tab.click()
    expect(associations_tab).to_have_attribute("aria-selected", "true")
    expect(agent_page.get_by_role("tabpanel")).to_be_visible()


@pytest.mark.issue(16362)
def test_change_view_has_single_associations_tab(admin_page: Page):
    """Automates: Change view combines its associations under one Associations tab."""
    change_flags = ("associated_assets", "associated_tickets", "associated_releases")
    found = None
    for change_id in _list_ids(admin_page, "/service-desk/api/change-list?limit=50&sort-field=id&sort-order=desc", "changes"):
        actions = _record_actions(admin_page, f"/service-desk/api/change-action/{change_id}")
        if any(actions.get(flag) for flag in change_flags):
            found = change_id
            break
    if found is None:
        pytest.skip("Needs a change with linked assets, tickets or releases.")

    admin_page.goto(f"/service-desk/changes/{found}/show")
    expect(admin_page.get_by_role("tab", name="Details")).to_be_visible()

    associations_tab = admin_page.get_by_role("tab", name=ASSOCIATIONS_TAB_NONZERO)
    expect(associations_tab).to_be_visible()

    for separate in ("Associated Assets", "Associated Releases", "Associated Cabs", "Associated Tickets"):
        expect(admin_page.get_by_role("tab", name=separate, exact=True)).to_have_count(0)

    associations_tab.click()
    expect(associations_tab).to_have_attribute("aria-selected", "true")
    expect(admin_page.get_by_role("tabpanel")).to_be_visible()


@pytest.mark.issue(16362)
@pytest.mark.parametrize(
    "list_url,list_key,action_url,flags,view_url,separate_tabs",
    [
        (
            "/service-desk/api/release-list?limit=50", "releases", "/service-desk/api/release-action/{id}",
            ("associated_asset", "associated_change"), "/service-desk/releases/{id}/show",
            ("Associated Assets", "Associated Changes"),
        ),
        (
            "/service-desk/api/asset-list?limit=50", "assets", "/service-desk/api/asset-action/{id}",
            ("associated_problems_tab_viewable", "associated_changes_tab_viewable",
             "associated_releases_tab_viewable", "associated_tickets_tab_viewable"),
            "/service-desk/assets/{id}/show",
            ("Associated Problems", "Associated Changes", "Associated Releases", "Associated Tickets"),
        ),
        (
            "/service-desk/api/contract-list?limit=50", "contracts", "/service-desk/api/contract-action/{id}",
            ("associated_asset",), "/service-desk/contracts/{id}/show",
            ("Associated Assets",),
        ),
    ],
    ids=["release", "asset", "contract"],
)
def test_other_service_desk_views_have_single_associations_tab(
    admin_page: Page, list_url, list_key, action_url, flags, view_url, separate_tabs
):
    """Automates: Release, asset and contract views use the same Associations tab."""
    found = None
    for record_id in _list_ids(admin_page, list_url, list_key):
        actions = _record_actions(admin_page, action_url.format(id=record_id))
        if any(actions.get(flag) for flag in flags):
            found = record_id
            break
    if found is None:
        pytest.skip("Needs a record with linked items in this module.")

    admin_page.goto(view_url.format(id=found))
    expect(admin_page.get_by_role("tab", name="Details")).to_be_visible()

    associations_tab = admin_page.get_by_role("tab", name=ASSOCIATIONS_TAB_NONZERO)
    expect(associations_tab).to_be_visible()
    for separate in separate_tabs:
        expect(admin_page.get_by_role("tab", name=separate, exact=True)).to_have_count(0)

    associations_tab.click()
    expect(associations_tab).to_have_attribute("aria-selected", "true")
    expect(admin_page.get_by_role("tabpanel")).to_be_visible()


@pytest.mark.issue(16362)
def test_problem_view_tabs_content_no_reload_and_refresh_keeps_tab(admin_page: Page):
    """Automates: Regression - Details and Activity Log tabs still work on the problem view
    (details content, log entries, no page reload, refresh keeps the selected tab)."""
    ids = _problem_ids(admin_page)
    if not ids:
        pytest.skip("Needs at least one problem.")

    _open_problem(admin_page, ids[0])

    details_tab = admin_page.get_by_role("tab", name="Details")
    expect(details_tab).to_have_attribute("aria-selected", "true")
    expect(admin_page.get_by_role("heading", name="Description")).to_be_visible()

    admin_page.evaluate("window.__issue16362NoReload = true")

    activity_tab = admin_page.get_by_role("tab", name="Activity Log")
    activity_tab.click()
    expect(activity_tab).to_have_attribute("aria-selected", "true")
    expect(admin_page.locator("#activity_log_div")).to_be_visible()
    # the sort control renders only when the log has entries
    expect(admin_page.locator("#sort_btn")).to_be_visible()

    details_tab.click()
    expect(details_tab).to_have_attribute("aria-selected", "true")
    expect(admin_page.get_by_role("heading", name="Description")).to_be_visible()
    assert admin_page.evaluate("window.__issue16362NoReload === true")

    activity_tab.click()
    expect(activity_tab).to_have_attribute("aria-selected", "true")

    with admin_page.expect_response(lambda r: re.search(r"/service-desk/api/problem/\d+", r.url) is not None):
        admin_page.get_by_role("button", name="Refresh").click()

    expect(admin_page.get_by_role("tab", name="Activity Log")).to_have_attribute("aria-selected", "true")
    assert admin_page.evaluate("window.__issue16362NoReload === true")
