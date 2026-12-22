"""Kanalenhub and website (v0.4): acceptance criteria 38-51 and the details around them."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from typing import Any

from aiohttp import ClientError
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker
import yaml

from custom_components.gastpagina import ical, metadata as md
from custom_components.gastpagina.const import (
    CONF_CALENDAR,
    CONF_FEED_AIRBNB,
    CONF_FEED_BOOKING,
    CONF_HOURS_AFTER,
    CONF_HOURS_BEFORE,
    CONF_MAX_ATTEMPTS,
    CONF_MIN_CODE_LENGTH,
    DOMAIN,
    EVENT_BOOKING_CANCELLED,
    EVENT_BOOKING_NEW,
    EVENT_CODE_CREATED,
    EVENT_REQUEST,
    EVENT_REQUEST_CONFIRMED,
    EVENT_REQUEST_EXPIRED,
    EVENT_REQUEST_REJECTED,
    SITE_DIR,
)
from custom_components.gastpagina.website import parse_rental

from .conftest import CODE, DEVICES_YAML, TITLE, TZ, Harness

AIRBNB = "https://www.airbnb.be/calendar/ical/123.ics?s=geheim"
BOOKING = "https://admin.booking.com/hotel/hoteladmin/ical.html?t=geheim"

RENTAL_YAML = """
verhuur:
  min_nachten: 2
  max_personen: 4
  termijn_uren: 24
  prijzen:
    standaard: 110
    seizoenen:
      - { van: "07-01", tot: "08-31", per_nacht: 150, min_nachten: 7 }
    schoonmaak: 60
    toeristenbelasting_pp_pn: 3
