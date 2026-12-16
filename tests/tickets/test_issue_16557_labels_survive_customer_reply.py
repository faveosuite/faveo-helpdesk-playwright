"""Issue 16557: agent labels are removed when Elea sentiment analysis runs on a customer reply.

The Elea plugin replaces every label on the ticket with its sentiment label
(AIController::attachTicketLabel deletes all Label filter rows first). These tests
need the Elea Assistant plugin active with Sentiment Analysis on and a queue worker
running. If no sentiment analysis happens within the wait time, the affected tests skip.
"""
import re
import uuid

import pytest
from playwright.sync_api import Page, expect

SENTIMENT_TIMEOUT_MS = 180_000
ELEA_PREFIX = "Elea Review:"
PRIOR_ELEA_LABEL = "Elea Review: :neutral_face: Neutral"
SAVED_MESSAGE = "Labels updated successfully"


def _url_decode(value):
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), value)


def _headers(page: Page):
    headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = _url_decode(cookie["value"])
    return headers


def _post(page: Page, path, data):
    return page.request.post(path, data=data, headers=_headers(page))


def _ticket_label_rows(page: Page, ticket_id):
    resp = page.request.get(f"/api/agent/ticket-details/{ticket_id}", headers=_headers(page))
    assert resp.ok, resp.text()
    ticket = resp.json()["data"]["ticket"]
    return ticket.get("labels") or []


def _ticket_labels(page: Page, ticket_id):
    return [label["name"] for label in _ticket_label_rows(page, ticket_id)]


def _elea_labels(labels):
    return [name for name in labels if name.startswith(ELEA_PREFIX)]


def _agent_labels(labels):
    return sorted(name for name in labels if not name.startswith(ELEA_PREFIX))


def _activity_texts(page: Page, ticket_id):
    resp = page.request.get(f"/api/agent/ticket-activity-log/{ticket_id}", headers=_headers(page))
    assert resp.ok, resp.text()
    return [entry.get("text") or "" for entry in resp.json()["data"]["data"]]


def _create_label(admin_page: Page, title):
    resp = _post(admin_page, "/api/label", {
        "title": title,
        "color": "#d0021b",
        "visible_to": ["agents", "dept_mngr", "team_lead"],
        "description": "Created by automated test for issue 16557",
    })
    assert resp.ok, resp.text()
    found = admin_page.request.get("/api/label-list", params={"search-query": title}, headers=_headers(admin_page))
    assert found.ok, found.text()
    ids = [row["id"] for row in found.json()["data"]["data"] if row["title"] == title]
    assert ids, f"label {title} was not created"
    return ids[0]


def _delete_label(admin_page: Page, label_id):
    admin_page.request.delete(f"/api/label-delete/{label_id}", headers=_headers(admin_page))


def _set_labels(admin_page: Page, ticket_id, labels):
    resp = _post(admin_page, "/labels-ticket", {"ticket_id": ticket_id, "labels": labels})
    assert resp.ok, resp.text()


def _client_open_ticket_id(client_page: Page, admin_page: Page):
    resp = client_page.request.get("/api/client/ticket-list", headers=_headers(client_page))
    if not resp.ok:
        pytest.skip("The client account cannot list its tickets")
    for ticket in resp.json()["data"]["data"]:
        status = (ticket.get("statuses") or {}).get("name", "")
        if status.lower() == "open":
            details = admin_page.request.get(f"/api/agent/ticket-details/{ticket['id']}", headers=_headers(admin_page))
            if details.ok and details.json().get("success", True) is not False:
                return ticket["id"]
    pytest.skip("The client account has no open ticket that the admin can see")


def _sentiment_count(admin_page: Page, ticket_id):
    return len([t for t in _activity_texts(admin_page, ticket_id) if "sentiment" in t.lower()])


def _client_reply(client_page: Page, ticket_id, text):
    resp = _post(client_page, f"/api/thread/reply/{ticket_id}", {"content": f"<p>{text}</p>", "panel": "client"})
    assert resp.ok, resp.text()


