import re
import uuid

import pytest
from playwright.sync_api import Page, expect


DECODE_SAML_REQUEST_JS = """
async (location) => {
    const value = new URL(location).searchParams.get('SAMLRequest');
    if (!value) { return ''; }
    const binary = atob(value);
    const bytes = Uint8Array.from(binary, c => c.charCodeAt(0));
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
    return await new Response(stream).text();
}
"""

XSRF_JS = """
() => {
    const m = document.cookie.match(/(?:^|; )XSRF-TOKEN=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
}
"""

FORCED_PASSWORD_CONTEXT = re.compile(
    r'<samlp:RequestedAuthnContext[^>]*Comparison="exact"[^>]*>\s*'
    r'<saml:AuthnContextClassRef>\s*urn:oasis:names:tc:SAML:2\.0:ac:classes:PasswordProtectedTransport\s*</saml:AuthnContextClassRef>\s*'
    r'</samlp:RequestedAuthnContext>'
)

PLACEHOLDER_CERT = "qa-placeholder-not-a-real-certificate"
SAVED_MSG = "Single Sign On provider has been successfully saved"
DELETED_MSG = "The provider has been deleted Successfully"
NOT_FOUND_MSG = "The given provider does not exist"


def _letters_only_name(prefix: str) -> str:
    # Provider names are normalised to letters only, so the unique suffix must be letters too.
    suffix = "".join(chr(ord("a") + int(c, 16)) for c in uuid.uuid4().hex[:10])
    return prefix + suffix


def _base(page: Page) -> str:
    match = re.match(r"https?://[^/]+", page.url)
    assert match, "could not work out the application address from the current page"
    return match.group(0)


def _json_headers(page: Page) -> dict:
    return {
        "X-XSRF-TOKEN": page.evaluate(XSRF_JS),
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "application/json",
    }


def _payload(page: Page, name: str, **overrides) -> dict:
    base = _base(page)
    data = {
        "provider": name,
        "entity_id": base + "/qa-fake-idp/" + name,
        "sso_url": base + "/qa-fake-idp/" + name + "/saml2",
        "slo_url": base + "/qa-fake-idp/" + name + "/logout",
        "certificate": PLACEHOLDER_CERT,
        "status": 1,
        "logout_time": 0,
    }
    data.update(overrides)
    return data


def _fill_form(admin_page: Page, name: str, with_certificate: bool = True) -> None:
    admin_page.goto("/admin/single-sign-on/settings/add")
    expect(admin_page.get_by_text("SAML 2.0 Integration").first).to_be_visible()
    data = _payload(admin_page, name)
    admin_page.locator("#provider").fill(name)
    admin_page.locator("#entity_id").fill(data["entity_id"])
    admin_page.locator("#sso_url").fill(data["sso_url"])
    admin_page.locator("#slo_url").fill(data["slo_url"])
    if with_certificate:
        admin_page.locator("#certificate").fill(PLACEHOLDER_CERT)


def _find_provider(admin_page: Page, name: str) -> list:
    resp = admin_page.request.get("/api/SSO/list", params={"search": name})
    assert resp.ok, resp.text()
    rows = resp.json()["data"]["data"]
    return [r for r in rows if r["provider"] == name]


def _create_provider(admin_page: Page, name: str, disabled: bool = False) -> int:
    _fill_form(admin_page, name)
    if disabled:
        admin_page.get_by_role("radio", name="Disable").check()
    admin_page.locator("#submit_btn").click()
    expect(admin_page.get_by_text(SAVED_MSG)).to_be_visible()
    matching = _find_provider(admin_page, name)
    assert len(matching) == 1, matching
    return int(matching[0]["id"])


def _provider_details(admin_page: Page, provider_id: int) -> dict:
    resp = admin_page.request.get("/api/SSO/edit/" + str(provider_id))
    assert resp.ok, resp.text()
    return resp.json()["data"]


def _delete_provider(admin_page: Page, provider_id: int):
    return admin_page.request.delete("/api/SSO/delete/" + str(provider_id), headers=_json_headers(admin_page))


def _login_redirect(admin_page: Page, name: str):
    return admin_page.request.get("/saml2/" + name + "/login", max_redirects=0)


def _authn_request_xml(admin_page: Page, name: str) -> tuple:
    resp = _login_redirect(admin_page, name)
    assert resp.status in (301, 302, 303), "login did not redirect to the IdP: " + str(resp.status)
    location = resp.headers.get("location", "")
    assert "SAMLRequest=" in location, location
    xml = admin_page.evaluate(DECODE_SAML_REQUEST_JS, location)
    assert "<samlp:AuthnRequest" in xml, xml
    return location, xml


