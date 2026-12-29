import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect


# FormFieldTemplate renders <label for=labelFor>; TextField passes its id, so get_by_label works for text fields.
def _subject_field(page: Page):
    return page.get_by_label("Subject", exact=False).first


# DynamicSelect passes no labelFor, so its <label for> is the label text itself; the select is a vue-select
# rendered with class 'faveo-dynamic-select' inside the same field wrapper.
def _select_box(page: Page, label: str):
    lab = page.locator(f'label[for="{label}"]').first
    return lab.locator(
        "xpath=ancestor::div[.//div[contains(concat(' ', normalize-space(@class), ' '), ' faveo-dynamic-select ')]][1]"
    ).locator(".faveo-dynamic-select").first


def _pick_first(page: Page, label: str, search: str = "") -> str:
    box = _select_box(page, label)
    expect(box).to_be_visible(timeout=30000)
    box.click()
    if search:
        box.locator("input.vs__search").fill(search)
    option = page.locator(".vs__dropdown-menu .vs__dropdown-option").first
    expect(option).to_be_visible(timeout=15000)
    option.click()
    selected = box.locator(".vs__selected").first
    expect(selected).to_be_visible()
    return selected.inner_text().strip()


def _description_body(page: Page):
    return page.frame_locator("iframe.tox-edit-area__iframe").first.locator("body")


def _open_new_ticket(page: Page):
    page.goto("/newticket")
    subject = _subject_field(page)
    expect(subject).to_be_visible(timeout=30000)
    return subject


def _fill_required_except_subject(page: Page, description: str):
    _pick_first(page, "Requester", os.environ["FAVEO_CLIENT_USERNAME"])
    _pick_first(page, "Priority")
    _pick_first(page, "Help Topic")
    body = _description_body(page)
    body.click()
    body.fill(description)
    expect(body).to_contain_text(description)


def _submit_and_expect_thread(page: Page):
    page.locator("#form-submit").click()
    # FormGenerator.afterSubmit pushes '/thread/<id>' after a successful ticket create
    expect(page).to_have_url(re.compile(r"/thread/\d+"), timeout=30000)


def _ticket_list_text(page: Page, search: str) -> str:
    response = page.request.get("/api/agent/ticket-list", params={"search-query": search})
    assert response.ok, response.status
    return response.text()


@pytest.mark.issue(16608)
def test_subject_is_restored_after_browser_back(agent_page: Page):
    """Automates: Create Ticket keeps typed values after the agent leaves the page and comes back with the browser Back button."""
    agent_page.goto("/newticket")
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)

    text = f"Draft subject {uuid.uuid4().hex[:10]}"
    subject.fill(text)
    expect(subject).to_have_value(text)

    agent_page.goto("/")
    expect(agent_page.locator("#form-submit")).to_have_count(0)

    agent_page.go_back()
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value(text)


@pytest.mark.issue(16608)
def test_restored_values_are_used_only_once(agent_page: Page):
    """Automates: Kept values are restored only once and do not persist."""
    agent_page.goto("/newticket")
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)

    text = f"Once only {uuid.uuid4().hex[:10]}"
    subject.fill(text)

    agent_page.goto("/")
    agent_page.go_back()
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value(text)

    # a fresh visit (not the Back button) must start from an empty form
    agent_page.goto("/")
    agent_page.goto("/newticket")
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value("")


@pytest.mark.issue(16608)
def test_create_ticket_page_still_loads(agent_page: Page):
    """Automates: Create Ticket still works normally (regression) - form, Submit and Cancel are present."""
    agent_page.goto("/newticket")
    expect(_subject_field(agent_page)).to_be_visible(timeout=30000)
    expect(_subject_field(agent_page)).to_be_editable()
    expect(agent_page.locator("#form-submit")).to_be_visible()
    expect(agent_page.locator("#form-cancel")).to_be_visible()

    response = agent_page.request.get("/api/agent/ticket-list")
    assert response.ok


@pytest.mark.issue(16608)
def test_description_and_priority_restored_and_no_ticket_created(agent_page: Page):
    """Automates: Create Ticket keeps typed values after the agent leaves the page and comes back with the browser Back button (description, Priority and the ticket-list check)."""
    subject = _open_new_ticket(agent_page)
    marker = uuid.uuid4().hex[:10]
    subject_text = f"Draft subject {marker}"
    description_text = f"Draft description {marker}"

    subject.fill(subject_text)
    body = _description_body(agent_page)
    body.click()
    body.fill(description_text)
    expect(body).to_contain_text(description_text)
    priority = _pick_first(agent_page, "Priority")

    agent_page.goto("/")
    expect(agent_page.locator("#form-submit")).to_have_count(0)
    agent_page.go_back()

    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value(subject_text)
    expect(_description_body(agent_page)).to_contain_text(description_text, timeout=15000)
    expect(_select_box(agent_page, "Priority").locator(".vs__selected").first).to_have_text(priority)

    assert subject_text not in _ticket_list_text(agent_page, subject_text)


