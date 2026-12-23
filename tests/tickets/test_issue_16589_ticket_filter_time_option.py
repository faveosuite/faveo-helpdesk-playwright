import datetime
import re

import pytest
from playwright.sync_api import Page, expect

TICKETS_PATH = "/tickets"
TICKET_LIST_API = "/api/agent/ticket-list"

WHOLE_DAY_RANGE = re.compile(r"date::\d{4}-\d{2}-\d{2} 00:00:00~\d{4}-\d{2}-\d{2} 23:59:59")
CUSTOM_LABEL = re.compile(r"\d{2} \w{3}, \d{4} - \d{2} \w{3}, \d{4}")


# ---------------------------------------------------------------- helpers

def open_filter_panel(page: Page):
    """Open the ticket inbox and make sure the Filters aside is shown."""
    page.goto(TICKETS_PATH)
    toggle = page.locator("#btn-toggle-filters")
    expect(toggle).to_be_visible()
    if toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    aside = page.locator("#filter-aside")
    expect(aside).to_be_visible()
    return aside


def date_preset_select(aside, label: str):
    """The preset dropdown of a date filter. FormFieldTemplate gives its wrapper div the label as id."""
    select = aside.locator(f'[id="{label}"]').first.locator("select.filter-select")
    expect(select).to_be_visible()
    return select


def custom_range_popup(page: Page):
    """DatePresetField teleports its picker to <body> with popup-class dpf-popup-right."""
    return page.locator(".mx-datepicker-popup.dpf-popup-right")


def time_control_in(popup):
    return popup.locator(".mx-time, input[type='time']").or_(
        popup.get_by_text(re.compile(r"\btime\b", re.I))
    )


def _pct_decode(text: str) -> str:
    text = text.replace("+", " ")
    return re.sub(r"%([0-9A-Fa-f]{2})", lambda m: chr(int(m.group(1), 16)), text)


def query_value(url: str, key: str):
    """Decoded value of one query parameter, or None when absent."""
    query = url.split("?", 1)[1] if "?" in url else ""
    for part in query.split("&"):
        name, _, value = part.partition("=")
        if _pct_decode(name) == key:
            return _pct_decode(value)
    return None


def is_list_request_with(key: str):
    return lambda r: "api/agent/ticket-list" in r.url and query_value(r.url, key) not in (None, "", "null")


def is_list_request_without(key: str):
    return lambda r: "api/agent/ticket-list" in r.url and query_value(r.url, key) in (None, "", "null")


def list_total(page: Page, params: dict) -> int:
    response = page.request.get(TICKET_LIST_API, params=params)
    assert response.ok, f"ticket-list failed for {params}: {response.status}"
    return int(response.json()["data"]["total"])


def day_range(day: datetime.date, start_sec: int, end_sec: int) -> str:
    def hms(sec: int) -> str:
        return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"
    return f"date::{day.isoformat()} {hms(start_sec)}~{day.isoformat()} {hms(end_sec)}"


def clear_date_filter(page: Page, aside, label: str, key: str):
    """Put the date filter back to 'Any time' and re-apply, leaving the inbox as found."""
    select = date_preset_select(aside, label)
    select.select_option("none")
    expect(select).to_have_value("none")
    apply_btn = page.locator("#apply-filter")
    if apply_btn.is_enabled():
        with page.expect_request(is_list_request_without(key)):
            apply_btn.click()


# ---------------------------------------------------------------- tests kept from the first version

@pytest.mark.issue(16589)
@pytest.mark.parametrize("label", ["Updated At", "Created on", "Due within Next"])
def test_custom_date_range_offers_time_selection(agent_page: Page, label: str):
    """Automates: 'Custom Updated At range offers an optional time selection' and
    'Created on and Due within Next custom ranges also accept a time' (picker part).
    Fails while the custom range picker offers dates only."""
    aside = open_filter_panel(agent_page)
    select = date_preset_select(aside, label)

    select.select_option("custom")

    popup = custom_range_popup(agent_page)
    expect(popup).to_be_visible()

    time_control = popup.locator(".mx-time, input[type='time']").or_(
        popup.get_by_text(re.compile(r"\btime\b", re.I))
    )
    expect(time_control.first).to_be_visible()

    # leave the panel as found: close the picker and go back to "Any time"
    agent_page.keyboard.press("Escape")
    select.select_option("none")
    expect(select).to_have_value("none")


