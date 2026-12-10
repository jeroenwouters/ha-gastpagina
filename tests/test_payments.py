"""Payments of website bookings: due dates, marking paid, reminders, cancelling."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.exceptions import ServiceValidationError
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events

from custom_components.gastpagina import metadata as md
from custom_components.gastpagina.const import DOMAIN
from custom_components.gastpagina.payments import EVENT_OWNER_CANCELLED, EVENT_PAYMENT_LATE

from .conftest import Harness
from .test_hub import SITE, ask

TITLE = "An Peeters (website)"


async def confirmed(harness: Harness) -> None:
    status, body = await ask(harness)
    assert status == 201, body
    await call(harness, "bevestig")


async def call(harness: Harness, service: str, **data: Any) -> Any:
    result = await harness.hass.services.async_call(
        DOMAIN, service, {"booking": TITLE, **data}, blocking=True, return_response=True
    )
    await harness.hass.async_block_till_done()
    return result


async def overview(harness: Harness, hass_ws_client: Any) -> dict[str, Any]:
    ws = await hass_ws_client(harness.hass)
    await ws.send_json({"id": 1, "type": "gastpagina/overzicht"})
    msg = await ws.receive_json()
    assert msg["success"], msg
    (stay,) = [s for s in msg["result"]["verblijven"] if s["titel"] == TITLE]
    return stay


def booking(harness: Harness) -> Any:
    return next(e for e in harness.calendar.events if e.summary == TITLE)


@SITE
async def test_deposit_then_balance(harness: Harness, hass_ws_client: Any) -> None:
    await confirmed(harness)
    total = float(md.read(booking(harness).description)["bedrag"])
    stay = await overview(harness, hass_ws_client)
    assert stay["annuleerbaar"]
    pay = stay["betaling"]
    assert pay["fase"] == "voorschot"
    assert pay["bedrag"] == f"{total * 0.3:.2f}"
    assert pay["termijn"] == "2026-11-11"  # confirmed 4 November + 7 days
    assert not pay["te_laat"]

    await call(harness, "betaald")
    assert md.read(booking(harness).description)["betaald"] == "voorschot"
    pay = (await overview(harness, hass_ws_client))["betaling"]
    assert pay["fase"] == "saldo"
    assert pay["termijn"] == "2026-11-27"  # 6 weeks before 8 January
    assert pay["betaald_bedrag"] == f"{total * 0.3:.2f}"

    await call(harness, "betaald", deel="volledig")
    pay = (await overview(harness, hass_ws_client))["betaling"]
    assert pay["fase"] is None
    assert pay["betaald_bedrag"] == f"{total:.2f}"


@SITE
async def test_late_payment_reminds_once_and_can_be_extended(harness: Harness) -> None:
    late = async_capture_events(harness.hass, EVENT_PAYMENT_LATE)
    await confirmed(harness)
    await harness.tick(timedelta(days=7))
    assert late == []  # the 11th itself is still on time
    await harness.tick(timedelta(days=1))
    assert len(late) == 1
    assert late[0].data["fase"] == "voorschot"
    assert late[0].data["email"] == "an@example.be"
    await harness.tick(timedelta(hours=2))
    assert len(late) == 1  # once per deadline

    result = await call(harness, "verleng_termijn")
    assert result["termijn"] == "2026-11-15"  # 3 days from today (the 12th)
    await harness.tick(timedelta(days=3))
    assert len(late) == 1
    await harness.tick(timedelta(days=1))
    assert len(late) == 2


@SITE
async def test_paid_in_time_no_reminder(harness: Harness) -> None:
    late = async_capture_events(harness.hass, EVENT_PAYMENT_LATE)
    await confirmed(harness)
    await call(harness, "betaald")
    await harness.tick(timedelta(days=10))
    assert late == []


@SITE
async def test_owner_cancels_with_full_refund(harness: Harness) -> None:
    cancelled = async_capture_events(harness.hass, EVENT_OWNER_CANCELLED)
    await confirmed(harness)
    await call(harness, "betaald")
    paid = md.read(booking(harness).description)["bedrag"]
    await call(harness, "annuleer", reden="lekkage")
    assert [e for e in harness.calendar.events if e.summary == TITLE] == []
    data = cancelled[0].data
    assert data["oorzaak"] == "eigenaar"
    assert data["reden"] == "lekkage"
    assert data["terugbetaling"] == f"{float(paid) * 0.3:.2f}"
    status, _body = await ask(harness, email="ander@example.be")
    assert status == 201  # the nights are free again


@SITE
async def test_cancel_for_non_payment_refunds_nothing(harness: Harness) -> None:
    cancelled = async_capture_events(harness.hass, EVENT_OWNER_CANCELLED)
    await confirmed(harness)
    await call(harness, "annuleer", oorzaak="niet_betaald")
    assert cancelled[0].data["terugbetaling"] == "0.00"


async def test_platform_bookings_are_not_cancelled_here(harness: Harness) -> None:
    harness.calendar.add(
        uid="airbnb-1",
        summary="Airbnb - 1234",
        description="bron: airbnb\nextern: abc@airbnb.com\ncode: ZAND-1234-DEUR",
    )
    with pytest.raises(ServiceValidationError):
        await harness.hass.services.async_call(
            DOMAIN, "annuleer", {"booking": "Airbnb - 1234"}, blocking=True
        )
    assert any(e.summary == "Airbnb - 1234" for e in harness.calendar.events)