"""


def _entry(**extra: Any) -> dict[str, Any]:
    return {
        CONF_CALENDAR: "calendar.gasten",
        CONF_HOURS_BEFORE: 24,
        CONF_HOURS_AFTER: 0,
        CONF_MIN_CODE_LENGTH: 10,
        CONF_MAX_ATTEMPTS: 5,
        CONF_FEED_AIRBNB: AIRBNB,
        CONF_FEED_BOOKING: BOOKING,
        **extra,
    }


FEEDS = pytest.mark.parametrize("entry_data", [_entry()])
SITE = pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + RENTAL_YAML])


def vevent(uid: str, start: str, end: str, summary: str = "Reserved", desc: str = "") -> str:
    lines = [
        "BEGIN:VEVENT",
        f"DTSTART;VALUE=DATE:{start}",
        f"DTEND;VALUE=DATE:{end}",
        f"UID:{uid}",
        f"SUMMARY:{summary}",
    ]
    if desc:
        lines.append(f"DESCRIPTION:{desc}")
    return "\r\n".join([*lines, "END:VEVENT"])


def feed(*events: str) -> str:
    return "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Airbnb Inc//Hosting Calendar//EN",
            *events,
            "END:VCALENDAR",
            "",
        ]
    )


AIRBNB_DESC = (
    "Reservation URL: https://www.airbnb.com/hosting/reservations/details/HMABCD1234\\n"
    "Phone Number (Last 4 Digits): 4821"
)
STAY = vevent("abc@airbnb.com", "20261210", "20261214", desc=AIRBNB_DESC)


@pytest.fixture(autouse=True)
def _feeds(aioclient_mock: AiohttpClientMocker) -> None:
    """Patch the HTTP session before the integration starts; empty feeds by default."""
    serve(aioclient_mock)


def serve(mock: AiohttpClientMocker, airbnb: str | None = None, booking: str = "") -> None:
    mock.clear_requests()
    mock.get(AIRBNB, text=airbnb if airbnb is not None else feed())
    mock.get(BOOKING, text=booking or feed())


async def sync(harness: Harness) -> dict[str, Any]:
    response = await harness.hass.services.async_call(
        DOMAIN, "sync_now", blocking=True, return_response=True
    )
    await harness.hass.async_block_till_done()
    return response


def by_source(harness: Harness, source: str) -> list[Any]:
    return [e for e in harness.calendar.events if md.read(e.description).get("bron") == source]


def issue_keys(harness: Harness) -> set[str]:
    registry = ir.async_get(harness.hass)
    return {i.translation_key for (d, _), i in registry.issues.items() if d == DOMAIN}


async def links(harness: Harness) -> dict[str, str]:
    response = await harness.hass.services.async_call(
        DOMAIN, "feed_links", blocking=True, return_response=True
    )
    return response["links"]


async def export(harness: Harness, channel: str) -> tuple[int, str]:
    url = (await links(harness))[channel]
    path = url[url.index("/api/") :]
    resp = await harness.client.get(path)
    return resp.status, await resp.text()


# --- 38. a new Airbnb booking becomes a timed event, then gets a code -----------------------------


@FEEDS
async def test_new_airbnb_booking(harness: Harness, aioclient_mock: AiohttpClientMocker) -> None:
    serve(aioclient_mock, feed(STAY))
    news = async_capture_events(harness.hass, EVENT_BOOKING_NEW)
    codes = async_capture_events(harness.hass, EVENT_CODE_CREATED)
    result = await sync(harness)
    assert result["feeds"]["airbnb"]["nieuw"] == 1

    (event,) = by_source(harness, "airbnb")
    meta = md.read(event.description)
    assert meta["extern"] == "abc@airbnb.com"
    assert meta["tel4"] == "4821"
    assert meta["reservatie"].endswith("/HMABCD1234")
    assert event.summary == "Airbnb - 4821"
    assert event.start == datetime(2026, 12, 10, 16, 0, tzinfo=TZ)
    assert event.end == datetime(2026, 12, 14, 10, 0, tzinfo=TZ)
    assert re.search(r"^code: \S+", event.description, re.MULTILINE)
    assert len(news) == 1
    assert len(codes) == 1
    assert harness.hass.states.get("binary_sensor.gastpagina_feed_airbnb_ok").state == "on"


@FEEDS
async def test_same_feed_twice_changes_nothing(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock, feed(STAY))
    await sync(harness)
    before = list(harness.calendar.events)
    result = await sync(harness)
    assert result["feeds"]["airbnb"] == {"nieuw": 0, "gewijzigd": 0, "geannuleerd": 0}
    assert harness.calendar.events == before


# --- 39. new dates: the event moves, the code stays -----------------------------------------------


@FEEDS
async def test_changed_dates_keep_the_code(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock, feed(STAY))
    await sync(harness)
    (event,) = by_source(harness, "airbnb")
    code = re.search(r"^code: (\S+)", event.description, re.MULTILINE).group(1)

    serve(aioclient_mock, feed(vevent("abc@airbnb.com", "20261211", "20261216", desc=AIRBNB_DESC)))
    result = await sync(harness)
    assert result["feeds"]["airbnb"]["gewijzigd"] == 1
    (event,) = by_source(harness, "airbnb")
    assert event.start == datetime(2026, 12, 11, 16, 0, tzinfo=TZ)
    assert event.end == datetime(2026, 12, 16, 10, 0, tzinfo=TZ)
    assert f"code: {code}" in event.description


# --- 40. gone from the feed: removed, notified ----------------------------------------------------


@FEEDS
async def test_cancelled_booking_is_removed(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock, feed(STAY))
    await sync(harness)
    cancelled = async_capture_events(harness.hass, EVENT_BOOKING_CANCELLED)
    serve(aioclient_mock, feed())
    result = await sync(harness)
    assert result["feeds"]["airbnb"]["geannuleerd"] == 1
    assert by_source(harness, "airbnb") == []
    assert len(cancelled) == 1
    notes = harness.hass.data["persistent_notification"]
    assert any(n["title"] == "Boeking geannuleerd" for n in notes.values())


@FEEDS
async def test_mass_removal_is_held_back(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    stays = [
        vevent(f"s{i}@airbnb.com", f"202612{10 + 2 * i}", f"202612{11 + 2 * i}") for i in range(5)
    ]
    serve(aioclient_mock, feed(*stays))
    await sync(harness)
    assert len(by_source(harness, "airbnb")) == 5
    serve(aioclient_mock, feed())
    await sync(harness)
    assert len(by_source(harness, "airbnb")) == 5
    assert "feed_mass_removal" in issue_keys(harness)


# --- 41. a failing feed: issue after 3, nothing removed ------------------------------------------


@FEEDS
async def test_failing_feed(harness: Harness, aioclient_mock: AiohttpClientMocker) -> None:
    serve(aioclient_mock, feed(STAY))
    await sync(harness)
    aioclient_mock.clear_requests()
    aioclient_mock.get(AIRBNB, exc=ClientError())
    aioclient_mock.get(BOOKING, text=feed())
    for _ in range(3):
        await sync(harness)
    assert "feed_failing" in issue_keys(harness)
    assert len(by_source(harness, "airbnb")) == 1
    assert harness.hass.states.get("binary_sensor.gastpagina_feed_airbnb_ok").state == "off"

    serve(aioclient_mock, feed(STAY))
    await sync(harness)
    assert "feed_failing" not in issue_keys(harness)


@FEEDS
async def test_not_a_calendar_counts_as_failure(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock, "<html>login</html>")
    await sync(harness)
    assert harness.hass.states.get("binary_sensor.gastpagina_feed_airbnb_ok").state == "off"


# --- 42. outgoing feeds: per channel, without guest data ----------------------------------------


@FEEDS
async def test_export_per_channel(harness: Harness, aioclient_mock: AiohttpClientMocker) -> None:
    serve(
        aioclient_mock,
        feed(STAY),
        feed(vevent("b1", "20261220", "20261223", "CLOSED - Not available")),
    )
    await sync(harness)

    status, airbnb = await export(harness, "airbnb")
    assert status == 200
    days = {(e.start.isoformat(), e.end.isoformat()) for e in ical.parse(airbnb)}
    assert ("2026-12-10", "2026-12-14") not in days  # its own booking
    assert ("2026-12-20", "2026-12-23") in days  # from Booking.com
    assert ("2026-11-03", "2026-11-07") in days  # the owner's booking

    _status, booking = await export(harness, "booking")
    days = {(e.start.isoformat(), e.end.isoformat()) for e in ical.parse(booking)}
    assert ("2026-12-10", "2026-12-14") in days
    assert ("2026-12-20", "2026-12-23") not in days

    for text in (airbnb, booking):
        assert "4821" not in text
        assert "Peeters" not in text
        assert "ZEE" not in text.upper().replace("BEZET", "")
        assert "SUMMARY:Bezet" in text


@FEEDS
async def test_airbnb_block_is_imported_without_code(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(
        aioclient_mock,
        feed(vevent("blk@airbnb.com", "20261218", "20261220", "Airbnb (Not available)")),
    )
    await sync(harness)
    await harness.tick(timedelta(seconds=61))
    (event,) = by_source(harness, "airbnb")
    assert md.read(event.description)["soort"] == "blokkade"
    assert "code: geen" in event.description
    # Platform blocks never count as a double booking.
    harness.calendar.add(
        uid="eigen",
        summary="Eigen gast",
        start=datetime(2026, 12, 18, 16, 0, tzinfo=TZ),
        end=datetime(2026, 12, 20, 10, 0, tzinfo=TZ),
    )
    await harness.tick(timedelta(seconds=61))
    assert "double_booking" not in issue_keys(harness)


# --- 43. tokens --------------------------------------------------------------------------------


@FEEDS
async def test_wrong_token_and_rotation(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock)
    resp = await harness.client.get("/api/gastpagina/ical/fout/airbnb.ics")
    assert resp.status == 404
    old = (await links(harness))["airbnb"]
    old_path = old[old.index("/api/") :]
    assert (await harness.client.get(old_path)).status == 200
    await harness.hass.services.async_call(
        DOMAIN, "rotate_feed_token", {"kanaal": "airbnb"}, blocking=True, return_response=True
    )
    assert (await harness.client.get(old_path)).status == 404
    new = (await links(harness))["airbnb"]
    assert (await harness.client.get(new[new.index("/api/") :])).status == 200
    # The other channel keeps its link.
    assert (await export(harness, "booking"))[0] == 200


# --- agenda feed for the owner's calendar app ------------------------------------------------


@FEEDS
async def test_agenda_feed_shows_stays_without_contact_details(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock)
    harness.calendar.add(
        uid="optie-1",
        summary="An Peeters (website)",
        start=datetime(2027, 1, 8, 16, 0, tzinfo=TZ),
        end=datetime(2027, 1, 11, 10, 0, tzinfo=TZ),
        code=None,
        description=(
            "bron: website\nstatus: optie\npersonen: 2\nemail: an@example.be\n"
            "telefoon: +32 470 12 34 56\nbedrag: 480"
        ),
    )
    harness.calendar.add(
        uid="blok-1",
        summary="Airbnb (Not available)",
        start=date(2027, 3, 1),
        end=date(2027, 11, 12),
        code=None,
        description="bron: airbnb\nsoort: blokkade",
    )
    url = (await links(harness))["agenda"]
    assert "/api/gastpagina/agenda/" in url
    assert url.endswith("/gasten.ics")
    resp = await harness.client.get(url[url.index("/api/") :])
    assert resp.status == 200
    assert resp.content_type == "text/calendar"
    text = await resp.text()
    unfolded = text.replace("\r\n ", "")
    assert "X-WR-CALNAME:Gasten" in text
    assert "SUMMARY:Optie: An Peeters (website)" in unfolded
    assert "DTSTART:20270108T150000Z" in text
    assert "DTEND:20270111T090000Z" in text
    assert "STATUS:TENTATIVE" in text
    assert "Personen: 2" in unfolded
    assert "Via: Website" in unfolded
    # Guest code of the stay that has one, but never contact details or codes.
    assert f"SUMMARY:{TITLE}" in unfolded
    for secret in ("an@example.be", "470", "code:", CODE):
        assert secret not in unfolded
    # Platform blocks are dates, not guests.
    assert "Not available" not in unfolded


@FEEDS
async def test_agenda_names_airbnb_guests(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock)
    link = "https://www.airbnb.com/hosting/reservations/details/HMPYMBEDWW"
    harness.calendar.add(
        uid="abnb-1",
        summary="Airbnb - 8782",
        start=datetime(2027, 1, 8, 16, 0, tzinfo=TZ),
        end=datetime(2027, 1, 11, 10, 0, tzinfo=TZ),
        code=None,
        description=f"bron: airbnb\nextern: x@airbnb.com\ntel4: 8782\nreservatie: {link}",
    )
    harness.calendar.add(
        uid="abnb-2",
        summary="Jan Peeters",
        start=datetime(2027, 2, 8, 16, 0, tzinfo=TZ),
        end=datetime(2027, 2, 11, 10, 0, tzinfo=TZ),
        code=None,
        description="bron: airbnb\nextern: y@airbnb.com\ntel4: 1234",
    )
    url = (await links(harness))["agenda"]
    text = (await (await harness.client.get(url[url.index("/api/") :])).text()).replace("\r\n ", "")
    assert "SUMMARY:Airbnb-gast (tel. …8782)" in text
    assert "SUMMARY:Airbnb: Jan Peeters" in text
    assert f"URL:{link}" in text
    assert f"Reservatie: {link}" in text


def test_default_titles() -> None:
    from custom_components.gastpagina.hub import is_default_title

    assert is_default_title("Airbnb - 8782", "airbnb")
    assert is_default_title("Airbnb", "airbnb")
    assert is_default_title("Airbnb - geblokkeerd", "airbnb")
    assert not is_default_title("Airbnb: Jan Peeters", "airbnb")
    assert not is_default_title("Jan Peeters", "airbnb")


@FEEDS
async def test_agenda_token_is_separate(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    serve(aioclient_mock)
    all_links = await links(harness)
    airbnb_token = all_links["airbnb"].split("/")[-2]
    agenda = all_links["agenda"]
    agenda_path = agenda[agenda.index("/api/") :]
    # A channel token does not open the agenda, nor does another file name.
    wrong = f"/api/gastpagina/agenda/{airbnb_token}/gasten.ics"
    assert (await harness.client.get(wrong)).status == 404
    assert (await harness.client.get(agenda_path.replace("gasten.ics", "x.ics"))).status == 404
    # Rotating all platform feeds keeps the agenda link; rotating `agenda` changes it.
    await harness.hass.services.async_call(
        DOMAIN, "rotate_feed_token", {}, blocking=True, return_response=True
    )
    assert (await harness.client.get(agenda_path)).status == 200
    await harness.hass.services.async_call(
        DOMAIN, "rotate_feed_token", {"kanaal": "agenda"}, blocking=True, return_response=True
    )
    assert (await harness.client.get(agenda_path)).status == 404
    new = (await links(harness))["agenda"]
    assert (await harness.client.get(new[new.index("/api/") :])).status == 200


# --- website ------------------------------------------------------------------------------------


REQUEST = {
    "naam": "An Peeters",
    "email": "an@example.be",
    "telefoon": "+32 470 12 34 56",
    "personen": 2,
    "aankomst": "2027-01-08",
    "vertrek": "2027-01-11",
    "bericht": "Hallo!\ncode: GEHACKT-1234-CODE",
}


async def ask(harness: Harness, **changes: Any) -> tuple[int, dict[str, Any]]:
    resp = await harness.client.post("/api/gastpagina/aanvraag", json={**REQUEST, **changes})
    return resp.status, await resp.json()


def options(harness: Harness) -> list[Any]:
    return [e for e in harness.calendar.events if md.is_option(md.read(e.description))]


@SITE
async def test_availability_shows_only_dates(harness: Harness) -> None:
    resp = await harness.client.get("/api/gastpagina/beschikbaarheid")
    body = await resp.json()
    assert resp.status == 200
    assert body["bezet"] == [["2026-11-04", "2026-11-07"]]
    assert body["min_nachten"] == 2
    assert body["inchecken"] == "16:00"
    assert body["toon_opsplitsing"] is True
    assert "Peeters" not in str(body)


async def test_website_api_off_without_section(harness: Harness) -> None:
    resp = await harness.client.get("/api/gastpagina/beschikbaarheid")
    assert resp.status == 404


@SITE
async def test_price(harness: Harness) -> None:
    resp = await harness.client.get(
        "/api/gastpagina/prijs?aankomst=2027-01-08&vertrek=2027-01-11&personen=2"
    )
    assert await resp.json() == {
        "nachten": 3,
        "logies": 330,
        "extra_gasten": 0,
        "weekkorting": 0,
        "schoonmaak": 60,
        "toeristenbelasting": 18,
        "totaal": 408,
        "indicatief": True,
    }
    resp = await harness.client.get(
        "/api/gastpagina/prijs?aankomst=2027-07-10&vertrek=2027-07-12&personen=2"
    )
    assert (await resp.json())["error"] == "te_kort"  # 7 nights in summer


# --- the site on its own domain: CORS for listed websites only -------------------------------

ELSEWHERE = pytest.mark.parametrize(
    "devices_yaml",
    [
        DEVICES_YAML
        + RENTAL_YAML
        + "  websites: [https://HetZeemonster.be, https://www.hetzeemonster.be/]\n"
    ],
)


@ELSEWHERE
async def test_cors_for_listed_website(harness: Harness) -> None:
    for origin in ("https://hetzeemonster.be", "https://www.hetzeemonster.be"):
        resp = await harness.client.get(
            "/api/gastpagina/beschikbaarheid", headers={"Origin": origin}
        )
        assert resp.status == 200
        assert resp.headers["Access-Control-Allow-Origin"] == origin
        assert "Access-Control-Allow-Credentials" not in resp.headers
        assert resp.headers["Vary"] == "Origin"
    resp = await harness.client.get(
        "/api/gastpagina/prijs?aankomst=2027-01-08&vertrek=2027-01-11&personen=2",
        headers={"Origin": "https://hetzeemonster.be"},
    )
    assert resp.headers["Access-Control-Allow-Origin"] == "https://hetzeemonster.be"


@ELSEWHERE
async def test_cors_not_for_other_websites(harness: Harness) -> None:
    for origin in ("https://evil.example", "http://hetzeemonster.be", "null"):
        resp = await harness.client.get(
            "/api/gastpagina/beschikbaarheid", headers={"Origin": origin}
        )
        assert resp.status == 200
        assert "Access-Control-Allow-Origin" not in resp.headers


@SITE
async def test_cors_off_without_websites(harness: Harness) -> None:
    resp = await harness.client.get(
        "/api/gastpagina/beschikbaarheid", headers={"Origin": "https://hetzeemonster.be"}
    )
    assert "Access-Control-Allow-Origin" not in resp.headers


@ELSEWHERE
async def test_request_as_plain_text_from_website(harness: Harness) -> None:
    """The site posts text/plain, so the browser sends no preflight."""
    resp = await harness.client.post(
        "/api/gastpagina/aanvraag",
        data=json.dumps(REQUEST),
        headers={"Content-Type": "text/plain;charset=UTF-8", "Origin": "https://hetzeemonster.be"},
    )
    assert resp.status == 201, await resp.text()
    assert resp.headers["Access-Control-Allow-Origin"] == "https://hetzeemonster.be"
    resp = await harness.client.post(
        "/api/gastpagina/aanvraag",
        data=json.dumps({**REQUEST, "email": "fout"}),
        headers={"Content-Type": "text/plain", "Origin": "https://hetzeemonster.be"},
    )
    assert resp.status == 400
    assert resp.headers["Access-Control-Allow-Origin"] == "https://hetzeemonster.be"


# --- 44. two requests for the same nights: one wins ---------------------------------------------


@SITE
async def test_concurrent_requests(harness: Harness) -> None:
    first, second = await asyncio.gather(ask(harness), ask(harness, email="ander@example.be"))
    assert sorted([first[0], second[0]]) == [201, 409]
    assert len(options(harness)) == 1


# --- 45. option: blocked in the feeds, no code; confirm/decline/expire ------------------------


@SITE
async def test_request_confirm(harness: Harness) -> None:
    requests = async_capture_events(harness.hass, EVENT_REQUEST)
    status, body = await ask(harness)
    assert status == 201, body
    assert body["prijs"]["totaal"] == 408
    (option,) = options(harness)
    assert option.summary == "An Peeters (website)"
    assert "> code: GEHACKT" in option.description  # quoted, so not a code
    await harness.tick(timedelta(seconds=61))
    (option,) = options(harness)
    assert not re.search(r"^code:", option.description, re.MULTILINE)
    assert len(requests) == 1
    assert harness.hass.states.get("sensor.gastpagina_openstaande_aanvragen").state == "1"

    _status, text = await export(harness, "airbnb")
    assert ("2027-01-08", "2027-01-11") in {
        (e.start.isoformat(), e.end.isoformat()) for e in ical.parse(text)
    }

    confirmed = async_capture_events(harness.hass, EVENT_REQUEST_CONFIRMED)
    codes = async_capture_events(harness.hass, EVENT_CODE_CREATED)
    await harness.hass.services.async_call(
        DOMAIN, "bevestig", {"booking": "An Peeters (website)"}, blocking=True
    )
    await harness.hass.async_block_till_done()
    assert options(harness) == []
    (booking,) = [e for e in harness.calendar.events if e.summary == "An Peeters (website)"]
    assert md.read(booking.description)["status"] == "bevestigd"
    assert re.search(r"^code: \S+", booking.description, re.MULTILINE)
    assert confirmed[0].data["email"] == "an@example.be"
    assert len(codes) == 1


@SITE
async def test_request_reject_frees_the_nights(harness: Harness) -> None:
    await ask(harness)
    await harness.hass.services.async_call(
        DOMAIN, "weiger", {"booking": "An Peeters (website)", "reden": "vol"}, blocking=True
    )
    assert options(harness) == []
    status, _body = await ask(harness, email="ander@example.be")
    assert status == 201


def edit_status(harness: Harness, status: str, extra: str = "") -> None:
    """The owner edits the request in HA's calendar: `status: optie` becomes something else."""
    (option,) = options(harness)
    index = harness.calendar.events.index(option)
    description = option.description.replace("status: optie", f"status: {status}") + extra
    harness.calendar.events[index] = dataclasses.replace(option, description=description)


