"""Issue 16534: Line plugin - webhook calls and Line settings.

What a browser can check: a call to /line-webhook must answer with one JSON
document and must not leave a "Cannot modify header information - headers
already sent" entry in the exception logs (the second entry in the
reporter's screenshot). LineController::webhook sends a response early and
then returns another one, which is how that entry is produced.
"""
import json
import os
import re
import time
import uuid
import datetime

import pytest
from playwright.sync_api import Page, expect

HEADER_ERROR_TEXT = "Cannot modify header information"

# ---------------------------------------------------------------------------
# Pure-Python HMAC-SHA256 + base64, used to sign webhook bodies the way LINE does
# (LineController::isRequestToThisWebhookSecure). Only allowed imports are used.
# ---------------------------------------------------------------------------
_M32 = 0xFFFFFFFF


def _iroot(n, k):
    x = 1 << ((n.bit_length() + k - 1) // k)
    while True:
        y = ((k - 1) * x + n // x ** (k - 1)) // k
        if y >= x:
            return x
        x = y


def _primes(count):
    found = []
    candidate = 2
    while len(found) < count:
        if all(candidate % p for p in found if p * p <= candidate):
            found.append(candidate)
        candidate += 1
    return found


_PRIMES = _primes(64)
_H0 = [_iroot(p << 64, 2) & _M32 for p in _PRIMES[:8]]
_K = [_iroot(p << 96, 3) & _M32 for p in _PRIMES]


def _rotr(x, n):
    return ((x >> n) | (x << (32 - n))) & _M32


def _sha256(msg):
    h = list(_H0)
    bit_len = len(msg) * 8
    msg = msg + b"\x80" + b"\x00" * ((55 - len(msg)) % 64) + bit_len.to_bytes(8, "big")
    for i in range(0, len(msg), 64):
        w = [int.from_bytes(msg[i + j * 4:i + j * 4 + 4], "big") for j in range(16)]
        for j in range(16, 64):
            s0 = _rotr(w[j - 15], 7) ^ _rotr(w[j - 15], 18) ^ (w[j - 15] >> 3)
            s1 = _rotr(w[j - 2], 17) ^ _rotr(w[j - 2], 19) ^ (w[j - 2] >> 10)
            w.append((w[j - 16] + s0 + w[j - 7] + s1) & _M32)
        a, b, c, d, e, f, g, hh = h
        for j in range(64):
            big_s1 = _rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)
            ch = (e & f) ^ (~e & g)
            t1 = (hh + big_s1 + ch + _K[j] + w[j]) & _M32
            big_s0 = _rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)
            maj = (a & b) ^ (a & c) ^ (b & c)
            t2 = (big_s0 + maj) & _M32
            hh, g, f, e, d, c, b, a = g, f, e, (d + t1) & _M32, c, b, a, (t1 + t2) & _M32
        h = [(x + y) & _M32 for x, y in zip(h, [a, b, c, d, e, f, g, hh])]
    return b"".join(x.to_bytes(4, "big") for x in h)


def _hmac_sha256(key_bytes, msg):
    if len(key_bytes) > 64:
        key_bytes = _sha256(key_bytes)
    key_bytes = key_bytes + b"\x00" * (64 - len(key_bytes))
    inner = _sha256(bytes(k ^ 0x36 for k in key_bytes) + msg)
    return _sha256(bytes(k ^ 0x5C for k in key_bytes) + inner)


_B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _b64(data):
    out = []
    for i in range(0, len(data), 3):
        chunk = data[i:i + 3]
        n = int.from_bytes(chunk + b"\x00" * (3 - len(chunk)), "big")
        chars = [_B64[(n >> s) & 63] for s in (18, 12, 6, 0)]
        if len(chunk) < 3:
            chars[len(chunk) + 1:] = "=" * (3 - len(chunk))
        out.append("".join(chars))
    return "".join(out)


def _sign_body(body, signing_value):
    return _b64(_hmac_sha256(signing_value.encode("utf-8"), body.encode("utf-8")))


def _random_value(length_parts=1):
    """A unique throw-away value generated at run time for the test configuration."""
    return "".join(uuid.uuid4().hex for _ in range(length_parts))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _request_headers(p: Page):
    headers = {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}
    meta_value = p.evaluate(
        "() => { const m = document.querySelector('meta[name=\"csrf-token\"]'); return m ? m.content : null; }"
    )
    if meta_value:
        headers["X-CSRF-TOKEN"] = meta_value
        return headers
    for cookie in p.context.cookies():
        if cookie["name"] == "XSRF-TOKEN":
            headers["X-XSRF-TOKEN"] = re.sub(
                r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), cookie["value"]
            )
    return headers


def _payload(resp):
    body = resp.json()
    return body.get("data", body)