@pytest.mark.issue(16026)
def test_authn_request_does_not_force_exact_password_protected_transport(admin_page: Page):
    """Automates: The SAML login request does not force an exact PasswordProtectedTransport authentication context (steps 4-5)."""
    name = _letters_only_name("qaentra")
    provider_id = _create_provider(admin_page, name)
    try:
        _, xml = _authn_request_xml(admin_page, name)
        assert FORCED_PASSWORD_CONTEXT.search(xml) is None, (
            "AuthnRequest still forces Comparison=exact PasswordProtectedTransport, which makes "
            "Microsoft Entra reject passwordless sign-ins with AADSTS75011:\n" + xml
        )
    finally:
        _delete_provider(admin_page, provider_id)


@pytest.mark.issue(16026)
def test_new_provider_saved_enabled_and_deleted_cleanly(admin_page: Page):
    """Automates: The SAML login request does not force an exact PasswordProtectedTransport authentication context (steps 1-3 and 6: saved row, status, login_url, delete)."""
    name = _letters_only_name("qaentra")
    provider_id = _create_provider(admin_page, name)
    deleted = False
    try:
        details = _provider_details(admin_page, provider_id)
        assert details["provider"] == name
        assert int(details["status"]) == 1
        assert details["login_url"].endswith("/saml2/" + name + "/login"), details["login_url"]

        resp = _delete_provider(admin_page, provider_id)
        assert resp.ok, resp.text()
        assert resp.json()["message"] == DELETED_MSG
        deleted = True

        gone = admin_page.request.get("/api/SSO/edit/" + str(provider_id))
        assert gone.json()["message"] == NOT_FOUND_MSG
        assert _find_provider(admin_page, name) == []
    finally:
        if not deleted:
            _delete_provider(admin_page, provider_id)


@pytest.mark.issue(16026)
def test_authn_request_still_targets_provider_endpoints(admin_page: Page):
    """Automates the surrounding check: the SAML login request is still built correctly (Destination, ACS URL, Issuer, NameIDPolicy)."""
    name = _letters_only_name("qaentra")
    provider_id = _create_provider(admin_page, name)
    try:
        location, xml = _authn_request_xml(admin_page, name)
        assert ("/qa-fake-idp/" + name + "/saml2") in location
        assert re.search(r'Destination="[^"]*/qa-fake-idp/' + name + r'/saml2"', xml), xml
        assert re.search(r'AssertionConsumerServiceURL="[^"]*/saml2/' + name + r'/acs"', xml), xml
        assert re.search(r'<saml:Issuer>[^<]*/saml2/' + name + r'/metadata</saml:Issuer>', xml), xml
        assert "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent" in xml
    finally:
        _delete_provider(admin_page, provider_id)


@pytest.mark.issue(16026)
def test_disabled_provider_sends_no_authn_request_until_enabled(admin_page: Page):
    """Automates: A disabled SAML provider does not send a login request to the identity provider."""
    name = _letters_only_name("qadisabled")
    provider_id = _create_provider(admin_page, name, disabled=True)
    try:
        assert int(_provider_details(admin_page, provider_id)["status"]) == 0

        resp = _login_redirect(admin_page, name)
        assert "SAMLRequest=" not in resp.headers.get("location", ""), (
            "a disabled provider still redirected to the IdP with a SAMLRequest"
        )

        admin_page.goto("/admin/single-sign-on/settings/" + str(provider_id) + "/edit")
        expect(admin_page.locator("#provider")).to_have_value(name)
        admin_page.get_by_role("radio", name="Enable").check()
        admin_page.locator("#submit_btn").click()
        expect(admin_page.get_by_text(SAVED_MSG)).to_be_visible()
        assert int(_provider_details(admin_page, provider_id)["status"]) == 1

        location, _ = _authn_request_xml(admin_page, name)
        assert ("/qa-fake-idp/" + name + "/saml2") in location
    finally:
        _delete_provider(admin_page, provider_id)