@SITE
async def test_confirm_in_the_calendar(harness: Harness) -> None:
    confirmed = async_capture_events(harness.hass, EVENT_REQUEST_CONFIRMED)
    await ask(harness)
    edit_status(harness, "Bevestigd")
    await harness.tick(timedelta(seconds=61))
    (booking,) = [e for e in harness.calendar.events if e.summary == "An Peeters (website)"]
    meta = md.read(booking.description)
    assert meta["status"] == "bevestigd"
    assert "bevestigd_op" in meta
    assert re.search(r"^code: \S+", booking.description, re.MULTILINE)
    assert len(confirmed) == 1
    assert confirmed[0].data["email"] == "an@example.be"
    await harness.tick(timedelta(seconds=61))
    assert len(confirmed) == 1  # handled once


@SITE
async def test_service_confirm_is_not_handled_twice(harness: Harness) -> None:
    confirmed = async_capture_events(harness.hass, EVENT_REQUEST_CONFIRMED)
    await ask(harness)
    await harness.hass.services.async_call(
        DOMAIN, "bevestig", {"booking": "An Peeters (website)"}, blocking=True
    )
    await harness.tick(timedelta(seconds=61))
    assert len(confirmed) == 1


@SITE
async def test_reject_in_the_calendar(harness: Harness) -> None:
    rejected = async_capture_events(harness.hass, EVENT_REQUEST_REJECTED)
    await ask(harness)
    edit_status(harness, "nee", "\nreden: al volgeboekt")
    await harness.tick(timedelta(seconds=61))
    assert [e for e in harness.calendar.events if e.summary == "An Peeters (website)"] == []
    assert rejected[0].data["reden"] == "al volgeboekt"
    status, _body = await ask(harness, email="ander@example.be")
    assert status == 201


