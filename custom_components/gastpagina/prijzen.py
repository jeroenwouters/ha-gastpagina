"""Prices set in Home Assistant itself, instead of in gastpagina.yaml.

The owner edits them on the "Prijzen" page (frontend/gastpagina-prijzen.js) or in
the integration's options. They are kept in .storage in the same shape as the
`verhuur: prijzen:` block of gastpagina.yaml and checked by the same schema. Once
saved they replace that block (and `toon_opsplitsing`); clearing them brings the
file's values back. Admins only.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components import websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import DOMAIN
from .website import RequestError, parse_rental

if TYPE_CHECKING:
    from .runtime import GastRuntime

STORAGE_KEY: Final = f"{DOMAIN}.prijzen"
STORAGE_VERSION: Final = 1
PANEL_URL: Final = "gastpagina-prijzen"
PANEL_JS_URL: Final = "/gastpagina_static/gastpagina-prijzen.js"
PANEL_FILE: Final = Path(__file__).parent / "frontend" / "gastpagina-prijzen.js"
WS_GET: Final = f"{DOMAIN}/prijzen"
WS_SAVE: Final = f"{DOMAIN}/prijzen/opslaan"
WS_CLEAR: Final = f"{DOMAIN}/prijzen/wissen"
WS_PREVIEW: Final = f"{DOMAIN}/prijzen/voorbeeld"
WS_CALENDAR: Final = f"{DOMAIN}/prijzen/kalender"
CALENDAR_MONTHS_MAX: Final = 24
SHOW_BREAKDOWN: Final = "toon_opsplitsing"
_REGISTERED: Final = f"{DOMAIN}_prijzen_registered"


class PriceStore:
    """The prices saved in Home Assistant; None until the owner saves them."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.data: dict[str, Any] | None = None
        self._loaded = False

    async def async_load(self) -> dict[str, Any] | None:
        """Read once; later calls return what is in memory."""
        if not self._loaded:
            self.data = await self._store.async_load()
            self._loaded = True
        return self.data

    async def async_save(self, prices: dict[str, Any], show_breakdown: bool) -> None:
        self.data = {"prijzen": plain(prices), SHOW_BREAKDOWN: show_breakdown}
        self._loaded = True
        await self._store.async_save(self.data)

    async def async_clear(self) -> None:
        self.data = None
        self._loaded = True
        await self._store.async_remove()


def merge(section: Any, stored: dict[str, Any] | None) -> Any:
    """The `verhuur:` section with the saved prices in place of the file's.

    Saved prices also switch the website API on when the file has no `verhuur:`.
    """
    if not stored:
        return section
    base = dict(section) if isinstance(section, dict) else {}
    base["prijzen"] = stored.get("prijzen") or {}
    base[SHOW_BREAKDOWN] = bool(stored.get(SHOW_BREAKDOWN, True))
    return base


def plain(value: Any) -> Any:
    """JSON-safe copy: dates from YAML become text (`JJJJ-MM-DD`)."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


def check(prices: dict[str, Any], show_breakdown: bool = True) -> str | None:
    """None when the prices are valid, else the reason (in Dutch, for the owner)."""
    _config, problems = parse_rental({"prijzen": prices, SHOW_BREAKDOWN: show_breakdown})
    if not problems:
        return None
    return str(problems[0].placeholders.get("error", "ongeldige prijzen"))


def current(runtime: GastRuntime) -> dict[str, Any]:
    """What the page shows: the saved prices, else the file's."""
    stored = runtime.prices.data
    if stored:
        return {
            "bron": "ha",
            "prijzen": plain(stored.get("prijzen") or {}),
            SHOW_BREAKDOWN: bool(stored.get(SHOW_BREAKDOWN, True)),
        }
    section = runtime.yaml_rental if isinstance(runtime.yaml_rental, dict) else None
    return {
        "bron": "bestand" if section is not None else "geen",
        "prijzen": plain((section or {}).get("prijzen") or {}),
        SHOW_BREAKDOWN: bool((section or {}).get(SHOW_BREAKDOWN, True)),
    }


async def async_register(hass: HomeAssistant) -> None:
    """Websocket commands and the sidebar page; once per HA run."""
    if hass.data.get(_REGISTERED):
        return
    hass.data[_REGISTERED] = True
    for command in (ws_get, ws_save, ws_clear, ws_preview, ws_calendar):
        websocket_api.async_register_command(hass, command)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(PANEL_JS_URL, str(PANEL_FILE), cache_headers=False)]
    )
    if "frontend" in hass.config.components:
        from homeassistant.components import panel_custom  # noqa: PLC0415

        from .overview import _version  # noqa: PLC0415

        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL,
            webcomponent_name="gastpagina-prijzen",
            sidebar_title="Prijzen",
            sidebar_icon="mdi:cash-multiple",
            module_url=f"{PANEL_JS_URL}?v={_version()}",
            require_admin=True,
        )


