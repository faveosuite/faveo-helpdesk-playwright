import re
import time
import uuid

import pytest
from playwright.sync_api import Page, expect

# How long to wait for Elea sentiment analysis to attach its label after the
# customer reply (it may run on a queue and call an external AI provider).
SENTIMENT_WAIT_SECONDS = 180
ELEA_PREFIX = "Elea Review:"


def _headers(page: Page) -> dict:
    """Headers for web-middleware routes: Laravel accepts the XSRF-TOKEN cookie echoed back."""
    headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
    for cookie in page.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            token = re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"])
            headers["X-XSRF-TOKEN"] = token
    return headers


def _ticket_labels(page: Page, ticket_id) -> list:
    resp = page.request.get(f"/api/agent/ticket-details/{ticket_id}", headers=_headers(page))
    assert resp.ok, f"ticket-details failed: {resp.status}"
    return resp.json()["data"]["ticket"].get("labels") or []


def _client_ticket_id(client_page: Page):
    resp = client_page.request.get("/api/client/ticket-list", headers=_headers(client_page))
    if not resp.ok:
        pytest.skip(f"client ticket list not available ({resp.status})")
    tickets = (resp.json().get("data") or {}).get("data") or []
    if not tickets:
        pytest.skip("the client account owns no ticket to reply to")
    return tickets[0]["id"]


def _create_label(admin_page: Page, title: str):
    resp = admin_page.request.post(
        "/api/label",
        data={"title": title, "color": "#d9534f", "status": 1, "visible_to": ["agents"]},
        headers=_headers(admin_page),
    )
    assert resp.ok, f"could not create label: {resp.status} {resp.text()}"


def _set_labels(admin_page: Page, ticket_id, titles: list):
    return admin_page.request.post(
        "/labels-ticket",
        data={"ticket_id": ticket_id, "labels": titles},
        headers=_headers(admin_page),
    )


def _delete_label(admin_page: Page, label_id):
    if label_id:
        admin_page.request.delete(f"/api/label-delete/{label_id}", headers=_headers(admin_page))


@pytest.fixture
def labelled_ticket_after_reply(admin_page: Page, client_page: Page):
    """Agent-side label 'QA Bug <uuid>' on the client's ticket, then a customer reply, then wait for Elea."""
    ticket_id = _client_ticket_id(client_page)
    original = [label["name"] for label in _ticket_labels(admin_page, ticket_id)]
    title = f"QA Bug {uuid.uuid4().hex[:8]}"
    _create_label(admin_page, title)
    label_id = None
    try:
        # Only our label: any earlier Elea label is removed, so a new one proves a fresh analysis ran.
        resp = _set_labels(admin_page, ticket_id, [title])
        assert resp.ok, f"attaching label failed: {resp.status} {resp.text()}"
        before = _ticket_labels(admin_page, ticket_id)
        label_id = next((l["id"] for l in before if l["name"] == title), None)
        assert label_id, "precondition: the agent label should be on the ticket"
        assert not any(l["name"].startswith(ELEA_PREFIX) for l in before)

        reply = client_page.request.post(
            f"/api/thread/reply/{ticket_id}",
            data={"content": f"<p>Thank you so much, everything works great now! {uuid.uuid4().hex[:6]}</p>"},
            headers=_headers(client_page),
        )
        assert reply.ok, f"customer reply failed: {reply.status} {reply.text()}"

        after = []
        deadline = time.monotonic() + SENTIMENT_WAIT_SECONDS
        while time.monotonic() < deadline:
            after = _ticket_labels(admin_page, ticket_id)
            if any(l["name"].startswith(ELEA_PREFIX) for l in after):
                break
            admin_page.wait_for_timeout(3000)  # polling interval, bounded by the deadline
        else:
            pytest.skip("Elea sentiment analysis attached no label; enable Sentiment Analysis with a working provider")

        yield {"ticket_id": ticket_id, "title": title, "labels_after": after}
    finally:
        _set_labels(admin_page, ticket_id, original)
        _delete_label(admin_page, label_id)


@pytest.mark.issue(16557)
def test_agent_label_kept_in_api_after_sentiment(labelled_ticket_after_reply):
    """Automates: 'A label added by an agent stays on the ticket after a customer reply triggers Elea sentiment analysis' (API check)."""
    names = [l["name"] for l in labelled_ticket_after_reply["labels_after"]]
    assert labelled_ticket_after_reply["title"] in names, (
        f"agent label was removed when Elea attached its sentiment label; labels now: {names}"
    )


@pytest.mark.issue(16557)
def test_agent_label_kept_in_ticket_header_after_sentiment(admin_page: Page, labelled_ticket_after_reply):
    """Automates: 'A label added by an agent stays on the ticket after a customer reply triggers Elea sentiment analysis' (ticket page check)."""
    admin_page.goto(f"/panel/thread/{labelled_ticket_after_reply['ticket_id']}")
    expect(admin_page.locator("#ai-sentiment-label").first).to_be_visible(timeout=30000)
    expect(admin_page.get_by_text(labelled_ticket_after_reply["title"], exact=True).first).to_be_visible()


@pytest.mark.issue(16557)
def test_manual_label_change_still_saves(admin_page: Page, client_page: Page):
    """Automates: 'Regression: changing labels by hand from the ticket page still saves and is logged' (save part)."""
    ticket_id = _client_ticket_id(client_page)
    original = [label["name"] for label in _ticket_labels(admin_page, ticket_id)]
    title = f"QA Manual {uuid.uuid4().hex[:8]}"
    _create_label(admin_page, title)
    label_id = None
    try:
        admin_page.goto(f"/panel/thread/{ticket_id}")
        labels_button = admin_page.get_by_role("button", name="Labels")
        labels_button.click()
        admin_page.locator("#label-dropdown").get_by_placeholder("Search").fill(title)
        admin_page.get_by_label(title, exact=True).check()
        labels_button.click()
        expect(admin_page.get_by_text("Labels updated successfully")).to_be_visible()
        labels = _ticket_labels(admin_page, ticket_id)
        label_id = next((l["id"] for l in labels if l["name"] == title), None)
        assert label_id, f"manually added label not saved; labels: {[l['name'] for l in labels]}"
    finally:
        _set_labels(admin_page, ticket_id, original)
        _delete_label(admin_page, label_id)