@SITE
async def test_owner_card_overview(harness: Harness, hass_ws_client: Any) -> None:
    await ask(harness)
    await harness.tick(timedelta(seconds=61))
    ws = await hass_ws_client(harness.hass)
    await ws.send_json({"id": 1, "type": "gastpagina/overzicht"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    (request,) = msg["result"]["aanvragen"]
    assert request["naam"] == "An Peeters"
    assert request["email"] == "an@example.be"
    assert request["nachten"] == 3
    assert request["bericht"] == "Hallo!\ncode: GEHACKT-1234-CODE"
    assert request["vervalt"]
    assert msg["result"]["verblijven"]  # the booking from the fixture

    await harness.hass.services.async_call(
        DOMAIN, "bevestig", {"booking": request["uid"]}, blocking=True
    )
    await ws.send_json({"id": 2, "type": "gastpagina/overzicht"})
    msg = await ws.receive_json()
    assert msg["result"]["aanvragen"] == []
    assert "An Peeters" in [s["naam"] for s in msg["result"]["verblijven"]]

    resp = await harness.client.get("/gastpagina_static/gastpagina-card.js")
    assert resp.status == 200
    assert "gastpagina/overzicht" in await resp.text()


@SITE
async def test_owner_card_needs_admin(
    harness: Harness, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    ws = await hass_ws_client(harness.hass, hass_read_only_access_token)
    await ws.send_json({"id": 1, "type": "gastpagina/overzicht"})
    msg = await ws.receive_json()
    assert not msg["success"]
    assert msg["error"]["code"] == "unauthorized"


@SITE
async def test_option_expires(harness: Harness) -> None:
    expired = async_capture_events(harness.hass, EVENT_REQUEST_EXPIRED)
    await ask(harness)
    await harness.tick(timedelta(hours=47))
    assert len(options(harness)) == 1
    await harness.tick(timedelta(hours=1, minutes=1))
    assert options(harness) == []
    assert len(expired) == 1


@SITE
@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"aankomst": "2026-11-05", "vertrek": "2026-11-08"}, "bezet"),
        ({"aankomst": "2027-01-08", "vertrek": "2027-01-09"}, "te_kort"),
        ({"personen": 5}, "personen"),
        ({"aankomst": "2026-11-03", "vertrek": "2026-11-06"}, "verleden"),
        ({"aankomst": "2026-11-04", "vertrek": "2026-11-06"}, "te_laat"),
        ({"aankomst": "2029-01-08", "vertrek": "2029-01-11"}, "te_ver"),
    ],
)
async def test_request_rules(harness: Harness, changes: dict[str, Any], error: str) -> None:
    status, body = await ask(harness, **changes)
    assert body["error"] == error, body
    assert status in (400, 409)
    assert options(harness) == []


@SITE
async def test_invalid_email(harness: Harness) -> None:
    status, body = await ask(harness, email="geen-mail")
    assert (status, body["veld"]) == (400, "email")


# --- 46. overlap between an import and an option ------------------------------------------------


@SITE
@FEEDS
async def test_double_booking(harness: Harness, aioclient_mock: AiohttpClientMocker) -> None:
    await ask(harness)
    serve(aioclient_mock, feed(vevent("x@airbnb.com", "20270109", "20270112", desc=AIRBNB_DESC)))
    await sync(harness)
    assert "double_booking" in issue_keys(harness)
    assert len(options(harness)) == 1
    assert len(by_source(harness, "airbnb")) == 1


# --- 47. honeypot and rate limit ---------------------------------------------------------------


@SITE
async def test_honeypot(harness: Harness) -> None:
    status, _body = await ask(harness, website="http://spam.example")
    assert status == 201
    assert options(harness) == []


@SITE
async def test_rate_limit(harness: Harness) -> None:
    statuses = [
        (
            await ask(
                harness,
                email=f"g{i}@example.be",
                aankomst=f"2027-02-{10 + 3 * i:02d}",
                vertrek=f"2027-02-{12 + 3 * i:02d}",
            )
        )[0]
        for i in range(4)
    ]
    assert statuses[:1] == [201]
    assert 429 in statuses
    assert len(options(harness)) <= 3


@SITE
async def test_one_open_request_per_email(harness: Harness) -> None:
    await ask(harness)
    status, body = await ask(harness, aankomst="2027-02-08", vertrek="2027-02-11")
    assert (status, body["error"]) == (429, "te_veel_aanvragen")


# --- 49. personal data goes 30 days after departure -------------------------------------------


@SITE
async def test_personal_data_cleanup(harness: Harness) -> None:
    await ask(harness)
    await harness.hass.services.async_call(
        DOMAIN, "bevestig", {"booking": "An Peeters (website)"}, blocking=True
    )
    await harness.move_to(datetime(2027, 2, 12, 12, 0, tzinfo=TZ))
    await harness.tick(timedelta(hours=1, minutes=1))
    (booking,) = [
        e for e in harness.calendar.events if md.read(e.description).get("bron") == "website"
    ]
    meta = md.read(booking.description)
    assert booking.summary == "Boeking (website)"
    assert "email" not in meta
    assert "telefoon" not in meta
    assert meta["personen"] == "2"


# --- 50. the website files ---------------------------------------------------------------------


async def test_site_files(harness: Harness, tmp_path: Any) -> None:
    site = tmp_path / SITE_DIR
    site.mkdir()
    (site / "index.html").write_text("<h1>Zin in het zeetje</h1>")
    (tmp_path / "geheim.txt").write_text("nee")
    resp = await harness.client.get("/verhuur", allow_redirects=False)
    assert resp.status == 302
    resp = await harness.client.get("/verhuur/")
    assert resp.status == 200
    assert "Content-Security-Policy" in resp.headers
    assert "zeetje" in await resp.text()
    for path in ("/verhuur/../geheim.txt", "/verhuur/%2e%2e/geheim.txt", "/verhuur/nope.html"):
        assert (await harness.client.get(path)).status == 404
    # Files the owner did not override come with the integration.
    resp = await harness.client.get("/verhuur/privacy.html")
    assert resp.status == 200
    assert "Privacy." in await resp.text()
    css = await harness.client.get("/verhuur/css/site.css")
    assert css.status == 200
    assert css.headers["Cache-Control"] == "no-cache"  # an update shows at once


# --- 51. the importer leaves manual events alone -----------------------------------------------