def _wait_for_sentiment(admin_page: Page, ticket_id, baseline):
    """Wait, inside the browser, until a new Elea sentiment entry is in the activity log."""
    try:
        admin_page.wait_for_function(
            """async ([id, base]) => {
                const r = await fetch(`/api/agent/ticket-activity-log/${id}`, {headers: {'Accept': 'application/json'}});
                if (!r.ok) { return false; }
                const body = await r.json();
                const rows = (body.data && body.data.data) || [];
                return rows.filter(e => /sentiment/i.test(e.text || '')).length > base;
            }""",
            arg=[ticket_id, baseline],
            polling=5000,
            timeout=SENTIMENT_TIMEOUT_MS,
        )
    except Exception:
        pytest.skip("Elea sentiment analysis did not run; check the plugin, its settings and the queue worker")


def _reply_and_wait(admin_page: Page, client_page: Page, ticket_id, text):
    admin_page.goto(f"/panel/thread/{ticket_id}")
    baseline = _sentiment_count(admin_page, ticket_id)
    _client_reply(client_page, ticket_id, f"{text} {uuid.uuid4().hex[:6]}")
    _wait_for_sentiment(admin_page, ticket_id, baseline)


def _label_customer_reply_flow(admin_page: Page, client_page: Page):
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    label = f"QA16557-{uuid.uuid4().hex[:8]}"
    label_id = _create_label(admin_page, label)
    before = _ticket_labels(admin_page, ticket_id)
    return ticket_id, label, label_id, before


def _open_label_menu(admin_page: Page, ticket_id):
    admin_page.goto(f"/panel/thread/{ticket_id}")
    labels_button = admin_page.locator("#labels-button")
    expect(labels_button).to_be_visible()
    labels_button.click()
    dropdown = admin_page.locator("#label-dropdown")
    expect(dropdown).to_be_visible()
    return labels_button, dropdown


def _ui_toggle_label(admin_page: Page, ticket_id, label, check):
    labels_button, dropdown = _open_label_menu(admin_page, ticket_id)
    dropdown.get_by_placeholder("Search").fill(label)
    checkbox = dropdown.locator(f'input[type="checkbox"][id="checkbox-{label}"]')
    expect(checkbox).to_be_visible()
    if check:
        checkbox.check()
    else:
        checkbox.uncheck()
    labels_button.click()
    expect(dropdown).to_be_hidden()
    expect(admin_page.get_by_text(SAVED_MESSAGE).first).to_be_visible()


def _header_label(admin_page: Page, label):
    return admin_page.get_by_text(label, exact=True).first


