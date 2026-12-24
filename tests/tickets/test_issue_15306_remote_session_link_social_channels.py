"""Issue 15306: a Remote Desktop session reply on a social-channel ticket must carry the session URL as text.

Facebook, Instagram, WhatsApp and LINE receive plain text. The session details are inserted
into the reply editor as HTML, and the URL is only in the href of 'Launch Session'. If the
reply goes out as HTML, the server-side plain-text conversion drops the href, and the customer
only sees the words 'Launch Session'.

These tests insert the session HTML through the same event the Remote Desktop dropdown uses
('show-session-link'), so no Zoho or Microsoft account is needed. They capture the reply request
the composer sends and abort it, so nothing is sent to the customer.

Tickets on each channel cannot be created through the interface, so their ids come from the
environment (FAVEO_INSTAGRAM_TICKET_ID, FAVEO_FACEBOOK_TICKET_ID, FAVEO_WHATSAPP_TICKET_ID,
FAVEO_LINE_TICKET_ID, FAVEO_EMAIL_TICKET_ID). A test is skipped when its id is not set.
"""
import json
import os
import re
import uuid

import pytest
from playwright.sync_api import Page, expect


SOCIAL_CHANNEL_ENV = [
    "FAVEO_INSTAGRAM_TICKET_ID",
    "FAVEO_FACEBOOK_TICKET_ID",
    "FAVEO_WHATSAPP_TICKET_ID",
    "FAVEO_LINE_TICKET_ID",
]


def _ticket_id_or_skip(env_name: str) -> str:
    ticket_id = os.environ.get(env_name, "").strip()
    if not ticket_id:
        pytest.skip(f"{env_name} is not set: no ticket of this channel to reply on")
    return ticket_id


def _session_html(session_code: str, session_url: str) -> str:
    # Same markup RemoteDesktopController::generateSessionDetailsHtml produces for Zoho Assist.
    return (
        '<div style="font-family: Arial, sans-serif; color: #333;">'
        '<p style="line-height: 40px;"><strong>Remote Session Details</strong></p>'
        f'<p style="line-height: 40px;"><strong>Session Code: {session_code}</strong></p>'
        '<p style="line-height: 40px;">To initiate your Zoho session, please click the link below:</p>'
        f'<b><a href="{session_url}" target="_blank" rel="noopener noreferrer">Launch Session</a></b>'
        '</div>'
    )


def _open_reply_and_insert_session(agent_page: Page, ticket_id: str):
    agent_page.goto(f"/thread/{ticket_id}")
    agent_page.get_by_role("button", name="Reply").first.click()
    composer = agent_page.locator("#reply-composer")
    expect(composer).to_be_visible()
    agent_page.wait_for_function(
        "() => window.emitter && window.tinymce && window.tinymce.activeEditor && window.tinymce.activeEditor.initialized"
    )

    origin = re.match(r"^(https?://[^/]+)", agent_page.url).group(1)
    token = uuid.uuid4().hex
    session_code = token[:9].upper()
    session_url = f"{origin}/qa-remote-session-{token}"
    agent_page.evaluate(
        "html => window.emitter.emit('show-session-link', html)",
        _session_html(session_code, session_url),
    )
    expect(composer.get_by_text("Remote Session Details").first).to_be_attached()
    return composer, session_code, session_url


def _capture_reply_content(agent_page: Page, composer, ticket_id: str) -> str:
    reply_path = f"/api/thread/reply/{ticket_id}"
    # Abort the reply so nothing is sent to the customer and the ticket stays as it was.
    agent_page.route(f"**{reply_path}", lambda route: route.abort())
    with agent_page.expect_request(
        lambda r: r.method == "POST" and r.url.split("?")[0].endswith(reply_path)
    ) as request_info:
        composer.get_by_role("button", name="Send", exact=True).first.click()
    agent_page.unroute(f"**{reply_path}")

    body = request_info.value.post_data or ""
    try:
        payload = json.loads(body)
        return str(payload.get("content", ""))
    except ValueError:
        match = re.search(r'name="content"\r?\n\r?\n(.*?)\r?\n--', body, re.S)
        return match.group(1) if match else body


@pytest.mark.issue(15306)
@pytest.mark.parametrize("env_name", SOCIAL_CHANNEL_ENV)
def test_session_url_is_visible_text_in_social_channel_reply(agent_page: Page, env_name: str):
    """Automates test cases 1 to 4: on a Facebook, Instagram, WhatsApp or LINE ticket, the
    Remote Desktop session reply must contain the session URL as visible text, not only inside
    the href of 'Launch Session' (which is dropped when the reply is turned into plain text)."""
    ticket_id = _ticket_id_or_skip(env_name)
    composer, session_code, session_url = _open_reply_and_insert_session(agent_page, ticket_id)

    content = _capture_reply_content(agent_page, composer, ticket_id)

    visible_text = re.sub(r"<[^>]+>", " ", content)
    assert session_code in visible_text, f"session code missing from reply: {content!r}"
    assert session_url in visible_text, (
        "the session URL is only inside a link and will be lost on this plain-text channel; "
        f"reply content was: {content!r}"
    )


@pytest.mark.issue(15306)
def test_email_ticket_session_reply_keeps_launch_session_link(agent_page: Page):
    """Automates test case 8 (regression): on an email ticket the session reply still goes out
    as HTML, with 'Launch Session' linking to the session URL."""
    ticket_id = _ticket_id_or_skip("FAVEO_EMAIL_TICKET_ID")
    composer, _session_code, session_url = _open_reply_and_insert_session(agent_page, ticket_id)

    content = _capture_reply_content(agent_page, composer, ticket_id)

    assert "Launch Session" in content
    assert session_url in content


@pytest.mark.issue(15306)
def test_remote_desktop_providers_endpoint_and_button(agent_page: Page):
    """Automates part of test case 7: the providers endpoint answers, and when a provider is
    active the reply composer shows the Remote Desktop button with that provider in its menu."""
    response = agent_page.request.get("/agent/remote/desktop/providers")
    assert response.status == 200
    providers = response.json().get("data") or []
    assert all(p != "mesh-central" for p in providers)

    if not providers:
        pytest.skip("no Remote Desktop provider is active on this instance")

    ticket_id = None
    for env_name in SOCIAL_CHANNEL_ENV + ["FAVEO_EMAIL_TICKET_ID"]:
        if os.environ.get(env_name, "").strip():
            ticket_id = os.environ[env_name].strip()
            break
    if not ticket_id:
        pytest.skip("no ticket id configured to open the reply composer on")

    agent_page.goto(f"/thread/{ticket_id}")
    agent_page.get_by_role("button", name="Reply").first.click()
    toggle = agent_page.locator("#remote_desktop_toggle")
    expect(toggle).to_be_visible()
    toggle.click()
    labels = {"zoho-assist": "Zoho Assist", "microsoft-teams": "Microsoft Teams"}
    for provider in providers:
        if provider in labels:
            expect(agent_page.get_by_role("menuitem", name=labels[provider])).to_be_visible()