@FEEDS
async def test_manual_events_untouched(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    harness.calendar.add(
        uid="fb-1",
        summary="Familie Maes",
        start=datetime(2027, 3, 1, 16, 0, tzinfo=TZ),
        end=datetime(2027, 3, 4, 10, 0, tzinfo=TZ),
        description="bron: facebook\nextern: abc@airbnb.com",
    )
    before = harness.calendar.get("fb-1")
    serve(aioclient_mock, feed())
    await sync(harness)
    assert harness.calendar.get("fb-1") == before


@FEEDS
async def test_diagnostics_hide_feed_links(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    from custom_components.gastpagina.diagnostics import async_get_config_entry_diagnostics

    serve(aioclient_mock, feed(STAY))
    await sync(harness)
    text = str(await async_get_config_entry_diagnostics(harness.hass, harness.entry))
    assert "geheim" not in text
    assert "4821" not in text
    for token in (await links(harness)).values():
        assert token.rsplit("/", 2)[-2] not in text


# --- weekend surcharge: Friday and Saturday nights, seasons override it -------------------------


def test_weekend_surcharge() -> None:
    config, problems = parse_rental(
        {
            "prijzen": {
                "standaard": 105,
                "weekendtoeslag_pct": 12,
                "seizoenen": [{"van": "12-19", "tot": "01-03", "per_nacht": 130}],
            }
        }
    )
    assert problems == []
    assert config.night_price(date(2026, 11, 19)) == 105  # Thursday
    assert config.night_price(date(2026, 11, 20)) == 118  # Friday: 117.60 rounded
    assert config.night_price(date(2026, 11, 21)) == 118  # Saturday
    assert config.night_price(date(2026, 11, 22)) == 105  # Sunday
    assert config.night_price(date(2026, 12, 25)) == 130  # Friday in a season


def test_weekend_surcharge_invalid() -> None:
    config, problems = parse_rental({"prijzen": {"standaard": 105, "weekendtoeslag_pct": 500}})
    assert not config.enabled
    assert [p.issue_id for p in problems] == ["rental_invalid"]


def test_websites_must_be_https_origins() -> None:
    config, problems = parse_rental({"websites": ["https://hetzeemonster.be/"]})
    assert problems == []
    assert config.origins == frozenset({"https://hetzeemonster.be"})
    for bad in (
        "http://hetzeemonster.be",
        "https://hetzeemonster.be/verhuur",
        "*",
        "hetzeemonster.be",
    ):
        config, problems = parse_rental({"websites": [bad]})
        assert [p.issue_id for p in problems] == ["rental_invalid"], bad


# --- extra guests and the weekly discount ---------------------------------------------------------

EXTRAS_YAML = """
verhuur:
  prijzen:
    standaard: 100
    extra_gast_pn: 6
    weekkorting_pct: 10
    schoonmaak: 50
"""


@pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + EXTRAS_YAML])
async def test_price_extra_guests_and_week_discount(harness: Harness) -> None:
    resp = await harness.client.get(
        "/api/gastpagina/prijs?aankomst=2027-01-04&vertrek=2027-01-06&personen=3"
    )
    body = await resp.json()
    assert (body["logies"], body["extra_gasten"], body["weekkorting"]) == (200, 12, 0)
    assert body["totaal"] == 262  # two nights: no weekly discount
    resp = await harness.client.get(
        "/api/gastpagina/prijs?aankomst=2027-01-04&vertrek=2027-01-11&personen=4"
    )
    body = await resp.json()
    assert (body["logies"], body["extra_gasten"], body["weekkorting"]) == (700, 84, 78.4)
    assert body["totaal"] == 755.6  # 10% off the nights and the extra guests, not the cleaning


# --- 2027: arrival days per season, dated seasons, a non-refundable rate ------------------------

SUMMER_YAML = """
verhuur:
  min_nachten: 2
  max_personen: 4
  termijn_uren: 24
  prijzen:
    standaard: 90
    seizoenen:
      - { van: "2027-07-10", tot: "2027-08-15", per_nacht: 150, min_nachten: 7,
          aankomstdagen: [za], vertrekdagen: [za] }
    schoonmaak: 154
    niet_annuleerbaar: { korting_pct: 7, vroegboek: { korting_pct: 10, tot: "2027-02-15" } }
"""
SUMMER = pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + SUMMER_YAML])


async def quote(harness: Harness, arrival: str, departure: str) -> tuple[int, dict[str, Any]]:
    resp = await harness.client.get(
        f"/api/gastpagina/prijs?aankomst={arrival}&vertrek={departure}&personen=2"
    )
    return resp.status, await resp.json()


@SUMMER
async def test_saturday_to_saturday_in_summer(harness: Harness) -> None:
    status, body = await quote(harness, "2027-07-16", "2027-07-23")  # Friday
    assert (status, body) == (400, {"error": "aankomstdag", "aankomstdagen": ["za"]})
    status, body = await quote(harness, "2027-07-17", "2027-07-24")  # Saturday
    assert status == 200, body
    assert body["logies"] == 7 * 150
    status, body = await quote(harness, "2027-07-17", "2027-07-25")  # leaves on a Sunday
    assert (status, body) == (400, {"error": "vertrekdag", "vertrekdagen": ["za"]})
    # Outside the season any day will do (no global arrival days).
    status, body = await quote(harness, "2027-06-04", "2027-06-06")  # Friday
    assert status == 200, body
    # The form learns the rules; requests get the same answer.
    rules = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    assert rules["seizoenen"] == [
        {
            "van": "2027-07-10",
            "tot": "2027-08-15",
            "min_nachten": 7,
            "aankomstdagen": ["za"],
            "vertrekdagen": ["za"],
            "kort_vanaf_dagen": None,
            "kort": None,
        }
    ]
    assert rules["tarieven"] == ["flexibel", "niet_annuleerbaar"]
    status, body = await ask(harness, aankomst="2027-07-16", vertrek="2027-07-23")
    assert (status, body["error"]) == (400, "aankomstdag")


@SITE
async def test_availability_calendar_per_day(harness: Harness) -> None:
    body = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    days = body["dagen"]
    assert body["van"] == "2026-11-04"
    assert days["nacht_vrij"][:5] == "00011"  # 4-6 Nov busy
    assert days["aankomst"][:4] == ["bezet", "bezet", "bezet", ""]
    assert len(days["aankomst"]) == len(days["nacht_vrij"]) == len(days["regel"])
    assert body["regels"][days["regel"][3]] == {
        "min_nachten": 2,
        "aankomstdagen": None,
        "vertrekdagen": None,
    }


@SUMMER
async def test_availability_calendar_knows_the_season(harness: Harness) -> None:
    await harness.client.post(
        "/api/gastpagina/aanvraag",
        json={**REQUEST, "aankomst": "2027-07-24", "vertrek": "2027-07-31"},
    )
    body = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    days, first = body["dagen"], date.fromisoformat(body["van"])

    def day(iso: str) -> tuple[str, str, dict[str, Any]]:
        i = (date.fromisoformat(iso) - first).days
        return days["nacht_vrij"][i], days["aankomst"][i], body["regels"][days["regel"][i]]

    week = {"min_nachten": 7, "aankomstdagen": ["za"], "vertrekdagen": ["za"]}
    assert day("2027-07-17") == ("1", "", week)  # Saturday
    assert day("2027-07-19") == ("1", "aankomstdag", week)  # Monday
    assert day("2027-07-24")[:2] == ("0", "bezet")  # the option blocks its nights
    # The day before the season: two nights, any weekday.
    assert day("2027-07-09")[1:] == (
        "",
        {"min_nachten": 2, "aankomstdagen": None, "vertrekdagen": None},
    )
    assert day("2027-07-31")[1] == ""  # right after the option, a free week follows


@SITE
async def test_availability_calendar_lead_time_and_gaps(harness: Harness) -> None:
    await harness.client.post(
        "/api/gastpagina/aanvraag",
        json={**REQUEST, "aankomst": "2026-11-09", "vertrek": "2026-11-12"},
    )
    body = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    aankomst = body["dagen"]["aankomst"]
    assert aankomst[3:8] == ["", "te_kort", "bezet", "bezet", "bezet"]  # 8th: one night left


