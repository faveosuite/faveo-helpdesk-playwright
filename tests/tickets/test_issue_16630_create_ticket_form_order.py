import re

import pytest
from playwright.sync_api import Page, expect

FORMS_LIST = "/new/forms/ticket/list"
CREATE_TICKET = "/newticket"
CLIENT_CREATE_TICKET = "/create-ticket"
REORDER_HINT = "Drag the rows into the order you want, then save."


def _active_ticket_forms(page: Page, panel: str = ""):
    """Active ticket forms offered on Create Ticket (GET from/forms/ticket), in the order the page uses."""
    url = "/from/forms/ticket" + ("?panel=" + panel if panel else "")
    resp = page.request.get(url)
    assert resp.ok, f"{url} returned {resp.status}"
    return resp.json()["data"]["data"]


def _all_ticket_forms(admin_page: Page):
    """Every ticket form with its flags (GET ticket/forms/ticket, admin only)."""
    resp = admin_page.request.get("/ticket/forms/ticket?limit=100")
    assert resp.ok, f"ticket/forms/ticket returned {resp.status}"
    return resp.json()["data"]["data"]


def _default_form(admin_page: Page):
    for form in _all_ticket_forms(admin_page):
        if int(form.get("is_default") or 0) == 1:
            return form
    return None


def _default_form_name(admin_page: Page):
    form = _default_form(admin_page)
    return form["name"] if form else None


def _open_reorder(admin_page: Page):
    admin_page.goto(FORMS_LIST)
    expect(admin_page.get_by_role("heading", name="Ticket Forms")).to_be_visible()
    admin_page.get_by_role("button", name="Reorder").or_(
        admin_page.get_by_role("link", name="Reorder")
    ).first.click()
    hint = admin_page.get_by_text(REORDER_HINT)
    expect(hint).to_be_visible()
    return hint.bounding_box()


def _close_reorder(admin_page: Page):
    admin_page.get_by_role("button", name=re.compile(r"Cancel")).first.click()


def _row_y(admin_page: Page, name: str, hint_box):
    row = admin_page.get_by_text(name, exact=True).first
    expect(row).to_be_visible()
    box = row.bounding_box()
    if box is None or (hint_box and box["y"] < hint_box["y"]):
        return None
    return box


def _first_in_reorder(admin_page: Page, names):
    """Topmost of the given form names in Form Builder > Forms > Reorder; leaves without saving."""
    hint_box = _open_reorder(admin_page)
    best = None
    for name in names:
        box = _row_y(admin_page, name, hint_box)
        if box is not None and (best is None or box["y"] < best[0]):
            best = (box["y"], name)
    _close_reorder(admin_page)
    assert best is not None, "None of the forms was found in the Reorder list"
    return best[1]


def _first_active_form_in_reorder(admin_page: Page, active_names):
    return _first_in_reorder(admin_page, active_names)


def _selected_form(page: Page, name: str):
    """The selected value of the Forms dropdown (DynamicSelect renders it as div.selected)."""
    return page.locator("div.selected[title]").filter(
        has_text=re.compile(r"^\s*" + re.escape(name) + r"\s*$")
    ).first


def _expected_first_form(admin_page: Page):
    active = _active_ticket_forms(admin_page)
    if len(active) < 2:
        pytest.skip("Precondition: at least two active ticket forms are needed")
    expected = _first_active_form_in_reorder(admin_page, [f["name"] for f in active])
    if expected == _default_form_name(admin_page):
        pytest.skip("Precondition: put an active non-default form at the top of Form Builder > Forms > Reorder")
    return expected


def _form_id(forms, name):
    for form in forms:
        if form["name"] == name:
            return int(form["id"])
    raise AssertionError(f"Form '{name}' not found")


def _is_render_form(response):
    return "/render/form" in response.url and "mode=render" in response.url


@pytest.mark.issue(16630)
def test_admin_create_ticket_opens_first_form_in_reorder_list(admin_page: Page):
    """Automates: Agent Create Ticket opens the first active form in the Reorder list, not the Default form (Issues 1 and 2)."""
    expected = _expected_first_form(admin_page)

    admin_page.goto(CREATE_TICKET)
    expect(admin_page.get_by_text("Forms", exact=True).first).to_be_visible()
    expect(_selected_form(admin_page, expected)).to_be_visible()


@pytest.mark.issue(16630)
def test_form_list_for_create_ticket_starts_with_reorder_first(admin_page: Page):
    """Automates the API step of: Agent Create Ticket opens the first active form in the Reorder list."""
    expected = _expected_first_form(admin_page)

    forms = _active_ticket_forms(admin_page)
    assert forms[0]["name"] == expected, (
        f"from/forms/ticket starts with '{forms[0]['name']}', expected '{expected}' from the saved Reorder order"
    )


@pytest.mark.issue(16630)
def test_agent_create_ticket_follows_saved_form_order(admin_page: Page, agent_page: Page):
    """Automates: Agent (non-admin) Create Ticket follows the saved form order."""
    expected = _expected_first_form(admin_page)

    agent_page.goto(CREATE_TICKET)
    expect(agent_page.get_by_text("Forms", exact=True).first).to_be_visible()
    expect(_selected_form(agent_page, expected)).to_be_visible()