@pytest.mark.issue(16557)
def test_agent_label_survives_customer_reply(admin_page: Page, client_page: Page):
    """Automates: A label added by an agent stays on the ticket after a customer reply triggers Elea sentiment analysis."""
    ticket_id, label, label_id, before = _label_customer_reply_flow(admin_page, client_page)
    try:
        _set_labels(admin_page, ticket_id, before + [label])
        assert label in _ticket_labels(admin_page, ticket_id)

        _reply_and_wait(admin_page, client_page, ticket_id, "Thanks a lot, everything works great now")

        after = _ticket_labels(admin_page, ticket_id)
        assert label in after, f"agent label {label} was removed by sentiment analysis; labels now {after}"

        admin_page.goto(f"/panel/thread/{ticket_id}")
        expect(_header_label(admin_page, label)).to_be_visible()
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_label_added_in_ui_survives_reply_next_to_sentiment_badge(admin_page: Page, client_page: Page):
    """Automates: A label added by an agent stays on the ticket after a customer reply triggers Elea sentiment analysis (label added through the Labels button, badge and stored labels checked)."""
    ticket_id, label, label_id, before = _label_customer_reply_flow(admin_page, client_page)
    try:
        _ui_toggle_label(admin_page, ticket_id, label, check=True)
        expect(_header_label(admin_page, label)).to_be_visible()

        _reply_and_wait(admin_page, client_page, ticket_id, "Thanks, that works great now")

        after = _ticket_labels(admin_page, ticket_id)
        assert label in after, f"agent label {label} was removed by sentiment analysis; labels now {after}"
        assert len(_elea_labels(after)) == 1, f"expected one Elea Review label, got {after}"

        admin_page.goto(f"/panel/thread/{ticket_id}")
        expect(_header_label(admin_page, label)).to_be_visible()
        expect(admin_page.locator("#ai-sentiment-label").first).to_be_visible()
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_automatic_label_removal_is_logged(admin_page: Page, client_page: Page):
    """Automates: Any automatic label change after sentiment analysis is recorded in the Activity tab."""
    ticket_id, label, label_id, before = _label_customer_reply_flow(admin_page, client_page)
    try:
        _set_labels(admin_page, ticket_id, before + [label])
        mentions_before = len([t for t in _activity_texts(admin_page, ticket_id) if label in t])
        assert mentions_before >= 1, "adding the label by hand was not logged"

        _reply_and_wait(admin_page, client_page, ticket_id, "This is still broken and I am unhappy")

        after = _ticket_labels(admin_page, ticket_id)
        if label not in after:
            mentions_after = len([t for t in _activity_texts(admin_page, ticket_id) if label in t])
            assert mentions_after > mentions_before, (
                f"label {label} was removed automatically without an activity entry"
            )
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_only_sentiment_badge_changes_and_activity_shows_it(admin_page: Page, client_page: Page):
    """Automates: Any automatic label change after sentiment analysis is recorded in the Activity tab (agent labels unchanged, new sentiment entry in the Activity tab)."""
    ticket_id, label, label_id, before = _label_customer_reply_flow(admin_page, client_page)
    try:
        _set_labels(admin_page, ticket_id, before + [label])
        agent_before = _agent_labels(_ticket_labels(admin_page, ticket_id))
        assert label in agent_before

        _reply_and_wait(admin_page, client_page, ticket_id, "This is still broken and I am very unhappy")

        after = _ticket_labels(admin_page, ticket_id)
        assert _agent_labels(after) == agent_before, (
            f"agent labels changed after sentiment analysis: before {agent_before}, after {_agent_labels(after)}"
        )
        assert len(_elea_labels(after)) == 1, f"expected one Elea Review label, got {after}"

        admin_page.goto(f"/panel/thread/{ticket_id}")
        admin_page.get_by_text("Activity", exact=True).first.click()
        expect(admin_page.get_by_text(re.compile(r"ticket sentiment has been updated", re.I)).first).to_be_visible()
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_several_agent_labels_kept_and_only_elea_label_replaced(admin_page: Page, client_page: Page):
    """Automates: With several agent labels and an earlier Elea label, only the Elea label is replaced."""
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    before = _ticket_labels(admin_page, ticket_id)
    first = f"QA16557-a-{uuid.uuid4().hex[:6]}"
    second = f"QA16557-b-{uuid.uuid4().hex[:6]}"
    first_id = _create_label(admin_page, first)
    second_id = _create_label(admin_page, second)
    try:
        _set_labels(admin_page, ticket_id, [first, second, PRIOR_ELEA_LABEL])
        start = _ticket_labels(admin_page, ticket_id)
        assert first in start and second in start
        if PRIOR_ELEA_LABEL not in start:
            pytest.skip("The Elea Review Neutral label is not installed here")

        _reply_and_wait(admin_page, client_page, ticket_id, "Great, thank you so much, it all works")

        after = _ticket_labels(admin_page, ticket_id)
        assert first in after, f"agent label {first} was removed; labels now {after}"
        assert second in after, f"agent label {second} was removed; labels now {after}"
        assert len(_elea_labels(after)) == 1, f"expected exactly one Elea Review label, got {after}"

        admin_page.goto(f"/panel/thread/{ticket_id}")
        expect(_header_label(admin_page, first)).to_be_visible()
        expect(_header_label(admin_page, second)).to_be_visible()
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, first_id)
        _delete_label(admin_page, second_id)