def _runtime(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> GastRuntime | None:
    runtime: GastRuntime | None = hass.data.get(DOMAIN)
    if runtime is None:
        connection.send_error(msg["id"], "not_loaded", "Gastpagina is niet geladen")
    return runtime


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): WS_GET})
@callback
def ws_get(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The prices in use, and where they come from."""
    if (runtime := _runtime(hass, connection, msg)) is not None:
        connection.send_result(msg["id"], current(runtime))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_SAVE,
        vol.Required("prijzen"): dict,
        vol.Optional(SHOW_BREAKDOWN, default=True): bool,
    }
)
@websocket_api.async_response
async def ws_save(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Check, keep and apply new prices; the website uses them at once."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    if (reason := check(msg["prijzen"], msg[SHOW_BREAKDOWN])) is not None:
        connection.send_error(msg["id"], "ongeldig", reason)
        return
    await runtime.prices.async_save(msg["prijzen"], msg[SHOW_BREAKDOWN])
    await runtime.async_reload_config()
    connection.send_result(msg["id"], current(runtime))


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): WS_CLEAR})
@websocket_api.async_response
async def ws_clear(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Forget the saved prices: gastpagina.yaml counts again."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    await runtime.prices.async_clear()
    await runtime.async_reload_config()
    connection.send_result(msg["id"], current(runtime))


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_PREVIEW,
        vol.Required("prijzen"): dict,
        vol.Required("aankomst"): str,
        vol.Required("vertrek"): str,
        vol.Optional("personen", default=2): vol.All(vol.Coerce(int), vol.Range(min=1, max=30)),
    }
)
@callback
def ws_preview(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """What a guest would pay with these (unsaved) prices, plus the stay rules."""
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    section = merge(runtime.yaml_rental, {"prijzen": msg["prijzen"]})
    config, problems = parse_rental(section)
    if problems:
        connection.send_error(
            msg["id"], "ongeldig", str(problems[0].placeholders.get("error", "ongeldig"))
        )
        return
    try:
        arrival = date.fromisoformat(msg["aankomst"])
        departure = date.fromisoformat(msg["vertrek"])
    except ValueError:
        connection.send_error(msg["id"], "datum", "Ongeldige datum")
        return
    if departure <= arrival:
        connection.send_error(msg["id"], "datum", "Vertrek ligt niet na aankomst")
        return
    today = dt_util.now().date()
    try:
        price = config.quote(arrival, departure, msg["personen"], today)
    except RequestError as err:
        connection.send_error(msg["id"], err.error, "Geen prijs voor een van deze nachten")
        return
    season = config.season(arrival)
    name = None
    if season is not None:
        raw = (msg["prijzen"].get("seizoenen") or [])[config.seasons.index(season)]
        name = raw.get("naam") or " tot ".join(season.labels())
    connection.send_result(
        msg["id"],
        {**price, "min_nachten": config.min_nights_for(arrival, today), "seizoen": name},
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): WS_CALENDAR,
        vol.Required("prijzen"): dict,
        vol.Optional("van"): str,
        vol.Optional("maanden", default=12): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=CALENDAR_MONTHS_MAX)
        ),
    }
)
@callback
def ws_calendar(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """The price of each night with these (unsaved) prices: no cleaning, no extra guests.

    Per day: `d` date, `p` night price (weekend surcharge included; None = no price),
    `s` index of the season that sets it (None = standard price), `m` minimum nights
    for a stay starting that day, `b` the night is taken (booking or block), `a` the
    discount in % of the first promotion that covers the night, whether or not it
    can be booked today (absent when none does).
    """
    if (runtime := _runtime(hass, connection, msg)) is None:
        return
    config, problems = parse_rental(merge(runtime.yaml_rental, {"prijzen": msg["prijzen"]}))
    if problems:
        connection.send_error(
            msg["id"], "ongeldig", str(problems[0].placeholders.get("error", "ongeldig"))
        )
        return
    today = dt_util.now().date()
    try:
        first = date.fromisoformat(msg["van"]).replace(day=1) if "van" in msg else today
    except ValueError:
        connection.send_error(msg["id"], "datum", "Ongeldige datum")
        return
    first = first.replace(day=1)
    end = first
    for _ in range(msg["maanden"]):
        end = (end.replace(day=28) + timedelta(days=4)).replace(day=1)
    busy = config.busy(runtime.stays)
    days: list[dict[str, Any]] = []
    day = first
    while day < end:
        season = next((i for i, x in enumerate(config.seasons) if x.covers(day)), None)
        entry: dict[str, Any] = {
            "d": day.isoformat(),
            "p": config.night_price(day),
            "s": season,
            "m": config.min_nights_for(day, today),
            "b": any(a <= day < b for a, b in busy),
        }
        if (promo := next((x for x in config.promotions if x.covers(day)), None)) is not None:
            entry["a"] = promo.pct
        days.append(entry)
        day += timedelta(days=1)
    names = [
        raw.get("naam") or " tot ".join(x.labels())
        for raw, x in zip(msg["prijzen"].get("seizoenen") or [], config.seasons, strict=False)
    ]
    connection.send_result(
        msg["id"], {"vandaag": today.isoformat(), "seizoenen": names, "dagen": days}
    )
