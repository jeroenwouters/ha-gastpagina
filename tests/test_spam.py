"""Protection of the request form: warning signs, Turnstile, codes only after payment."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from aiohttp import ClientError
import pytest
from pytest_homeassistant_custom_component.common import async_capture_events
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.gastpagina import metadata as md, risk
from custom_components.gastpagina.const import DOMAIN, EVENT_REQUEST
from custom_components.gastpagina.website import TURNSTILE_VERIFY

from .conftest import CODE, DEVICES_YAML, Harness
from .test_hub import RENTAL_YAML, REQUEST, SITE, options

TURNSTILE = pytest.mark.parametrize(
    "devices_yaml",
    [
        DEVICES_YAML
        + RENTAL_YAML
        + "  turnstile:\n    site_key: 0x4AAAAAAA-sitekey\n    secret: 0x4AAAAAAA-secret\n"
    ],
)


async def ask(
    harness: Harness, headers: dict[str, str] | None = None, **changes: Any
) -> tuple[int, dict[str, Any]]:
    resp = await harness.client.post(
        "/api/gastpagina/aanvraag", json={**REQUEST, **changes}, headers=headers or {}
    )
    return resp.status, await resp.json()


# --- warning signs ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("phone", "country"),
    [
        ("+32 470 12 34 56", "BE"),
        ("0032470123456", "BE"),
        ("0470 12 34 56", "BE"),
        ("059 12 34 56", "BE"),
        ("0616459030", "NL"),
        ("+31 6 16459030", "NL"),
        ("+234 803 123 4567", "?"),
        ("123456", None),
    ],
)
def test_phone_country(phone: str, country: str | None) -> None:
    assert risk.phone_country(phone) == country


def test_warnings() -> None:
    today = date(2026, 12, 12)
    plain = {"email": "an@example.be", "phone": "0470123456", "today": today}
    assert risk.warnings(**plain, arrival=date(2027, 1, 8), country="BE") == []
    assert risk.warnings(**plain, arrival=date(2026, 12, 14), country="BE") == ["last minute"]
    assert risk.warnings(
        email="x@yopmail.com",
        phone="0616459030",
        arrival=date(2027, 1, 8),
        today=today,
        country="NG",
    ) == ["wegwerp-mailadres", "telefoon NL, bezoeker uit NG"]
    assert risk.warnings(**plain, arrival=date(2027, 1, 8), country="NG") == [
        "telefoon BE, bezoeker uit NG"
    ]
    assert risk.warnings(**plain, arrival=date(2027, 1, 8), country="T1") == ["bezoeker via Tor"]
    assert risk.warnings(**plain, arrival=date(2027, 1, 8), country=None) == []


@SITE
async def test_request_notes_warning_signs(harness: Harness, hass_ws_client: Any) -> None:
    events = async_capture_events(harness.hass, EVENT_REQUEST)
    status, body = await ask(
        harness,
        {"CF-IPCountry": "NG"},
        telefoon="0616459030",
        aankomst="2026-11-07",
        vertrek="2026-11-09",
    )
    assert status == 201, body
    (option,) = options(harness)
    meta = md.read(option.description)
    assert meta["land"] == "NG"
    assert meta["let_op"] == "last minute; telefoon NL, bezoeker uit NG"
    assert events[0].data["let_op"] == meta["let_op"]
    assert events[0].data["land"] == "NG"

    ws = await hass_ws_client(harness.hass)
    await ws.send_json({"id": 1, "type": "gastpagina/overzicht"})
    msg = await ws.receive_json()
    (request,) = msg["result"]["aanvragen"]
    assert request["let_op"] == ["last minute", "telefoon NL, bezoeker uit NG"]


@SITE
async def test_ordinary_request_has_no_warnings(harness: Harness) -> None:
    status, _body = await ask(harness, {"CF-IPCountry": "BE"})
    assert status == 201
    (option,) = options(harness)
    meta = md.read(option.description)
    assert meta["land"] == "BE"
    assert "let_op" not in meta


# --- Turnstile ----------------------------------------------------------------------------------


@TURNSTILE
async def test_turnstile_key_on_the_site(harness: Harness) -> None:
    resp = await harness.client.get("/api/gastpagina/beschikbaarheid")
    body = await resp.json()
    assert body["turnstile"] == "0x4AAAAAAA-sitekey"
    assert "secret" not in str(body)


@SITE
async def test_without_turnstile_no_key(harness: Harness) -> None:
    resp = await harness.client.get("/api/gastpagina/beschikbaarheid")
    assert (await resp.json())["turnstile"] is None


@TURNSTILE
async def test_turnstile_token_required(harness: Harness) -> None:
    status, body = await ask(harness)
    assert (status, body["error"]) == (400, "controle")
    assert options(harness) == []


@TURNSTILE
async def test_turnstile_passed(harness: Harness, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(TURNSTILE_VERIFY, json={"success": True})
    status, body = await ask(harness, turnstile="token-123")
    assert status == 201, body
    (_url, sent) = next(
        (str(url), data) for method, url, data, *_ in aioclient_mock.mock_calls if method == "POST"
    )
    assert sent["secret"] == "0x4AAAAAAA-secret"
    assert sent["response"] == "token-123"


@TURNSTILE
async def test_turnstile_refused(harness: Harness, aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.post(
        TURNSTILE_VERIFY, json={"success": False, "error-codes": ["invalid-input-response"]}
    )
    status, body = await ask(harness, turnstile="vals")
    assert (status, body["error"]) == (400, "controle")
    assert options(harness) == []


@TURNSTILE
async def test_turnstile_unreachable_lets_the_guest_through(
    harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.post(TURNSTILE_VERIFY, exc=ClientError())
    status, body = await ask(harness, turnstile="token-123")
    assert status == 201, body
    (option,) = options(harness)
    assert "spamcontrole niet bereikbaar" in md.read(option.description)["let_op"]


async def test_site_allows_the_turnstile_script(harness: Harness) -> None:
    resp = await harness.client.get("/verhuur/")
    csp = resp.headers["Content-Security-Policy"]
    assert "script-src 'self' https://challenges.cloudflare.com" in csp
    assert "frame-src https://challenges.cloudflare.com" in csp


# --- the code works only once the booking is paid -----------------------------------------------

WEBSITE_BOOKING = (
    "bron: website\nstatus: bevestigd\nemail: an@example.be\n"
    "aangevraagd: 2026-11-01T10:00:00+00:00\nbevestigd_op: 2026-11-01T11:00:00+00:00"
)


async def only(harness: Harness, description: str) -> None:
    harness.calendar.events.clear()
    harness.calendar.add(description=description)
    await harness.hass.data[DOMAIN].bookings.async_refresh()


async def test_unpaid_website_booking_has_no_working_code(harness: Harness) -> None:
    await only(harness, WEBSITE_BOOKING)
    status, _body = await harness.login(CODE)
    assert status != 200


async def test_deposit_is_not_enough(harness: Harness) -> None:
    await only(harness, WEBSITE_BOOKING + "\nbetaald: voorschot")
    status, _body = await harness.login(CODE)
    assert status != 200


async def test_paid_website_booking_code_works(harness: Harness) -> None:
    await only(harness, WEBSITE_BOOKING + "\nbetaald: volledig")
    status, body = await harness.login(CODE)
    assert status == 200, body


async def test_other_bookings_need_no_payment(harness: Harness) -> None:
    # The default booking (typed in by the owner, or from a platform) works as before.
    status, body = await harness.login(CODE)
    assert status == 200, body


@pytest.fixture
def secrets_file(tmp_path: Path) -> None:
    """secrets.yaml next to gastpagina.yaml, written before the harness starts."""
    (tmp_path / "secrets.yaml").write_text("turnstile: 0x4AAAAAAA-geheim\n")


@pytest.mark.parametrize(
    "devices_yaml",
    [
        DEVICES_YAML
        + RENTAL_YAML
        + "  turnstile:\n    site_key: 0x4AAAAAAA-sitekey\n    secret: !secret turnstile\n"
    ],
)
async def test_turnstile_secret_from_secrets_yaml(
    secrets_file: None, harness: Harness, aioclient_mock: AiohttpClientMocker
) -> None:
    resp = await harness.client.get("/api/gastpagina/beschikbaarheid")
    assert (await resp.json())["turnstile"] == "0x4AAAAAAA-sitekey"
    aioclient_mock.post(TURNSTILE_VERIFY, json={"success": True})
    status, body = await ask(harness, turnstile="token-123")
    assert status == 201, body
    sent = next(data for method, _url, data, *_ in aioclient_mock.mock_calls if method == "POST")
    assert sent["secret"] == "0x4AAAAAAA-geheim"