@pytest.mark.issue(16557)
def test_manual_label_change_still_saves_and_is_logged(admin_page: Page, client_page: Page):
    """Automates: Regression: changing labels by hand from the ticket page still saves and is logged."""
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    label = f"QA16557-{uuid.uuid4().hex[:8]}"
    label_id = _create_label(admin_page, label)
    before = _ticket_labels(admin_page, ticket_id)
    try:
        admin_page.goto(f"/panel/thread/{ticket_id}")
        labels_button = admin_page.locator("#labels-button")
        expect(labels_button).to_be_visible()
        labels_button.click()

        dropdown = admin_page.locator("#label-dropdown")
        expect(dropdown).to_be_visible()
        dropdown.get_by_placeholder("Search").fill(label)
        checkbox = dropdown.locator(f'input[type="checkbox"][id="checkbox-{label}"]')
        expect(checkbox).to_be_visible()
        checkbox.check()
        labels_button.click()
        expect(dropdown).to_be_hidden()

        expect(admin_page.get_by_text(label, exact=True).first).to_be_visible()
        assert label in _ticket_labels(admin_page, ticket_id)
        assert any("Labels" in t and label in t for t in _activity_texts(admin_page, ticket_id)), \
            "manual label change is missing from the activity log"
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_manual_label_add_and_remove_with_message_group_and_log(admin_page: Page, client_page: Page):
    """Automates: Regression: changing labels by hand from the ticket page still saves and is logged (success message, Group Labels, removal logged, API matches header)."""
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    label = f"QA16557-{uuid.uuid4().hex[:8]}"
    label_id = _create_label(admin_page, label)
    before = _ticket_labels(admin_page, ticket_id)
    try:
        logs_at_start = len(_activity_texts(admin_page, ticket_id))
        _ui_toggle_label(admin_page, ticket_id, label, check=True)
        expect(_header_label(admin_page, label)).to_be_visible()
        assert label in _ticket_labels(admin_page, ticket_id)
        assert any("Labels" in t and label in t for t in _activity_texts(admin_page, ticket_id))
        logs_after_add = len(_activity_texts(admin_page, ticket_id))
        assert logs_after_add > logs_at_start, "adding a label did not create an activity entry"

        labels_button, dropdown = _open_label_menu(admin_page, ticket_id)
        expect(dropdown.get_by_text("Group Labels", exact=False)).to_be_visible()
        expect(dropdown.locator(f'input[type="checkbox"][id="checkbox-{label}"]').first).to_be_checked()
        labels_button.click()
        expect(dropdown).to_be_hidden()

        _ui_toggle_label(admin_page, ticket_id, label, check=False)
        admin_page.goto(f"/panel/thread/{ticket_id}")
        expect(admin_page.locator("#labels-button")).to_be_visible()
        expect(admin_page.get_by_text(label, exact=True)).to_have_count(0)
        assert label not in _ticket_labels(admin_page, ticket_id)
        assert len(_activity_texts(admin_page, ticket_id)) > logs_after_add, "removing a label was not logged"
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_elea_review_labels_cannot_be_selected_by_hand(admin_page: Page, client_page: Page):
    """Automates: Elea Review labels cannot be selected by hand in the Labels dropdown."""
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    admin_page.goto(f"/panel/thread/{ticket_id}")
    labels_button = admin_page.locator("#labels-button")
    expect(labels_button).to_be_visible()
    labels_button.click()

    dropdown = admin_page.locator("#label-dropdown")
    expect(dropdown).to_be_visible()
    dropdown.get_by_placeholder("Search").fill("Elea Review")
    unselected = dropdown.locator('input[type="checkbox"][id^="checkbox-Elea Review"]:not(:checked)')
    try:
        expect(unselected.first).to_be_visible(timeout=10_000)
    except AssertionError:
        labels_button.click()
        pytest.skip("No unselected Elea Review label is offered on this installation")
    for index in range(unselected.count()):
        expect(unselected.nth(index)).to_be_disabled()
    labels_button.click()
    expect(dropdown).to_be_hidden()