OWN_SALE_YAML = (
    RENTAL_YAML
    + """
  eigen_verkoop:
    - { van: "2027-03-01", tot: "2027-03-31" }
"""
)


@pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + OWN_SALE_YAML])
async def test_own_sale_ignores_platform_blocks(harness: Harness) -> None:
    def add(uid: str, first: int, last: int, desc: str, month: int = 3) -> None:
        harness.calendar.add(
            uid=uid,
            summary=uid,
            start=datetime(2027, month, first, 16, 0, tzinfo=TZ),
            end=datetime(2027, month, last, 11, 0, tzinfo=TZ),
            description=desc,
            code=None,
        )

    block = "bron: airbnb\nsoort: blokkade\ncode: geen"
    add("airbnb dicht", 1, 28, block, month=2)  # a block from February into April
    harness.calendar.add(
        uid="airbnb lang",
        summary="Airbnb - geblokkeerd",
        start=datetime(2027, 2, 20, 16, 0, tzinfo=TZ),
        end=datetime(2027, 4, 10, 11, 0, tzinfo=TZ),
        description=block,
        code=None,
    )
    add("Airbnb - 1234", 12, 14, "bron: airbnb\ncode: ZAND-1234-DEUR")  # a real guest
    add("Niet boekbaar", 20, 22, "Geblokkeerd door de eigenaar.\ncode: geen")
    body = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    bezet = [r for r in body["bezet"] if r[0] >= "2027-02"]
    assert bezet == [
        ["2027-02-01", "2027-03-01"],  # before the period the block counts
        ["2027-03-12", "2027-03-14"],
        ["2027-03-20", "2027-03-22"],
        ["2027-04-01", "2027-04-10"],
    ]
    status, _ = await ask(harness, aankomst="2027-03-05", vertrek="2027-03-08")
    assert status == 201
    status, body = await ask(
        harness, aankomst="2027-03-30", vertrek="2027-04-02", email="b@example.be"
    )
    assert (status, body["error"]) == (409, "bezet")


def test_own_sale_period_checked() -> None:
    config, problems = parse_rental({"eigen_verkoop": [{"van": "2027-03-01", "tot": "2027-11-12"}]})
    assert problems == []
    assert config.own_sale == ((date(2027, 3, 1), date(2027, 11, 12)),)
    _, problems = parse_rental({"eigen_verkoop": [{"van": "2027-11-12", "tot": "2027-03-01"}]})
    assert [p.issue_id for p in problems] == ["rental_invalid"]


def test_season_with_year_only_that_year() -> None:
    config, problems = parse_rental(yaml_rental(SUMMER_YAML))
    assert problems == []
    assert config.night_price(date(2027, 7, 20)) == 150
    assert config.min_nights_for(date(2027, 7, 17)) == 7
    assert config.night_price(date(2028, 7, 20)) == 90  # a year later: standard price
    assert config.min_nights_for(date(2028, 7, 15)) == 2
    assert config.arrival_days_for(date(2028, 7, 14)) is None


def test_first_matching_season_counts() -> None:
    config, problems = parse_rental(
        {
            "prijzen": {
                "standaard": 90,
                "seizoenen": [
                    {"van": "2027-12-20", "tot": "2027-12-31", "per_nacht": 120},
                    {"van": "12-01", "tot": "01-05", "per_nacht": 75},
                ],
            }
        }
    )
    assert problems == []
    assert config.night_price(date(2027, 12, 24)) == 120
    assert config.night_price(date(2028, 12, 24)) == 75  # the dated one is gone by then
    assert config.night_price(date(2027, 12, 5)) == 75


@pytest.mark.parametrize(
    "season",
    [
        {"van": "2027-07-01", "tot": "08-31"},  # mixed
        {"van": "2027-08-31", "tot": "2027-07-01"},  # backwards
        {"van": "2027-02-30", "tot": "2027-03-05"},
        {"van": "07-01", "tot": "08-31", "aankomstdagen": ["zaterdag"]},
        {"van": "07-01", "tot": "08-31", "aankomstdagen": []},
    ],
)
def test_invalid_seasons(season: dict[str, Any]) -> None:
    config, problems = parse_rental({"prijzen": {"standaard": 90, "seizoenen": [season]}})
    assert not config.enabled
    assert [p.issue_id for p in problems] == ["rental_invalid"]


NON_REFUNDABLE = {
    "standaard": 100,
    "extra_gast_pn": 6,
    "schoonmaak": 50,
    "toeristenbelasting_pp_pn": 2,
    "niet_annuleerbaar": {"korting_pct": 7, "vroegboek": {"korting_pct": 10, "tot": "2027-02-15"}},
}


@pytest.mark.parametrize(
    ("today", "pct", "early", "total"),
    [
        # 2 nights (200) + 1 extra guest (12) = 212 discounted; cleaning (50) and
        # tax (3 x 2 x 2 = 12) always in full.
        (date(2027, 2, 15), 10, True, 274 - 21.2),  # the last early day still counts
        (date(2027, 2, 16), 7, False, 274 - 14.84),
    ],
)
def test_non_refundable(today: date, pct: float, early: bool, total: float) -> None:
    config, problems = parse_rental({"prijzen": NON_REFUNDABLE})
    assert problems == []
    price = config.quote(date(2027, 5, 3), date(2027, 5, 5), 3, today)
    assert price["totaal"] == 274
    assert "volledig_vooraf" not in price
    rates = price["tarieven"]
    assert rates["flexibel"] == {"totaal": 274, "voorschot_pct": 30}
    assert rates["niet_annuleerbaar"]["korting_pct"] == pct
    assert rates["niet_annuleerbaar"]["vroegboek"] is early
    assert rates["niet_annuleerbaar"]["totaal"] == round(total, 2)


@pytest.mark.parametrize(
    ("today", "choice"), [(date(2027, 3, 22), True), (date(2027, 3, 23), False)]
)
def test_one_rate_within_six_weeks(today: date, choice: bool) -> None:
    """From 6 weeks before arrival everything is due at once: no choice, no discount."""
    config, _ = parse_rental({"prijzen": NON_REFUNDABLE})
    price = config.quote(date(2027, 5, 3), date(2027, 5, 5), 3, today)
    assert price["totaal"] == 274
    assert ("tarieven" in price) is choice
    assert price.get("volledig_vooraf", False) is not choice


def test_non_refundable_without_early_booking() -> None:
    prices = {**NON_REFUNDABLE, "niet_annuleerbaar": {"korting_pct": 7}}
    config, _ = parse_rental({"prijzen": prices})
    rate = config.quote(date(2027, 3, 1), date(2027, 3, 3), 3, date(2027, 1, 1))["tarieven"]
    assert rate["niet_annuleerbaar"]["korting_pct"] == 7
    assert rate["niet_annuleerbaar"]["vroegboek"] is False
    assert rate["niet_annuleerbaar"]["totaal"] == 259.16


def test_cleaning_never_discounted() -> None:
    """The cleaning is charged in full at every rate, so it can be outsourced."""
    prices = {**NON_REFUNDABLE, "extra_gast_pn": 0, "toeristenbelasting_pp_pn": 0}
    config, _ = parse_rental({"prijzen": prices})
    rates = config.quote(date(2027, 5, 3), date(2027, 5, 5), 2, date(2027, 1, 1))["tarieven"]
    assert rates["niet_annuleerbaar"]["korting"] == 20  # 10 % of the nights only
    assert rates["niet_annuleerbaar"]["totaal"] == 200 - 20 + 50


PROMO = {
    "naam": "Airbnb Days",
    "korting_pct": 15,
    "boeken_van": "2027-01-11",
    "boeken_tot": "2027-01-24",
    "verblijf": [
        {"van": "2027-05-18", "tot": "2027-06-30", "nachten": ["zo", "ma", "di", "wo", "do"]},
        {"van": "2027-07-01", "tot": "2027-07-09"},
    ],
}


