import re
import uuid

import pytest
from playwright.sync_api import Page, expect

# admin panel routes carry the '/admin' prefix, agent panel routes '/panel' (router/prefixRoutes.js)
AGENT_LIST_PATH = "/admin/agent/list"
# route 'agent.agents.edit' (agentRoutes.js 'agent/:id/edit'), the page in the reporter's screenshot
EDIT_PATH = "/panel/agent/{id}/edit"

EDIT_TITLE = "Edit Agent"
SAVED_MESSAGE = "Agent saved successfully"
INVALID_PHONE = "Invalid phone number"
REQUIRED_MESSAGE = "This field is required"
INVALID_EMAIL_MESSAGE = "Please type a valid email address"


# ---------------------------------------------------------------- API helpers

def _headers(page: Page) -> dict:
    token = page.locator('meta[name="csrf-token"]').first.get_attribute("content") or ""
    return {
        "X-CSRF-TOKEN": token,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json",
    }


def _list_from(body, key=None):
    data = body.get("data", body) if isinstance(body, dict) else body
    if key and isinstance(data, dict) and key in data:
        data = data[key]
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    return data if isinstance(data, list) else []


def _first_id(page: Page, path: str, key=None):
    resp = page.request.get(path, headers=_headers(page))
    assert resp.ok, f"{path} returned {resp.status}"
    items = _list_from(resp.json(), key)
    assert items, f"{path} returned no items"
    return items[0]["id"]


def _agent_role_id(page: Page):
    resp = page.request.get("/api/manage-roles?types[0]=agent&limit=50", headers=_headers(page))
    assert resp.ok, f"api/manage-roles returned {resp.status}"
    roles = _list_from(resp.json())
    assert roles, "no agent roles available"
    for role in roles:
        if "agent" in str(role.get("name", "")).lower():
            return role["id"]
    return roles[0]["id"]


def _random_mobile() -> str:
    # a plausible Indian mobile number: 10 digits starting with 98
    return "98" + str(uuid.uuid4().int)[:8]


def _new_email(tag: str = "new") -> str:
    return f"qa.16556.{tag}.{uuid.uuid4().hex[:10]}@example.com"


def _get_agent(page: Page, agent_id) -> dict:
    resp = page.request.get(f"/api/admin/agent/{agent_id}", headers=_headers(page))
    assert resp.ok, f"api/admin/agent/{agent_id} returned {resp.status}"
    return resp.json()["data"]["agent"]


def _plain(value) -> str:
    """editFormatAgent returns country codes as {'id': <code>, 'name': ...}; empty values as None or absent."""
    if isinstance(value, dict):
        value = value.get("id")
    if value is None or value == "Not available":
        return ""
    return str(value)


def _create_agent(page: Page, extra: dict) -> dict:
    suffix = uuid.uuid4().hex[:10]
    email = f"qa.16556.{suffix}@example.com"
    payload = {
        "email": email,
        "user_name": email,
        "first_name": f"QA16556 {suffix}",
        "last_name": "Agent",
        "agent_tzone_id": _first_id(page, "/api/dependency/time-zones", "time_zones"),
        "department_ids": [_first_id(page, "/api/dependency/departments", "departments")],
        "role_ids": [_agent_role_id(page)],
    }
    payload.update(extra)
    resp = page.request.post("/api/admin/agent", data=payload, headers=_headers(page))
    assert resp.ok, f"creating the test agent failed: {resp.status} {resp.text()}"
    return {"id": resp.json()["data"]["id"], "email": email}


def _remove_agent(page: Page, agent_id) -> None:
    # best effort: deactivate, then delete the throw-away agent
    try:
        page.request.post(
            f"/api/account/deactivate/{agent_id}",
            data={"action_on_owned_tickets": "close", "action_on_assigned_tickets": "surrender"},
            headers=_headers(page),
        )
        page.request.delete(f"/api/account/delete/{agent_id}", headers=_headers(page))
    except Exception:
        pass


@pytest.fixture
def agent_factory(admin_page: Page):
    created = []
    admin_page.goto(AGENT_LIST_PATH)

    def make(extra: dict) -> dict:
        agent = _create_agent(admin_page, extra)
        created.append(agent["id"])
        return agent

    yield make

    for agent_id in created:
        _remove_agent(admin_page, agent_id)


# ---------------------------------------------------------------- UI helpers

def _is_agent_post(request) -> bool:
    return request.method == "POST" and request.url.split("?")[0].rstrip("/").endswith("/api/admin/agent")