@pytest.mark.issue(16557)
def test_clicking_elea_review_label_selects_nothing_and_saves_nothing(admin_page: Page, client_page: Page):
    """Automates: Elea Review labels cannot be selected by hand in the Labels dropdown (click attempt, no save, no activity)."""
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    labels_before = _ticket_labels(admin_page, ticket_id)
    logs_before = len(_activity_texts(admin_page, ticket_id))
    label_posts = []
    admin_page.on("request", lambda r: label_posts.append(r.url) if r.method == "POST" and "labels-ticket" in r.url else None)

    labels_button, dropdown = _open_label_menu(admin_page, ticket_id)
    dropdown.get_by_placeholder("Search").fill("Elea Review")
    unselected = dropdown.locator('input[type="checkbox"][id^="checkbox-Elea Review"]:not(:checked)')
    try:
        expect(unselected.first).to_be_visible(timeout=10_000)
    except AssertionError:
        labels_button.click()
        pytest.skip("No unselected Elea Review label is offered on this installation")

    target = unselected.first
    target_id = target.get_attribute("id")
    row = dropdown.locator("li").filter(has=dropdown.locator(f'input[id="{target_id}"]'))
    row.click()
    expect(dropdown.locator(f'input[id="{target_id}"]')).not_to_be_checked()

    labels_button.click()
    expect(dropdown).to_be_hidden()
    admin_page.wait_for_load_state("networkidle")

    assert label_posts == [], f"closing the list saved labels: {label_posts}"
    assert sorted(_ticket_labels(admin_page, ticket_id)) == sorted(labels_before)
    assert len(_activity_texts(admin_page, ticket_id)) == logs_before, "a new activity entry was written"


@pytest.mark.issue(16557)
def test_header_and_stored_labels_agree_after_reply(admin_page: Page, client_page: Page):
    """Automates: Labels shown in the ticket header match the labels stored for the ticket after a customer reply."""
    ticket_id, label, label_id, before = _label_customer_reply_flow(admin_page, client_page)
    try:
        _set_labels(admin_page, ticket_id, before + [label])
        _reply_and_wait(admin_page, client_page, ticket_id, "Thank you, this is wonderful")

        admin_page.goto(f"/panel/thread/{ticket_id}")
        expect(admin_page.locator("#ai-sentiment-label").first).to_be_visible()
        expect(_header_label(admin_page, label)).to_be_visible()

        stored = _ticket_labels(admin_page, ticket_id)
        assert label in stored, f"the header label {label} is not stored for the ticket; stored labels {stored}"
        assert len(_elea_labels(stored)) == 1, f"expected one Elea Review label, got {stored}"
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_ticket_list_filtered_by_label_shows_pill_and_sentiment_emoji(admin_page: Page, client_page: Page):
    """Automates: Ticket list shows the agent label next to the sentiment badge after a customer reply."""
    ticket_id, label, label_id, before = _label_customer_reply_flow(admin_page, client_page)
    try:
        _set_labels(admin_page, ticket_id, before + [label])
        _reply_and_wait(admin_page, client_page, ticket_id, "Thanks, all good now, really happy")

        rows = _ticket_label_rows(admin_page, ticket_id)
        ours = [row for row in rows if row["name"] == label]
        assert ours, f"agent label {label} was removed after the reply; labels now {[r['name'] for r in rows]}"
        list_path = re.sub(r"^https?://[^/]+", "", ours[0]["href"])

        admin_page.goto(list_path)
        expect(admin_page.locator("[data-label-pill]").filter(has_text=label).first).to_be_visible()
        expect(admin_page.locator(f"#ai-sentiment-label-{ticket_id}")).to_be_attached()
    finally:
        _set_labels(admin_page, ticket_id, before)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_reply_on_unlabelled_ticket_adds_only_sentiment_label(admin_page: Page, client_page: Page):
    """Automates: A customer reply on a ticket with no labels adds only the Elea sentiment label."""
    ticket_id = _client_open_ticket_id(client_page, admin_page)
    before = _ticket_labels(admin_page, ticket_id)
    try:
        _set_labels(admin_page, ticket_id, [])
        assert _ticket_labels(admin_page, ticket_id) == []

        _reply_and_wait(admin_page, client_page, ticket_id, "Thanks, that solved it")

        after = _ticket_labels(admin_page, ticket_id)
        assert len(after) == 1, f"expected only the sentiment label, got {after}"
        assert after[0].startswith(ELEA_PREFIX), f"the only label is not an Elea Review label: {after}"

        admin_page.goto(f"/panel/thread/{ticket_id}")
        expect(admin_page.locator("#ai-sentiment-label")).to_have_count(1)
        expect(admin_page.locator("#ai-sentiment-label").first).to_be_visible()
    finally:
        _set_labels(admin_page, ticket_id, before)