def _default_log_category_id(admin_page: Page):
    resp = admin_page.request.get(
        "/api/log-category-list", params={"search-query": "default", "limit": "50"}
    )
    assert resp.ok, f"log category list failed: {resp.status}"
    data = _payload(resp)
    rows = data.get("data", []) if isinstance(data, dict) else data
    for row in rows:
        if str(row.get("name", "")).lower() == "default":
            return row["id"]
    pytest.fail("No 'default' exception log category found on this instance")


def _header_error_count(admin_page: Page, category_id):
    resp = admin_page.request.get(
        "/api/logs/exception",
        params={"category_id": str(category_id), "search-query": HEADER_ERROR_TEXT, "limit": "1"},
    )
    assert resp.ok, f"exception log list failed: {resp.status}"
    data = _payload(resp)
    if isinstance(data, dict) and "total" in data:
        return int(data["total"])
    return int(data["data"]["total"])


@pytest.fixture
def line_channel(admin_page: Page):
    """A throw-away, active Line configuration whose values are generated at run time."""
    admin_page.goto("/admin/line/settings")
    headers = _request_headers(admin_page)
    suffix = uuid.uuid4().hex[:10]
    signing_value = _random_value()
    channel = {
        "name": f"qa-line-16534-{suffix}",
        "channel_id": f"qa16534{suffix}",
        "channel_secret": signing_value,
        "channelAccessToken": _random_value(2),
        "active": 1,
        "new_ticket_interval": 7,
    }
    created = admin_page.request.post("/line/api/lineCreateOrUpdate", data=channel, headers=headers)
    assert created.ok, f"could not create Line configuration: {created.status} {created.text()[:300]}"
    listing = admin_page.request.get("/line/api/lineApiList", params={"search-query": channel["name"]})
    assert listing.ok
    rows = _payload(listing).get("data", [])
    row = next((r for r in rows if r.get("name") == channel["name"]), None)
    assert row is not None, "created Line configuration not returned by lineApiList"
    yield {"id": row["id"], "name": channel["name"], "signing_value": signing_value}
    admin_page.request.delete(f"/line/api/lineDeleteCredentials/{row['id']}", headers=headers)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
@pytest.mark.issue(16534)
@pytest.mark.parametrize("kind", ["signed_empty_events", "signed_follow_event", "unsigned"])
def test_line_webhook_call_logs_no_headers_already_sent(page: Page, admin_page: Page, line_channel, kind):
    """Automates: Calls to the Line webhook do not log "Cannot modify header information - headers already sent".

    None of these bodies queue a message, so nothing is left in line_webhook_store.
    """
    category_id = _default_log_category_id(admin_page)
    before = _header_error_count(admin_page, category_id)

    if kind == "signed_empty_events":
        body = json.dumps({"destination": f"Uqa{uuid.uuid4().hex[:8]}", "events": []})
    else:
        body = json.dumps({
            "destination": f"Uqa{uuid.uuid4().hex[:8]}",
            "events": [{"type": "follow", "source": {"userId": f"Uqa{uuid.uuid4().hex[:8]}"}}],
        })
    headers = {"Content-Type": "application/json"}
    if kind == "unsigned":
        headers["x-line-signature"] = "wrong-signature"
    else:
        headers["x-line-signature"] = _sign_body(body, line_channel["signing_value"])

    resp = page.request.post("/line-webhook", data=body, headers=headers)
    if kind != "unsigned":
        assert resp.status == 200, f"signed webhook call answered {resp.status}"
    text = resp.text().strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        pytest.fail(f"webhook answer is not one JSON document: {text[:300]}")
    assert isinstance(parsed, dict)

    # The error is written while the request shuts down; re-read the log a few times.
    deadline = time.monotonic() + 8
    after = before
    while time.monotonic() < deadline and after == before:
        after = _header_error_count(admin_page, category_id)
    assert after == before, (
        f"{after - before} new '{HEADER_ERROR_TEXT}' exception log entr(y/ies) after a {kind} webhook call"
    )


@pytest.mark.issue(16534)
def test_line_settings_page_lists_configuration(admin_page: Page, line_channel):
    """Automates: Line settings page still lists configurations and the Webhook URL."""
    admin_page.goto("/admin/line/settings")
    expect(admin_page.get_by_role("heading", name="Line", exact=True)).to_be_visible()
    expect(admin_page.get_by_text("Webhook URL").first).to_be_visible()
    expect(admin_page.get_by_text(line_channel["name"], exact=True)).to_be_visible()


@pytest.mark.issue(16534)
def test_line_settings_api_refused_for_agent(agent_page: Page):
    """Automates: Line settings are only reachable with the Line plugin permission (agent API step)."""
    resp = agent_page.request.get("/line/api/lineApiList", headers={"Accept": "application/json"})
    granted = False
    if resp.status == 200:
        try:
            body = resp.json()
            granted = bool(body.get("success")) and "data" in body
        except ValueError:
            granted = False
    assert not granted, "an agent without manage_plugin_line received Line configuration data"
