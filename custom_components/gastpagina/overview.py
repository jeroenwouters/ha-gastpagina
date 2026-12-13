"""The owner's dashboard card: open requests and coming stays.

The card (frontend/gastpagina-card.js) is served by the integration and added to
the frontend on its own, so it is in the card picker right after installation. It
reads this websocket command and acts with gastpagina.bevestig / gastpagina.weiger.
Admins only: the answer holds guests' names, e-mail addresses and phone numbers.
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components import websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util
import voluptuous as vol

from . import metadata as md, occupancy, payments
from .const import DOMAIN

if TYPE_CHECKING:
    from .runtime import GastRuntime

CARD_URL: Final = "/gastpagina_static/gastpagina-card.js"
CARD_FILE: Final = Path(__file__).parent / "frontend" / "gastpagina-card.js"
WS_OVERVIEW: Final = f"{DOMAIN}/overzicht"
STAYS_MAX: Final = 12
_REGISTERED: Final = f"{DOMAIN}_overview_registered"

_SOURCE_LABEL: Final = {
    "airbnb": "Airbnb",
    "booking": "Booking.com",
    "vrbo": "Vrbo",
    "website": "Website",
    "facebook": "Facebook",
    "eigen": "Eigen",
}


async def async_register(hass: HomeAssistant) -> None:
    """Serve the card and add it to the frontend; once per HA run."""
    if hass.data.get(_REGISTERED):
        return
    hass.data[_REGISTERED] = True
    websocket_api.async_register_command(hass, ws_overview)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=False)]
    )
    if "frontend" in hass.config.components:
        from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415

        add_extra_js_url(hass, f"{CARD_URL}?v={_version()}")


def _version() -> str:
    manifest = Path(__file__).parent / "manifest.json"
    return str(json.loads(manifest.read_text(encoding="utf-8"))["version"])


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): WS_OVERVIEW})
@callback
def ws_overview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Open requests and the next stays, from the hub's last reading of the calendar."""
    runtime: GastRuntime | None = hass.data.get(DOMAIN)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Gastpagina is niet geladen")
        return
    connection.send_result(msg["id"], overview(runtime))


def overview(runtime: GastRuntime) -> dict[str, Any]:
    """What the card shows."""
    now = dt_util.now()
    lifetime = runtime.website.settings.option_lifetime
    requests: list[dict[str, Any]] = []
    stays: list[dict[str, Any]] = []
    for stay in runtime.stays:
        if stay.is_option:
            requested = dt_util.parse_datetime(stay.meta.get(md.REQUESTED, ""))
            requests.append(
                {
                    **_stay(stay),
                    "email": stay.meta.get(md.EMAIL, ""),
                    "telefoon": stay.meta.get(md.PHONE, ""),
                    "tarief": stay.meta.get(md.TARIFF, ""),
                    "bedrag": stay.meta.get(md.AMOUNT, ""),
                    "babybedje": md.wants_cot(stay.meta),
                    "bericht": _message(stay.event.description),
                    "let_op": _warnings(stay),
                    "vervalt": _iso(requested + lifetime) if requested else None,
                }
            )
        elif stay.is_booking and stay.event.end_datetime_local > now and len(stays) < STAYS_MAX:
            state = payments.payment(stay, now.date())
            stays.append(
                {
                    **_stay(stay),
                    "bron": _SOURCE_LABEL.get(stay.source, stay.source.capitalize()),
                    "email": stay.meta.get(md.EMAIL, ""),
                    "babybedje": md.wants_cot(stay.meta),
                    "betaling": state.as_dict() if state else None,
                    "let_op": _warnings(stay),
                    "annuleerbaar": payments.cancellable(stay),
                }
            )
    return {"aanvragen": requests, "verblijven": stays}


def _stay(stay: occupancy.Stay) -> dict[str, Any]:
    event = stay.event
    return {
        "uid": event.uid or "",
        "titel": event.summary,
        "naam": event.summary.removesuffix(" (website)"),
        "aankomst": _iso(event.start_datetime_local),
        "vertrek": _iso(event.end_datetime_local),
        "nachten": stay.count_nights,
        "personen": stay.meta.get(md.GUESTS, ""),
    }


def _iso(moment: datetime) -> str:
    return dt_util.as_local(moment).isoformat()


def _message(description: str | None) -> str:
    """The guest's message: the `> ` lines the website wrote."""
    lines = [line[2:] for line in (description or "").splitlines() if line.startswith("> ")]
    return "\n".join(lines)


def _warnings(stay: occupancy.Stay) -> list[str]:
    """The warning signs noted when the request came in."""
    return [n.strip() for n in stay.meta.get(md.WARNINGS, "").split(";") if n.strip()]
