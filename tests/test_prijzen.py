"""Prices set in Home Assistant: the Prijzen page (websocket) and the options flow."""

from __future__ import annotations

from typing import Any

from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.gastpagina.const import (
    CONF_CALENDAR,
    CONF_HOURS_AFTER,
    CONF_HOURS_BEFORE,
    CONF_MAX_ATTEMPTS,
    CONF_MIN_CODE_LENGTH,
)
from custom_components.gastpagina.prijzen import STORAGE_KEY, merge, plain

from .conftest import DEVICES_YAML, Harness
from .test_hub import RENTAL_YAML

SITE = pytest.mark.parametrize("devices_yaml", [DEVICES_YAML + RENTAL_YAML])
NEW_PRICES: dict[str, Any] = {
    "standaard": 90,
    "schoonmaak": 170,
    "seizoenen": [
        {
            "naam": "Pinksteren",
            "van": "2027-05-14",
            "tot": "2027-05-17",
            "per_nacht": 130,
            "min_nachten": 3,
        },
        {"van": "12-19", "tot": "01-03", "per_nacht": 110, "min_nachten": 3},
    ],
}


async def _ws(harness: Harness, hass_ws_client: Any, msg: dict[str, Any]) -> dict[str, Any]:
    ws = await hass_ws_client(harness.hass)
    await ws.send_json({"id": 1, **msg})
    return await ws.receive_json()


async def _price(harness: Harness, arrival: str, departure: str) -> dict[str, Any]:
    resp = await harness.client.get(
        f"/api/gastpagina/prijs?aankomst={arrival}&vertrek={departure}&personen=2"
    )
    return await resp.json()


@SITE
async def test_page_shows_the_file_prices(harness: Harness, hass_ws_client: Any) -> None:
    reply = await _ws(harness, hass_ws_client, {"type": "gastpagina/prijzen"})
    assert reply["success"]
    assert reply["result"]["bron"] == "bestand"
    assert reply["result"]["prijzen"]["standaard"] == 110
    assert reply["result"]["toon_opsplitsing"] is True


@SITE
async def test_saved_prices_replace_the_file(
    harness: Harness, hass_ws_client: Any, hass_storage: dict[str, Any]
) -> None:
    reply = await _ws(
        harness,
        hass_ws_client,
        {"type": "gastpagina/prijzen/opslaan", "prijzen": NEW_PRICES, "toon_opsplitsing": False},
    )
    assert reply["success"], reply
    assert reply["result"]["bron"] == "ha"
    assert hass_storage[STORAGE_KEY]["data"]["prijzen"]["schoonmaak"] == 170
    # Used at once by the website, and still after gastpagina.reload.
    price = await _price(harness, "2027-05-14", "2027-05-17")
    assert (price["logies"], price["schoonmaak"], price["toeristenbelasting"]) == (390, 170, 0)
    await harness.hass.services.async_call("gastpagina", "reload", blocking=True)
    assert (await _price(harness, "2027-12-27", "2027-12-30"))["logies"] == 330
    avail = await (await harness.client.get("/api/gastpagina/beschikbaarheid")).json()
    assert avail["toon_opsplitsing"] is False
    assert avail["min_nachten"] == 2  # the rest of `verhuur:` still comes from the file


@SITE
async def test_invalid_prices_are_refused(harness: Harness, hass_ws_client: Any) -> None:
    bad = {"standaard": 90, "seizoenen": [{"van": "2027-05-17", "tot": "2027-05-14"}]}
    reply = await _ws(
        harness, hass_ws_client, {"type": "gastpagina/prijzen/opslaan", "prijzen": bad}
    )
    assert not reply["success"]
    assert reply["error"]["code"] == "ongeldig"
    assert "tot ligt vóór van" in reply["error"]["message"]
    assert (await _price(harness, "2027-03-01", "2027-03-03"))["logies"] == 220


@SITE
async def test_clearing_brings_the_file_back(harness: Harness, hass_ws_client: Any) -> None:
    await _ws(
        harness, hass_ws_client, {"type": "gastpagina/prijzen/opslaan", "prijzen": NEW_PRICES}
    )
    assert (await _price(harness, "2027-03-01", "2027-03-03"))["logies"] == 180
    reply = await _ws(harness, hass_ws_client, {"type": "gastpagina/prijzen/wissen"})
    assert reply["result"]["bron"] == "bestand"
    assert (await _price(harness, "2027-03-01", "2027-03-03"))["logies"] == 220


@SITE
async def test_preview_does_not_save(harness: Harness, hass_ws_client: Any) -> None:
    reply = await _ws(
        harness,
        hass_ws_client,
        {
            "type": "gastpagina/prijzen/voorbeeld",
            "prijzen": NEW_PRICES,
            "aankomst": "2027-05-14",
            "vertrek": "2027-05-17",
            "personen": 2,
        },
    )
    assert reply["success"], reply
    assert reply["result"]["totaal"] == 390 + 170
    assert reply["result"]["seizoen"] == "Pinksteren"
    assert reply["result"]["min_nachten"] == 3
    assert (await _price(harness, "2027-05-14", "2027-05-17"))["logies"] == 330