@pytest.mark.issue(16608)
def test_kept_values_do_not_reach_a_new_tab(agent_page: Page):
    """Automates: Kept values are restored only once and do not persist (closing the tab, then opening a new one)."""
    context = agent_page.context
    first_tab = context.new_page()
    subject = _open_new_ticket(first_tab)
    text = f"Tab draft {uuid.uuid4().hex[:10]}"
    subject.fill(text)
    expect(subject).to_have_value(text)
    first_tab.close()

    second_tab = context.new_page()
    try:
        subject = _open_new_ticket(second_tab)
        expect(subject).to_have_value("")
    finally:
        second_tab.close()


@pytest.mark.issue(16608)
def test_values_not_restored_after_submit_or_cancel(agent_page: Page):
    """Automates: Values are not restored after the ticket was submitted or the form was cancelled."""
    subject = _open_new_ticket(agent_page)
    marker = uuid.uuid4().hex[:10]
    subject_text = f"QA16608 submitted {marker}"
    subject.fill(subject_text)
    _fill_required_except_subject(agent_page, f"Submitted description {marker}")

    _submit_and_expect_thread(agent_page)
    assert subject_text in _ticket_list_text(agent_page, subject_text)

    agent_page.go_back()
    expect(agent_page).to_have_url(re.compile(r"/newticket"))
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value("")

    cancelled_text = f"QA16608 cancelled {marker}"
    subject.fill(cancelled_text)
    agent_page.locator("#form-cancel").click()
    expect(agent_page).not_to_have_url(re.compile(r"/newticket"))
    agent_page.go_back()
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value("")


@pytest.mark.issue(16608)
def test_empty_and_special_values_on_return(agent_page: Page):
    """Automates: Empty form and edge-case values on return (empty form, long and special-character Subject, submitting the restored form)."""
    dialogs = []
    agent_page.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))

    subject = _open_new_ticket(agent_page)
    agent_page.goto("/")
    agent_page.go_back()
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value("")
    expect(agent_page.locator(".field-danger")).to_have_count(0)

    marker = uuid.uuid4().hex[:10]
    special = f"QA16608 {marker} <script>window.__qa16608=1</script> \"dq\" 'sq' ✓ \U0001F600 "
    long_text = special + ("x" * (300 - len(special)))
    subject.fill(long_text)
    typed = subject.input_value()
    assert typed.startswith(f"QA16608 {marker}")

    agent_page.goto("/")
    agent_page.go_back()
    subject = _subject_field(agent_page)
    expect(subject).to_be_visible(timeout=30000)
    expect(subject).to_have_value(typed)
    assert agent_page.evaluate("() => window.__qa16608 === undefined")
    assert dialogs == []

    _fill_required_except_subject(agent_page, f"Restored description {marker}")
    _submit_and_expect_thread(agent_page)
    assert marker in _ticket_list_text(agent_page, marker)


@pytest.mark.issue(16608)
def test_regression_create_ticket_user_and_organization(agent_page: Page):
    """Automates: Create Ticket still works normally (regression) - description editor, ticket submit, ticket-list, /user/create and /organizations/create."""
    marker = uuid.uuid4().hex[:10]

    subject = _open_new_ticket(agent_page)
    expect(_description_body(agent_page)).to_be_visible(timeout=30000)
    subject_text = f"QA16608 regression {marker}"
    subject.fill(subject_text)
    _fill_required_except_subject(agent_page, f"Regression description {marker}")
    _submit_and_expect_thread(agent_page)
    assert subject_text in _ticket_list_text(agent_page, subject_text)

    agent_page.goto("/user/create")
    first_name = agent_page.get_by_label("First Name", exact=False).first
    expect(first_name).to_be_visible(timeout=30000)
    first_name.fill(f"QA{marker}")
    agent_page.get_by_label("Last Name", exact=False).first.fill("Regression")
    agent_page.get_by_label("Email", exact=False).first.fill(f"qa16608-{marker}@example.com")
    agent_page.locator("#form-submit").click()
    expect(agent_page).to_have_url(re.compile(r"/user/\d+"), timeout=30000)

    agent_page.goto("/organizations/create")
    org_name = agent_page.get_by_label("Organisation Name", exact=False).first
    expect(org_name).to_be_visible(timeout=30000)
    org_name.fill(f"QA16608 Org {marker}")
    agent_page.locator("#form-submit").click()
    expect(agent_page).to_have_url(re.compile(r"/organizations/\d+"), timeout=30000)