@pytest.mark.parametrize(
    ("today", "off"),
    [
        (date(2027, 1, 10), 0),  # not yet
        (date(2027, 1, 11), 45),  # first day: Mon-Wed nights of 100, 15 % each
        (date(2027, 1, 24), 45),  # last day still counts
        (date(2027, 1, 25), 0),  # over
    ],
)
def test_promotion_booking_window(today: date, off: float) -> None:
    config, problems = parse_rental({"prijzen": {**NON_REFUNDABLE, "acties": [PROMO]}})
    assert problems == []
    price = config.quote(date(2027, 5, 24), date(2027, 5, 27), 2, today)
    assert price.get("actiekorting", 0) == off
    assert price.get("actie") == ("Airbnb Days" if off else None)
    assert price["totaal"] == 300 - off + 50 + 12


def test_promotion_only_on_its_nights() -> None:
    """Midweek nights only: Friday and Saturday nights keep their price; the rest on top."""
    prices = {**NON_REFUNDABLE, "extra_gast_pn": 0, "toeristenbelasting_pp_pn": 0}
    config, _ = parse_rental({"prijzen": {**prices, "acties": [PROMO]}})
    today = date(2027, 1, 15)
    # Thu 2027-06-03 to Mon 06-07: nights Thu, Fri, Sat, Sun -> Thu and Sun discounted.
    price = config.quote(date(2027, 6, 3), date(2027, 6, 7), 2, today)
    assert price["actiekorting"] == 30
    assert price["totaal"] == 400 - 30 + 50
    # The non-refundable discount comes on top of what is left of the nights.
    nr = price["tarieven"]["niet_annuleerbaar"]
    assert nr["korting"] == 37  # 10 % of 370
    assert nr["totaal"] == 400 - 30 - 37 + 50
    # 1-9 July: every night, weekend included; 10 July is outside.
    price = config.quote(date(2027, 7, 8), date(2027, 7, 11), 2, today)
    assert price["actiekorting"] == 30


def test_promotion_only_when_paid_in_full() -> None:
    """The flexible rate keeps its price; non-refundable gets the promotion, then its own %."""
    prices = {**NON_REFUNDABLE, "extra_gast_pn": 0, "toeristenbelasting_pp_pn": 0}
    promo = {**PROMO, "enkel_volledig_betaald": True}
    config, problems = parse_rental({"prijzen": {**prices, "acties": [promo]}})
    assert problems == []
    # Sun 2027-06-06 to Wed 06-09: three midweek nights of 100, booked in the window.
    price = config.quote(date(2027, 6, 6), date(2027, 6, 9), 2, date(2027, 1, 15))
    assert "actiekorting" not in price
    assert price["totaal"] == 300 + 50
    nr = price["tarieven"]["niet_annuleerbaar"]
    assert nr["actiekorting"] == 45
    assert nr["actie"] == "Airbnb Days"
    assert nr["korting"] == 25.5  # 10 % of 255
    assert nr["totaal"] == 300 - 45 - 25.5 + 50
    # Within 6 weeks everything is paid at once: the promotion counts.
    config, _ = parse_rental(
        {"prijzen": {**prices, "acties": [{**promo, "boeken_tot": "2027-06-01"}]}}
    )
    price = config.quote(date(2027, 6, 6), date(2027, 6, 9), 2, date(2027, 6, 1))
    assert price["volledig_vooraf"] is True
    assert price["actiekorting"] == 45
    assert price["totaal"] == 300 - 45 + 50


@pytest.mark.parametrize(
    "promo",
    [
        {**PROMO, "verblijf": []},
        {**PROMO, "korting_pct": 0},
        {**PROMO, "boeken_van": "2027-01-25"},
        {**PROMO, "verblijf": [{"van": "2027-06-30", "tot": "2027-06-01"}]},
        {**PROMO, "verblijf": [{"van": "06-01", "tot": "06-30"}]},
    ],
)
def test_promotion_invalid(promo: dict[str, Any]) -> None:
    config, problems = parse_rental({"prijzen": {"standaard": 90, "acties": [promo]}})
    assert not config.enabled
    assert [p.issue_id for p in problems] == ["rental_invalid"]


@pytest.mark.parametrize(("raw", "shown"), [(None, True), (True, True), (False, False)])
def test_show_breakdown_setting(raw: bool | None, shown: bool) -> None:
    data: dict[str, Any] = {"prijzen": {"standaard": 90}}
    if raw is not None:
        data["toon_opsplitsing"] = raw
    config, problems = parse_rental(data)
    assert problems == []
    assert config.show_breakdown is shown


def test_old_config_same_prices() -> None:
    old = {"standaard": 100, "extra_gast_pn": 6, "weekkorting_pct": 10, "schoonmaak": 50}
    old_config, problems = parse_rental({"prijzen": old})
    assert problems == []
    new_config, _ = parse_rental({"prijzen": {**old, "niet_annuleerbaar": {"korting_pct": 7}}})
    for arrival, departure, guests in (
        (date(2027, 1, 4), date(2027, 1, 6), 3),
        (date(2027, 1, 4), date(2027, 1, 11), 4),
    ):
        before = old_config.quote(arrival, departure, guests, date(2026, 11, 4))
        after = new_config.quote(arrival, departure, guests, date(2026, 11, 4))
        assert "tarieven" not in before
        assert {k: v for k, v in after.items() if k != "tarieven"} == before
        assert after["tarieven"]["flexibel"]["totaal"] == before["totaal"]


RATES_YAML = """\
    niet_annuleerbaar: { korting_pct: 7, vroegboek: { korting_pct: 10, tot: "2027-02-15" } }
"""


@pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + RENTAL_YAML + RATES_YAML])
async def test_request_keeps_the_chosen_rate(harness: Harness) -> None:
    requests = async_capture_events(harness.hass, EVENT_REQUEST)
    status, body = await ask(harness, tarief="niet_annuleerbaar")
    assert status == 201, body
    # 330 nights + 60 cleaning, 10% off (booked before 15 February), + 18 tax.
    assert (body["tarief"], body["bedrag"]) == ("niet_annuleerbaar", 375)
    (option,) = options(harness)
    meta = md.read(option.description)
    assert (meta["tarief"], meta["bedrag"]) == ("niet_annuleerbaar", "375.00")
    assert requests[0].data["prijs"] == 375
    confirmed = async_capture_events(harness.hass, EVENT_REQUEST_CONFIRMED)
    await harness.hass.services.async_call(
        DOMAIN, "bevestig", {"booking": "An Peeters (website)"}, blocking=True
    )
    assert confirmed[0].data["tarief"] == "niet_annuleerbaar"


@SITE
async def test_request_rate_defaults_to_flexible(harness: Harness) -> None:
    status, body = await ask(harness, tarief="niet_annuleerbaar")
    assert (status, body["error"]) == (400, "tarief")  # not offered in this config
    status, body = await ask(harness)
    assert (status, body["tarief"], body["bedrag"]) == (201, "flexibel", 408)
    (option,) = options(harness)
    assert md.read(option.description)["bedrag"] == "408.00"


STAGED = {
    "standaard": 90,
    "seizoenen": [
        {
            "van": "2027-07-10",
            "tot": "2027-08-15",
            "per_nacht": 150,
            "min_nachten": 7,
            "aankomstdagen": ["za"],
            "vertrekdagen": ["za"],
            "kort_vanaf_dagen": 14,
            "kort": {"min_nachten": 3, "aankomstdagen": ["ma", "vr", "za"]},
        }
    ],
}


@pytest.mark.parametrize(
    ("today", "short"),
    [
        (date(2027, 7, 1), False),  # 15 days before: full weeks only
        (date(2027, 7, 2), True),  # 14 days before: short stays too
        (date(2027, 7, 16), True),
    ],
)
def test_staged_release(today: date, short: bool) -> None:
    config, problems = parse_rental({"vertrekdagen": ["ma", "vr", "za"], "prijzen": STAGED})
    assert problems == []
    friday = date(2027, 7, 16)
    assert config.min_nights_for(friday, today) == (3 if short else 7)
    assert config.arrival_days_for(friday, today) == (
        frozenset({0, 4, 5}) if short else frozenset({5})
    )
    # kort without vertrekdagen: the global setting, not the season's Saturday.
    assert config.departure_days_for(friday, today) == (
        frozenset({0, 4, 5}) if short else frozenset({5})
    )
    # Without a booking date (old callers) the season's own rules hold.
    assert config.min_nights_for(friday) == 7