async def test_saved_prices_switch_the_website_on(harness: Harness, hass_ws_client: Any) -> None:
    """Without `verhuur:` in the file the API is off, until prices are saved in HA."""
    assert (await harness.client.get("/api/gastpagina/beschikbaarheid")).status == 404
    reply = await _ws(harness, hass_ws_client, {"type": "gastpagina/prijzen"})
    assert reply["result"]["bron"] == "geen"
    await _ws(
        harness, hass_ws_client, {"type": "gastpagina/prijzen/opslaan", "prijzen": NEW_PRICES}
    )
    assert (await harness.client.get("/api/gastpagina/beschikbaarheid")).status == 200


@SITE
async def test_options_flow_edits_basic_prices(
    harness: Harness, hass_storage: dict[str, Any]
) -> None:
    hass = harness.hass
    result = await hass.config_entries.options.async_init(harness.entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_CALENDAR: "calendar.gasten",
            CONF_HOURS_BEFORE: 24,
            CONF_HOURS_AFTER: 0,
            CONF_MIN_CODE_LENGTH: 10,
            CONF_MAX_ATTEMPTS: 5,
            "prijzen_aanpassen": True,
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "prijzen"
    form = {
        "standaard": 95,
        "weekendtoeslag_pct": 0,
        "schoonmaak": 170,
        "extra_gast_pn": 0,
        "inbegrepen_gasten": 2,
        "weekkorting_pct": 0,
        "toeristenbelasting_pp_pn": 0,
        "niet_annuleerbaar_pct": 7,
        "vroegboek_pct": 10,
        "vroegboek_tot": "2027-02-15",
        "toon_opsplitsing": False,
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "prijzen_aanpassen" not in result["data"]
    await hass.async_block_till_done()
    saved = hass_storage[STORAGE_KEY]["data"]
    assert saved["toon_opsplitsing"] is False
    prices = saved["prijzen"]
    assert (prices["standaard"], prices["schoonmaak"]) == (95, 170)
    assert prices["niet_annuleerbaar"] == {
        "korting_pct": 7,
        "vroegboek": {"korting_pct": 10, "tot": "2027-02-15"},
    }
    assert prices["seizoenen"] == [
        {"van": "07-01", "tot": "08-31", "per_nacht": 150, "min_nachten": 7}
    ]  # the seasons are kept
    assert (await _price(harness, "2027-03-01", "2027-03-03"))["logies"] == 190


@SITE
async def test_options_flow_refuses_bad_prices(harness: Harness) -> None:
    hass = harness.hass
    result = await hass.config_entries.options.async_init(harness.entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_CALENDAR: "calendar.gasten",
            CONF_HOURS_BEFORE: 24,
            CONF_HOURS_AFTER: 0,
            CONF_MIN_CODE_LENGTH: 10,
            CONF_MAX_ATTEMPTS: 5,
            "prijzen_aanpassen": True,
        },
    )
    form = {
        "standaard": 95,
        "weekendtoeslag_pct": 500,  # above the maximum of 200
        "schoonmaak": 170,
        "extra_gast_pn": 0,
        "inbegrepen_gasten": 2,
        "weekkorting_pct": 0,
        "toeristenbelasting_pp_pn": 0,
        "niet_annuleerbaar_pct": 0,
        "vroegboek_pct": 0,
        "toon_opsplitsing": True,
    }
    with pytest.raises(Exception):  # noqa: B017 (the selector refuses it already)
        await hass.config_entries.options.async_configure(result["flow_id"], form)


def test_merge_and_plain() -> None:
    from datetime import date

    assert merge({"min_nachten": 3}, None) == {"min_nachten": 3}
    merged = merge({"min_nachten": 3, "prijzen": {"standaard": 1}}, {"prijzen": {"standaard": 2}})
    assert merged == {"min_nachten": 3, "prijzen": {"standaard": 2}, "toon_opsplitsing": True}
    assert plain({"tot": date(2027, 2, 15), "x": [date(2027, 1, 1)]}) == {
        "tot": "2027-02-15",
        "x": ["2027-01-01"],
    }


@SITE
async def test_calendar_shows_the_night_prices(harness: Harness, hass_ws_client: Any) -> None:
    reply = await _ws(
        harness,
        hass_ws_client,
        {
            "type": "gastpagina/prijzen/kalender",
            "prijzen": NEW_PRICES,
            "van": "2027-05-20",
            "maanden": 1,
        },
    )
    assert reply["success"], reply
    result = reply["result"]
    assert result["seizoenen"] == ["Pinksteren", "12-19 tot 01-03"]
    days = {d["d"]: d for d in result["dagen"]}
    assert len(days) == 31  # from the first of the month
    assert (days["2027-05-15"]["p"], days["2027-05-15"]["s"], days["2027-05-15"]["m"]) == (
        130,
        0,
        3,
    )
    assert (days["2027-05-20"]["p"], days["2027-05-20"]["s"]) == (90, None)
    assert not days["2027-05-20"]["b"]


@SITE
async def test_calendar_marks_taken_nights(harness: Harness, hass_ws_client: Any) -> None:
    reply = await _ws(
        harness,
        hass_ws_client,
        {
            "type": "gastpagina/prijzen/kalender",
            "prijzen": NEW_PRICES,
            "van": "2026-11-01",
            "maanden": 1,
        },
    )
    days = {d["d"]: d for d in reply["result"]["dagen"]}
    assert days["2026-11-04"]["b"]  # the booking in the test calendar
    assert days["2026-11-06"]["b"]
    assert not days["2026-11-07"]["b"]