@pytest.mark.issue(16589)
def test_existing_updated_at_preset_still_applies(agent_page: Page):
    """Automates: 'Existing date presets still work after the change'."""
    aside = open_filter_panel(agent_page)
    select = date_preset_select(aside, "Updated At")
    apply_btn = agent_page.locator("#apply-filter")

    select.select_option("within_4_hours")
    expect(select).to_have_value("within_4_hours")
    expect(apply_btn).to_be_enabled()

    with agent_page.expect_request(
        lambda r: "api/agent/ticket-list" in r.url and "updated-at" in r.url
    ) as req_info:
        apply_btn.click()
    assert "updated-at" in req_info.value.url

    # restore: remove the date restriction again
    select = date_preset_select(aside, "Updated At")
    select.select_option("none")
    expect(select).to_have_value("none")
    if apply_btn.is_enabled():
        with agent_page.expect_request(lambda r: "api/agent/ticket-list" in r.url):
            apply_btn.click()


@pytest.mark.issue(16589)
def test_ticket_list_api_accepts_minute_level_range(agent_page: Page):
    """Automates the API step of 'Applied time range filters tickets to the minute':
    the list endpoint accepts a date-time range narrower than a day."""
    response = agent_page.request.get(
        TICKET_LIST_API,
        params={"updated-at": "date::2026-01-01 10:00:00~2026-01-01 10:30:00"},
    )
    assert response.ok, f"ticket-list rejected a time range: {response.status}"

    whole_day = agent_page.request.get(
        TICKET_LIST_API,
        params={"updated-at": "date::2026-01-01 00:00:00~2026-01-01 23:59:59"},
    )
    assert whole_day.ok, f"ticket-list rejected a whole-day range: {whole_day.status}"


# ---------------------------------------------------------------- added tests

@pytest.mark.issue(16589)
def test_updated_at_defaults_to_any_time_and_custom_range_enables_apply(agent_page: Page):
    """Automates: 'Custom Updated At range offers an optional time selection' (steps 2-5:
    default 'Any time', picker with time control, confirmed range shown, Apply enabled).
    Fails while the picker has no time control."""
    aside = open_filter_panel(agent_page)
    select = date_preset_select(aside, "Updated At")

    expect(select).to_have_value("none")
    expect(select.locator("option[value='none']")).to_have_text("Any time")
    expect(select.locator("option[value='custom']")).to_have_text("Select time period")

    select.select_option("custom")
    popup = custom_range_popup(agent_page)
    expect(popup).to_be_visible()
    expect(time_control_in(popup).first).to_be_visible()

    popup.locator(".mx-datepicker-btn-confirm").click()
    expect(popup).to_be_hidden()

    select = date_preset_select(aside, "Updated At")
    expect(select).to_have_value("custom")
    expect(select.locator("option[value='custom']")).to_have_text(CUSTOM_LABEL)
    expect(agent_page.locator("#apply-filter")).to_be_enabled()

    clear_date_filter(agent_page, aside, "Updated At", "updated-at")


@pytest.mark.issue(16589)
def test_ticket_list_time_range_splits_a_day_exactly(agent_page: Page):
    """Automates the API part of 'Applied time range filters tickets to the minute, not the whole day'.
    Splits a day that has tickets into ever smaller time windows: the two halves must always add up
    to the parent window, which only holds if the server honours the time of day, down to a window
    of under a minute that still finds a ticket."""
    first = agent_page.request.get(TICKET_LIST_API, params={"limit": 10})
    assert first.ok, f"ticket-list failed: {first.status}"
    tickets = first.json()["data"]["tickets"]
    if not tickets:
        pytest.skip("the agent sees no tickets; this check needs at least one")

    match = re.match(r"(\d{4}-\d{2}-\d{2})", str(tickets[0]["updated_at"]))
    assert match, f"unexpected updated_at format: {tickets[0]['updated_at']}"
    base_day = datetime.date.fromisoformat(match.group(1))

    day, parent = None, 0
    for offset in (0, -1, 1):
        candidate = base_day + datetime.timedelta(days=offset)
        count = list_total(agent_page, {"updated-at": day_range(candidate, 0, 86399)})
        if count > 0:
            day, parent = candidate, count
            break
    assert day is not None, "no day around the latest ticket's update returned tickets"

    lo, hi = 0, 86399
    while hi - lo >= 60:
        mid = (lo + hi) // 2
        left = list_total(agent_page, {"updated-at": day_range(day, lo, mid)})
        right = list_total(agent_page, {"updated-at": day_range(day, mid + 1, hi)})
        assert left + right == parent, (
            f"time window {day_range(day, lo, hi)} held {parent} tickets but its halves held "
            f"{left} + {right}; the time of day is not being applied"
        )
        if left > 0:
            hi, parent = mid, left
        else:
            lo, parent = mid + 1, right

    assert parent >= 1
    assert parent == list_total(agent_page, {"updated-at": day_range(day, lo, hi)})