@pytest.mark.issue(16026)
def test_provider_form_rejects_missing_and_invalid_values(admin_page: Page):
    """Automates: The SAML provider form rejects missing or invalid values."""
    name = _letters_only_name("qavalidate")
    provider_id = None
    try:
        # Missing certificate: the form refuses to submit and flags the field.
        _fill_form(admin_page, name, with_certificate=False)
        admin_page.locator("#submit_btn").click()
        expect(admin_page.get_by_text("This field is required").first).to_be_visible()
        expect(admin_page.get_by_text(SAVED_MSG)).to_have_count(0)
        assert _find_provider(admin_page, name) == []

        # Invalid SSO URL: the server refuses it.
        bad = admin_page.request.post(
            "/api/SSO/create",
            data=_payload(admin_page, name, sso_url="not-a-url"),
            headers=_json_headers(admin_page),
        )
        assert bad.status == 412, bad.text()
        assert re.search(r"format is invalid", bad.json()["message"]["sso_url"]), bad.text()
        assert _find_provider(admin_page, name) == []

        # Logout hours of 0 are brought back to 1.
        _fill_form(admin_page, name)
        admin_page.locator("label.toggle-switch").click()
        logout_hours = admin_page.locator("#logoutTime")
        expect(logout_hours).to_be_visible()
        logout_hours.fill("0")
        expect(logout_hours).to_have_value("1")

        admin_page.locator("#submit_btn").click()
        expect(admin_page.get_by_text(SAVED_MSG)).to_be_visible()
        matching = _find_provider(admin_page, name)
        assert len(matching) == 1, matching
        provider_id = int(matching[0]["id"])
        assert int(_provider_details(admin_page, provider_id)["logout_time"]) == 1

        # Same name again is refused.
        dup = admin_page.request.post(
            "/api/SSO/create",
            data=_payload(admin_page, name),
            headers=_json_headers(admin_page),
        )
        assert dup.status == 412, dup.text()
        assert "already been taken" in dup.json()["message"]["provider"], dup.text()
        assert len(_find_provider(admin_page, name)) == 1
    finally:
        if provider_id is not None:
            resp = _delete_provider(admin_page, provider_id)
            assert resp.json()["message"] == DELETED_MSG


@pytest.mark.issue(16026)
def test_agent_without_developer_settings_cannot_manage_saml(agent_page: Page, admin_page: Page):
    """Automates: An agent without developer settings permission cannot manage SAML providers (agent_page must be an agent without admin panel / manage_developer_settings access)."""
    name = _letters_only_name("qaagent")

    agent_page.goto("/admin/single-sign-on/settings/index")
    expect(agent_page.locator("#SAML-table")).to_have_count(0)

    listing = agent_page.request.get("/api/SSO/list", headers={"Accept": "application/json"})
    assert listing.status == 403, listing.text()

    created = agent_page.request.post(
        "/api/SSO/create",
        data=_payload(agent_page, name),
        headers=_json_headers(agent_page),
    )
    assert created.status == 403, created.text()

    admin_page.goto("/admin/single-sign-on/settings/index")
    expect(admin_page.locator("#SAML-table")).to_be_visible()
    leaked = _find_provider(admin_page, name)
    for row in leaked:
        _delete_provider(admin_page, int(row["id"]))
    assert leaked == [], "an agent without permission managed to create a SAML provider"


@pytest.mark.issue(16026)
def test_sp_metadata_still_served(admin_page: Page):
    """Automates: The SP metadata for a SAML provider is still served (steps 1-3)."""
    name = _letters_only_name("qaentra")
    provider_id = _create_provider(admin_page, name)
    try:
        resp = admin_page.request.get("/saml2/" + name + "/metadata")
        assert resp.ok, resp.status
        assert "xml" in resp.headers.get("content-type", "")
        body = resp.text()
        assert re.search(r'entityID="[^"]*/saml2/' + name + r'/metadata"', body), body
        assert re.search(r'Location="[^"]*/saml2/' + name + r'/acs"', body), body
    finally:
        _delete_provider(admin_page, provider_id)


@pytest.mark.issue(16026)
def test_sp_metadata_content_type_and_acs_match_saved_provider(admin_page: Page):
    """Automates: The SP metadata for a SAML provider is still served (Content-Type text/xml and ACS Location equal to the saved SP ACS URL)."""
    name = _letters_only_name("qaentra")
    provider_id = _create_provider(admin_page, name)
    try:
        resp = admin_page.request.get("/saml2/" + name + "/metadata")
        assert resp.ok, resp.status
        media_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        assert media_type == "text/xml", resp.headers.get("content-type")
        body = resp.text()
        assert "EntityDescriptor" in body
        acs = re.search(r'<md:AssertionConsumerService[^>]*Location="([^"]+)"', body)
        assert acs, body
        saved_acs = _provider_details(admin_page, provider_id)["SP_ACS_url"]
        assert acs.group(1) == saved_acs, (acs.group(1), saved_acs)
    finally:
        _delete_provider(admin_page, provider_id)