def _track_agent_posts(page: Page) -> list:
    posts = []
    page.on("request", lambda r: posts.append(r) if _is_agent_post(r) else None)
    return posts


def _dial_code(page: Page, field_id: str):
    # PhoneWithCountryCode: intl-tel-input with separateDialCode inside div.telephone-input
    return page.locator(f"div.telephone-input:has(#{field_id}) .iti__selected-dial-code")


def _open_edit(page: Page, agent: dict) -> None:
    page.goto(EDIT_PATH.format(id=agent["id"]))
    expect(page.get_by_text(EDIT_TITLE).first).to_be_visible()
    expect(page.locator("#email")).to_have_value(agent["email"])


def _submit_and_expect_saved(page: Page):
    # The bug: clicking Update sends no request at all and shows no message.
    with page.expect_response(lambda r: _is_agent_post(r.request), timeout=15000) as response_info:
        page.locator("#agent-submit").click()
    assert response_info.value.ok, f"save failed: {response_info.value.status} {response_info.value.text()}"
    expect(page.get_by_text(SAVED_MESSAGE).first).to_be_visible()
    return response_info.value


def _change_email_and_update(page: Page, agent: dict, open_page: bool = True) -> str:
    new_email = _new_email()
    if open_page:
        _open_edit(page, agent)
    email_input = page.locator("#email")
    email_input.fill(new_email)
    expect(email_input).to_have_value(new_email)
    expect(page.get_by_text(INVALID_PHONE)).to_have_count(0)
    _submit_and_expect_saved(page)
    expect(page.get_by_text(INVALID_PHONE)).to_have_count(0)
    return new_email


# ---------------------------------------------------------------- tests

@pytest.mark.issue(16556)
def test_email_update_when_mobile_has_no_country_code(admin_page: Page, agent_factory):
    """Automates: Admin can change an agent's email when the agent's mobile number has no country code (reported case)."""
    mobile = _random_mobile()
    agent = agent_factory({"mobile": mobile})

    before = _get_agent(admin_page, agent["id"])
    assert _plain(before.get("mobile")) == mobile
    assert _plain(before.get("country_code")) == "", "precondition: the agent must have no mobile country code"

    _open_edit(admin_page, agent)
    expect(admin_page.locator("input#mobile")).to_have_value(mobile)
    expect(_dial_code(admin_page, "mobile").filter(has_text=re.compile(r"\+\d"))).to_have_count(0)

    new_email = _change_email_and_update(admin_page, agent, open_page=False)

    admin_page.reload()
    expect(admin_page.locator("#email")).to_have_value(new_email)
    expect(admin_page.locator("input#mobile")).to_have_value(mobile)

    after = _get_agent(admin_page, agent["id"])
    assert after["email"] == new_email
    assert _plain(after.get("mobile")) == mobile
    assert _plain(after.get("country_code")) == "", "an email-only save must not set a mobile country code"


@pytest.mark.issue(16556)
def test_email_update_when_phone_has_no_country_code(admin_page: Page, agent_factory):
    """Automates: Email change on an agent whose Phone (fixed line) has no country code."""
    phone = "74" + str(uuid.uuid4().int)[:8]
    agent = agent_factory({"phone_number": phone})

    _open_edit(admin_page, agent)
    expect(admin_page.locator("input#phone_number")).to_have_value(phone)

    new_email = _change_email_and_update(admin_page, agent, open_page=False)

    after = _get_agent(admin_page, agent["id"])
    assert after["email"] == new_email
    assert _plain(after.get("phone_number")) == phone
    assert _plain(after.get("phone_country_code")) == "", "an email-only save must not set a phone country code"


@pytest.mark.issue(16556)
def test_email_update_with_mobile_country_code_selected(admin_page: Page, agent_factory):
    """Automates: Email change still works when the mobile country code is selected (control case from the report)."""
    mobile = _random_mobile()
    agent = agent_factory({"mobile": mobile, "country_code": 91, "iso": "in"})

    _open_edit(admin_page, agent)
    expect(_dial_code(admin_page, "mobile")).to_have_text("+91")
    expect(admin_page.locator("input#mobile")).to_have_value(mobile)

    new_email = _change_email_and_update(admin_page, agent, open_page=False)

    after = _get_agent(admin_page, agent["id"])
    assert after["email"] == new_email
    assert _plain(after.get("mobile")) == mobile
    assert _plain(after.get("country_code")) == "91"