@pytest.mark.issue(16589)
@pytest.mark.parametrize("label,key", [("Updated At", "updated-at"), ("Created on", "created-at")])
def test_date_only_custom_range_covers_whole_days(agent_page: Page, label: str, key: str):
    """Automates: 'Leaving the time empty keeps whole-day behaviour' for Updated At and Created on.
    A range confirmed without any time is sent as 00:00:00~23:59:59 and covers the start day's tickets."""
    aside = open_filter_panel(agent_page)
    select = date_preset_select(aside, label)

    select.select_option("custom")
    popup = custom_range_popup(agent_page)
    expect(popup).to_be_visible()
    popup.locator(".mx-datepicker-btn-confirm").click()
    expect(popup).to_be_hidden()

    select = date_preset_select(aside, label)
    expect(select.locator("option[value='custom']")).to_have_text(CUSTOM_LABEL)

    apply_btn = agent_page.locator("#apply-filter")
    expect(apply_btn).to_be_enabled()
    with agent_page.expect_request(is_list_request_with(key)) as req_info:
        apply_btn.click()

    sent = query_value(req_info.value.url, key)
    assert WHOLE_DAY_RANGE.fullmatch(sent), f"{key} was sent as {sent!r}, not as whole days"

    start_day = datetime.date.fromisoformat(sent[len("date::"):len("date::") + 10])
    whole_start_day = list_total(agent_page, {key: day_range(start_day, 0, 86399)})
    assert list_total(agent_page, {key: sent}) >= whole_start_day

    clear_date_filter(agent_page, aside, label, key)


@pytest.mark.issue(16589)
def test_time_option_offered_to_admin(admin_page: Page):
    """Automates: 'Time option available to admin and to an agent with limited department access'
    (admin part, step 1). Fails while the picker offers dates only."""
    aside = open_filter_panel(admin_page)
    select = date_preset_select(aside, "Updated At")

    select.select_option("custom")
    popup = custom_range_popup(admin_page)
    expect(popup).to_be_visible()
    expect(time_control_in(popup).first).to_be_visible()

    admin_page.keyboard.press("Escape")
    select.select_option("none")
    expect(select).to_have_value("none")


@pytest.mark.issue(16589)
def test_updated_at_presets_today_and_any_time(agent_page: Page):
    """Automates: 'Existing date presets still work after the change' (all four steps):
    Within 4 Hours and Today send their period, the result sets nest, Any time removes the restriction."""
    aside = open_filter_panel(agent_page)
    apply_btn = agent_page.locator("#apply-filter")

    select = date_preset_select(aside, "Updated At")
    expect(select).to_have_value("none")
    select.select_option("within_4_hours")
    expect(apply_btn).to_be_enabled()
    with agent_page.expect_request(is_list_request_with("updated-at")) as four_hours:
        apply_btn.click()
    assert query_value(four_hours.value.url, "updated-at") == "period::within_4_hours"

    select = date_preset_select(aside, "Updated At")
    select.select_option("today")
    expect(apply_btn).to_be_enabled()
    with agent_page.expect_request(is_list_request_with("updated-at")) as today:
        apply_btn.click()
    assert query_value(today.value.url, "updated-at") == "period::today"

    within_4 = list_total(agent_page, {"updated-at": "period::within_4_hours"})
    within_24 = list_total(agent_page, {"updated-at": "period::within_24_hours"})
    everything = list_total(agent_page, {})
    assert within_4 <= within_24 <= everything, (within_4, within_24, everything)
    assert list_total(agent_page, {"updated-at": "period::today"}) <= everything

    select = date_preset_select(aside, "Updated At")
    select.select_option("none")
    expect(apply_btn).to_be_enabled()
    with agent_page.expect_request(is_list_request_without("updated-at")):
        apply_btn.click()
    expect(date_preset_select(aside, "Updated At")).to_have_value("none")