@pytest.mark.issue(16630)
def test_reorder_shows_default_badge_loads_first_form_fields_and_keeps_default_flag(admin_page: Page):
    """Automates: Agent Create Ticket opens the first active form in the Reorder list (Default badge, form fields, is_default unchanged)."""
    default_before = _default_form(admin_page)
    assert default_before is not None, "No ticket form is flagged Default"

    hint_box = _open_reorder(admin_page)
    default_row = _row_y(admin_page, default_before["name"], hint_box)
    assert default_row is not None, "Default form is not listed in Reorder"
    badges = admin_page.get_by_text("Default", exact=True)
    expect(badges.first).to_be_visible()
    badge_on_row = False
    for i in range(badges.count()):
        box = badges.nth(i).bounding_box()
        if box and abs((box["y"] + box["height"] / 2) - (default_row["y"] + default_row["height"] / 2)) < default_row["height"] + 8:
            badge_on_row = True
    assert badge_on_row, "The 'Default' badge is not on the Default form's row"
    _close_reorder(admin_page)

    expected = _expected_first_form(admin_page)
    expected_id = _form_id(_active_ticket_forms(admin_page), expected)

    with admin_page.expect_response(_is_render_form) as info:
        admin_page.goto(CREATE_TICKET)
    response = info.value
    assert f"id={expected_id}" in response.url, (
        f"Create Ticket loaded fields from {response.url}, expected form id {expected_id} ('{expected}')"
    )
    assert response.json()["data"]["name"] == expected
    expect(_selected_form(admin_page, expected)).to_be_visible()

    default_after = _default_form(admin_page)
    assert default_after is not None and int(default_after["id"]) == int(default_before["id"]), (
        "Opening Create Ticket must not move the Default flag"
    )


@pytest.mark.issue(16630)
def test_inactive_form_is_skipped_on_create_ticket(admin_page: Page):
    """Automates: Inactive form at the top of the Reorder list is skipped on Create Ticket."""
    inactive = [f["name"] for f in _all_ticket_forms(admin_page) if int(f.get("is_active") or 0) == 0]
    if not inactive:
        pytest.skip("Precondition: at least one inactive ticket form is needed")

    active = _active_ticket_forms(admin_page)
    active_names = [f["name"] for f in active]
    for name in inactive:
        assert name not in active_names, f"Inactive form '{name}' is offered by from/forms/ticket"

    expected = _expected_first_form(admin_page)
    assert active_names[0] == expected, (
        f"from/forms/ticket starts with '{active_names[0]}', expected first active form '{expected}'"
    )

    admin_page.goto(CREATE_TICKET)
    selected = _selected_form(admin_page, expected)
    expect(selected).to_be_visible()
    selected.click()
    options = admin_page.get_by_role("option")
    expect(options.first).to_be_visible()
    expect(options.first).to_have_text(re.compile(r"^\s*" + re.escape(expected) + r"\s*$"))
    for name in inactive:
        expect(admin_page.get_by_role("option", name=name, exact=True)).to_have_count(0)
    admin_page.keyboard.press("Escape")


@pytest.mark.issue(16630)
def test_agent_can_switch_to_another_form(admin_page: Page, agent_page: Page):
    """Automates: Agent (non-admin) Create Ticket follows the saved form order (switching to Create Ticket Form)."""
    expected = _expected_first_form(admin_page)
    default = _default_form(admin_page)
    default_name = default["name"]
    default_id = int(default["id"])

    agent_page.goto(CREATE_TICKET)
    selected = _selected_form(agent_page, expected)
    expect(selected).to_be_visible()
    selected.click()

    with agent_page.expect_response(
        lambda r: _is_render_form(r) and f"id={default_id}" in r.url
    ) as info:
        agent_page.get_by_role("option", name=default_name, exact=True).click()
    response = info.value
    assert response.ok
    assert response.json()["data"]["name"] == default_name
    expect(_selected_form(agent_page, default_name)).to_be_visible()


@pytest.mark.issue(16630)
def test_client_create_ticket_uses_saved_order_of_contact_forms(admin_page: Page, client_page: Page):
    """Automates: Client panel Create Ticket uses the saved order among forms shown to contacts."""
    flags = {f["name"]: f for f in _all_ticket_forms(admin_page)}
    client_forms = _active_ticket_forms(client_page, panel="client")
    if len(client_forms) < 2:
        pytest.skip("Precondition: at least two active forms with 'Display the form to the contacts' enabled are needed")

    for form in client_forms:
        assert int(flags[form["name"]].get("is_user_form") or 0) == 1, (
            f"Form '{form['name']}' is offered on the client panel without being shown to contacts"
        )

    names = [f["name"] for f in client_forms]
    expected = _first_in_reorder(admin_page, names)
    if expected == _default_form_name(admin_page):
        pytest.skip("Precondition: put a non-default contact form first among contact forms in Reorder")
    expected_id = _form_id(client_forms, expected)

    assert names[0] == expected, (
        f"from/forms/ticket?panel=client starts with '{names[0]}', expected '{expected}' from the saved Reorder order"
    )

    with client_page.expect_response(_is_render_form) as info:
        client_page.goto(CLIENT_CREATE_TICKET)
    response = info.value
    assert f"id={expected_id}" in response.url, (
        f"Client Create Ticket loaded {response.url}, expected form id {expected_id} ('{expected}')"
    )
    expect(_selected_form(client_page, expected)).to_be_visible()