@pytest.mark.parametrize(
    "devices_yaml",
    [DEVICES_YAML + "verhuur:\n  vertrekdagen: [ma, vr, za]\n  prijzen: " + json.dumps(STAGED)],
)
async def test_staged_release_on_the_website(harness: Harness) -> None:
    status, body = await quote(harness, "2027-07-16", "2027-07-19")  # Friday to Monday
    assert (status, body["error"]) == (400, "te_kort")  # in November: full weeks only
    await harness.move_to(datetime(2027, 7, 3, 12, 0, tzinfo=TZ))
    status, body = await quote(harness, "2027-07-16", "2027-07-19")
    assert status == 200, body
    assert body["logies"] == 3 * 150
    status, body = await quote(harness, "2027-07-13", "2027-07-16")  # Tuesday
    assert body == {"error": "aankomstdag", "aankomstdagen": ["ma", "vr", "za"]}
    status, body = await quote(harness, "2027-07-23", "2027-07-26")  # 20 days: not yet
    assert body["error"] == "te_kort"
    rules = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    assert rules["seizoenen"][0]["kort_vanaf_dagen"] == 14
    assert rules["seizoenen"][0]["kort"]["min_nachten"] == 3


def test_short_needs_its_window() -> None:
    season = {"van": "07-01", "tot": "08-31", "kort": {"min_nachten": 3}}
    config, problems = parse_rental({"prijzen": {"standaard": 90, "seizoenen": [season]}})
    assert not config.enabled
    assert [p.issue_id for p in problems] == ["rental_invalid"]


def test_example_config_is_valid() -> None:
    text = (Path(__file__).parent.parent / "config" / "gastpagina.yaml").read_text()
    config, problems = parse_rental(yaml_rental(text))
    assert problems == []
    assert config.non_refundable is not None
    assert config.arrival_days_for(date(2027, 7, 3)) == frozenset({5})  # Saturday
    assert config.night_price(date(2027, 7, 20)) == 150
    assert config.night_price(date(2027, 11, 20)) == 75
    assert config.night_price(date(2028, 11, 20)) == 75  # 11-08..12-18: every year
    assert config.night_price(date(2028, 7, 20)) == 90
    # Easter weekend: Friday arrival for 3 nights; the holiday after it: Saturday to Saturday,
    # short stays from 21 days before.
    easter = date(2027, 3, 26)
    assert config.min_nights_for(easter, date(2027, 1, 10)) == 3
    assert config.arrival_days_for(easter, date(2027, 1, 10)) is None
    monday = date(2027, 3, 29)
    assert config.arrival_days_for(monday, date(2027, 1, 10)) == frozenset({5})
    assert config.arrival_days_for(monday, date(2027, 3, 8)) == frozenset({0, 4, 5})
    assert config.min_nights_for(date(2027, 7, 20), date(2027, 7, 6)) == 3  # high summer: 14 days
    assert config.min_nights_for(date(2027, 7, 20), date(2027, 7, 5)) == 7


def yaml_rental(text: str) -> Any:
    return yaml.safe_load(text)["verhuur"]


def test_site_assets_carry_the_version() -> None:
    """Cloudflare lets browsers keep css/js for hours: a new version needs a new url."""
    root = Path(__file__).parent.parent / "custom_components" / "gastpagina"
    version = json.loads((root / "manifest.json").read_text())["version"]
    for page in (root / "site").glob("*.html"):
        refs = re.findall(r'(?:href|src)="((?:css|js)/site\.(?:css|js)[^"]*)"', page.read_text())
        assert refs, page.name
        assert all(ref.endswith(f"?v={version}") for ref in refs), (page.name, refs)


@pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + RENTAL_YAML + RATES_YAML])
async def test_request_within_six_weeks_is_flexible(harness: Harness) -> None:
    """A late guest who still sends the discounted rate gets the one rate there is."""
    status, body = await ask(
        harness, tarief="niet_annuleerbaar", aankomst="2026-12-02", vertrek="2026-12-05"
    )
    assert status == 201, body
    assert body["tarief"] == "flexibel"
    assert body["bedrag"] == body["prijs"]["totaal"]


@pytest.mark.parametrize(
    ("raw", "email", "ok"),
    [
        (None, None, True),
        (" jeroen@hetzeemonster.be ", "jeroen@hetzeemonster.be", True),
        ("geen-adres", None, False),
    ],
)
def test_contact_email_setting(raw: str | None, email: str | None, ok: bool) -> None:
    data: dict[str, Any] = {"prijzen": {"standaard": 90}}
    if raw is not None:
        data["contact_email"] = raw
    config, problems = parse_rental(data)
    assert (problems == []) is ok
    assert config.contact_email == email


@pytest.mark.parametrize(
    ("raw", "number", "ok"),
    [
        (None, None, True),
        ("+32 451 06 50 27", "32451065027", True),
        ("0032451065027", "32451065027", True),
        ("0451065027", None, False),
        ("+32 abc", None, False),
    ],
)
def test_contact_whatsapp_setting(raw: str | None, number: str | None, ok: bool) -> None:
    data: dict[str, Any] = {"prijzen": {"standaard": 90}}
    if raw is not None:
        data["contact_whatsapp"] = raw
    config, problems = parse_rental(data)
    assert (problems == []) is ok
    assert config.contact_whatsapp == number


@pytest.mark.parametrize(
    "devices_yaml",
    [DEVICES_YAML + RENTAL_YAML + '  contact_whatsapp: "+32 451 06 50 27"\n'],
)
async def test_availability_gives_the_whatsapp_number(harness: Harness) -> None:
    body = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    assert body["contact_whatsapp"] == "32451065027"
    page = await (await harness.client.get("/verhuur/")).text()
    assert page.count("data-whatsapp") == 2  # under the form and in the footer


@pytest.mark.parametrize(
    "devices_yaml", [DEVICES_YAML + RENTAL_YAML + "  contact_email: jeroen@hetzeemonster.be\n"]
)
async def test_availability_gives_the_contact_email(harness: Harness) -> None:
    body = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    assert body["contact_email"] == "jeroen@hetzeemonster.be"
    page = await (await harness.client.get("/verhuur/")).text()
    assert page.count("data-email") == 2  # under the form and in the footer


@SITE
async def test_cot_request_reaches_calendar_events_and_card(
    harness: Harness, hass_ws_client: Any
) -> None:
    requested = async_capture_events(harness.hass, EVENT_REQUEST)
    confirmed = async_capture_events(harness.hass, EVENT_REQUEST_CONFIRMED)
    status, _body = await ask(harness, babybedje=True)
    assert status == 201
    (event,) = options(harness)
    assert md.read(event.description)[md.COT] == "ja"
    assert requested[0].data["babybedje"] is True

    await harness.tick(timedelta(seconds=61))
    ws = await hass_ws_client(harness.hass)
    await ws.send_json({"id": 1, "type": "gastpagina/overzicht"})
    (request,) = (await ws.receive_json())["result"]["aanvragen"]
    assert request["babybedje"] is True

    await harness.hass.services.async_call(
        DOMAIN, "bevestig", {"booking": request["uid"]}, blocking=True
    )
    assert confirmed[0].data["babybedje"] is True
    await ws.send_json({"id": 2, "type": "gastpagina/overzicht"})
    stays = (await ws.receive_json())["result"]["verblijven"]
    assert [s["babybedje"] for s in stays if s["naam"] == "An Peeters"] == [True]


@SITE
async def test_no_cot_by_default(harness: Harness) -> None:
    requested = async_capture_events(harness.hass, EVENT_REQUEST)
    status, _body = await ask(harness)
    assert status == 201
    (event,) = options(harness)
    assert md.COT not in md.read(event.description)
    assert requested[0].data["babybedje"] is False
    status, _body = await ask(harness, email="b@example.be", babybedje="graag")
    assert status == 400