@pytest.mark.issue(16556)
def test_email_update_without_any_phone_numbers(admin_page: Page, agent_factory):
    """Automates: Email change on an agent with no phone and no mobile number."""
    agent = agent_factory({})

    _open_edit(admin_page, agent)
    expect(admin_page.locator("input#phone_number")).to_have_value("")
    expect(admin_page.locator("input#mobile")).to_have_value("")

    new_email = _change_email_and_update(admin_page, agent, open_page=False)
    expect(admin_page.get_by_text(REQUIRED_MESSAGE)).to_have_count(0)
    expect(admin_page.get_by_text(INVALID_EMAIL_MESSAGE)).to_have_count(0)

    after = _get_agent(admin_page, agent["id"])
    assert after["email"] == new_email
    assert _plain(after.get("mobile")) == ""
    assert _plain(after.get("country_code")) == ""


@pytest.mark.issue(16556)
def test_invalid_or_empty_email_is_rejected(admin_page: Page, agent_factory):
    """Automates: Invalid or empty email is rejected on the agent edit form, whether or not a country code is set."""
    agent = agent_factory({"mobile": _random_mobile()})
    other = agent_factory({})
    posts = _track_agent_posts(admin_page)

    _open_edit(admin_page, agent)
    email_input = admin_page.locator("#email")

    email_input.fill("")
    expect(email_input).to_have_value("")
    admin_page.locator("#agent-submit").click()
    expect(admin_page.get_by_text(REQUIRED_MESSAGE).first).to_be_visible()

    email_input.fill("not-an-email")
    admin_page.locator("#agent-submit").click()
    expect(admin_page.get_by_text(INVALID_EMAIL_MESSAGE).first).to_be_visible()

    email_input.fill(other["email"])
    with admin_page.expect_response(lambda r: _is_agent_post(r.request), timeout=15000) as response_info:
        admin_page.locator("#agent-submit").click()
    assert not response_info.value.ok, "saving another user's email must be refused"
    expect(admin_page.get_by_text(re.compile(r"already been taken", re.I)).first).to_be_visible()
    expect(admin_page.get_by_text(SAVED_MESSAGE)).to_have_count(0)

    # only the taken-email attempt reached the server; the empty and malformed ones were stopped on the page
    assert len(posts) == 1, f"expected exactly one save request, saw {len(posts)}"

    after = _get_agent(admin_page, agent["id"])
    assert after["email"] == agent["email"]


@pytest.mark.issue(16556)
def test_non_admin_agent_can_change_email_from_agent_panel(admin_page: Page, agent_page: Page, agent_factory):
    """Automates: Email change by a non-admin agent from the agent panel's user page uses the same rule."""
    mobile = _random_mobile()
    agent = agent_factory({"mobile": mobile})

    agent_page.goto(EDIT_PATH.format(id=agent["id"]))
    probe = agent_page.request.get(f"/api/admin/agent/{agent['id']}", headers=_headers(agent_page))
    if not probe.ok or not probe.json().get("data", {}).get("agent"):
        pytest.skip("the signed-in agent does not have the manage-agents permission this case requires")

    _open_edit(agent_page, agent)
    new_email = _change_email_and_update(agent_page, agent, open_page=False)

    after = _get_agent(admin_page, agent["id"])
    assert after["email"] == new_email
    assert _plain(after.get("mobile")) == mobile


@pytest.mark.issue(16556)
def test_mobile_number_edit_still_validated(admin_page: Page, agent_factory):
    """Automates: Editing the mobile number itself still requires a valid number for the chosen country."""
    old_mobile = _random_mobile()
    agent = agent_factory({"mobile": old_mobile, "country_code": 91, "iso": "in"})
    posts = _track_agent_posts(admin_page)

    _open_edit(admin_page, agent)
    expect(_dial_code(admin_page, "mobile")).to_have_text("+91")
    mobile_input = admin_page.locator("input#mobile")

    mobile_input.fill("123")
    expect(admin_page.get_by_text(INVALID_PHONE).first).to_be_visible()
    admin_page.locator("#agent-submit").click()
    expect(admin_page.get_by_text(SAVED_MESSAGE)).to_have_count(0)

    new_mobile = _random_mobile()
    mobile_input.fill(new_mobile)
    expect(admin_page.get_by_text(INVALID_PHONE)).to_have_count(0)
    _submit_and_expect_saved(admin_page)

    # the click with "123" never reached the server: only the valid save did
    assert len(posts) == 1, f"expected exactly one save request, saw {len(posts)}"

    after = _get_agent(admin_page, agent["id"])
    assert _plain(after.get("mobile")) == new_mobile
    assert _plain(after.get("country_code")) == "91"
    assert _plain(after.get("iso")).lower() == "in"
