"""Config flow: which calendar, and how long a code is valid around a booking."""

from __future__ import annotations

import re
from typing import Any, Final

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)
import voluptuous as vol

from . import prijzen
from .const import (
    CONF_AUTO_CODES,
    CONF_CALENDAR,
    CONF_CHECK_IN,
    CONF_CHECK_OUT,
    CONF_CODE_PREFIX,
    CONF_FEED_AIRBNB,
    CONF_FEED_BOOKING,
    CONF_HOURS_AFTER,
    CONF_HOURS_BEFORE,
    CONF_LOOKAHEAD_DAYS,
    CONF_MAX_ATTEMPTS,
    CONF_MIN_CODE_LENGTH,
    CONF_NOTIFY_NEW_CODE,
    CONF_OPTION_HOURS,
    CONF_SYNC_MINUTES,
    DEFAULT_AUTO_CODES,
    DEFAULT_CALENDAR,
    DEFAULT_CHECK_IN,
    DEFAULT_CHECK_OUT,
    DEFAULT_CODE_PREFIX,
    DEFAULT_HOURS_AFTER,
    DEFAULT_HOURS_BEFORE,
    DEFAULT_LOOKAHEAD_DAYS,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_MIN_CODE_LENGTH,
    DEFAULT_NOTIFY_NEW_CODE,
    DEFAULT_OPTION_HOURS,
    DEFAULT_SYNC_MINUTES,
    DOMAIN,
)

_PREFIX = re.compile(r"[A-Za-z0-9]{0,6}")
_URL = TextSelector(TextSelectorConfig(type=TextSelectorType.URL))
_TEXT_KEYS = (CONF_CALENDAR, CONF_CHECK_IN, CONF_CHECK_OUT)
_FEED_KEYS = (CONF_FEED_AIRBNB, CONF_FEED_BOOKING)


def _number(minimum: int, maximum: int, unit: str | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=minimum, max=maximum, step=1, mode=NumberSelectorMode.BOX)
    if unit is not None:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _schema(current: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_CALENDAR, default=current.get(CONF_CALENDAR, DEFAULT_CALENDAR)
            ): EntitySelector(EntitySelectorConfig(domain="calendar")),
            vol.Required(
                CONF_HOURS_BEFORE, default=current.get(CONF_HOURS_BEFORE, DEFAULT_HOURS_BEFORE)
            ): _number(0, 168, "h"),
            vol.Required(
                CONF_HOURS_AFTER, default=current.get(CONF_HOURS_AFTER, DEFAULT_HOURS_AFTER)
            ): _number(0, 48, "h"),
            vol.Required(
                CONF_MIN_CODE_LENGTH,
                default=current.get(CONF_MIN_CODE_LENGTH, DEFAULT_MIN_CODE_LENGTH),
            ): _number(6, 64),
            vol.Required(
                CONF_MAX_ATTEMPTS, default=current.get(CONF_MAX_ATTEMPTS, DEFAULT_MAX_ATTEMPTS)
            ): _number(1, 50),
            vol.Required(
                CONF_AUTO_CODES, default=current.get(CONF_AUTO_CODES, DEFAULT_AUTO_CODES)
            ): BooleanSelector(),
            vol.Optional(
                CONF_CODE_PREFIX, default=current.get(CONF_CODE_PREFIX, DEFAULT_CODE_PREFIX)
            ): TextSelector(),
            vol.Required(
                CONF_NOTIFY_NEW_CODE,
                default=current.get(CONF_NOTIFY_NEW_CODE, DEFAULT_NOTIFY_NEW_CODE),
            ): BooleanSelector(),
            vol.Required(
                CONF_LOOKAHEAD_DAYS,
                default=current.get(CONF_LOOKAHEAD_DAYS, DEFAULT_LOOKAHEAD_DAYS),
            ): _number(1, 365, "d"),
            vol.Optional(
                CONF_FEED_AIRBNB,
                description={"suggested_value": current.get(CONF_FEED_AIRBNB, "")},
            ): _URL,
            vol.Optional(
                CONF_FEED_BOOKING,
                description={"suggested_value": current.get(CONF_FEED_BOOKING, "")},
            ): _URL,
            vol.Required(
                CONF_CHECK_IN, default=current.get(CONF_CHECK_IN, DEFAULT_CHECK_IN)
            ): TimeSelector(),
            vol.Required(
                CONF_CHECK_OUT, default=current.get(CONF_CHECK_OUT, DEFAULT_CHECK_OUT)
            ): TimeSelector(),
            vol.Required(
                CONF_SYNC_MINUTES, default=current.get(CONF_SYNC_MINUTES, DEFAULT_SYNC_MINUTES)
            ): _number(5, 240, "min"),
            vol.Required(
                CONF_OPTION_HOURS, default=current.get(CONF_OPTION_HOURS, DEFAULT_OPTION_HOURS)
            ): _number(1, 336, "h"),
        }
    )


def _clean(user_input: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Whole numbers from number selectors, an upper-case prefix; plus form errors."""
    cleaned: dict[str, Any] = {}
    for key, value in user_input.items():
        if key in _TEXT_KEYS or isinstance(value, bool):
            cleaned[key] = value
        elif key in _FEED_KEYS:
            cleaned[key] = str(value or "").strip()
        elif key == CONF_CODE_PREFIX:
            cleaned[key] = str(value).strip().upper()
        else:
            cleaned[key] = int(value)
    errors = {}
    if not _PREFIX.fullmatch(cleaned.get(CONF_CODE_PREFIX, "")):
        errors[CONF_CODE_PREFIX] = "invalid_prefix"
    for key in _FEED_KEYS:
        if (url := cleaned.get(key)) and not url.startswith("https://"):
            errors[key] = "invalid_feed"
    return cleaned, errors


class GastpaginaConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry per Home Assistant (one property)."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the calendar and the validity window."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data, errors = _clean(user_input)
            if not errors:
                return self.async_create_entry(title="Gastpagina", data=data)
        return self.async_show_form(
            step_id="user", data_schema=_schema(user_input or {}), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Same settings, changeable later."""
        return GastpaginaOptionsFlow()


class GastpaginaOptionsFlow(OptionsFlow):
    """Change calendar or window; optionally the prices on a second page. The entry reloads."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the current values."""
        errors: dict[str, str] = {}
        if user_input is not None:
            edit_prices = bool(user_input.pop(EDIT_PRICES, False))
            data, errors = _clean(user_input)
            if not errors:
                if edit_prices:
                    self._data = data
                    return await self.async_step_prijzen()
                return self.async_create_entry(data=data)
        current = user_input or {**self.config_entry.data, **self.config_entry.options}
        runtime = getattr(self.config_entry, "runtime_data", None)
        names = runtime.owners.names() if runtime is not None else []
        schema = _schema(current).extend(
            {vol.Optional(EDIT_PRICES, default=False): BooleanSelector()}
        )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
            description_placeholders={"owners": ", ".join(names) or "geen"},
        )

    async def async_step_prijzen(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The basic prices; seasons stay as they are (edit them on the Prijzen page)."""
        runtime = getattr(self.config_entry, "runtime_data", None)
        shown = prijzen.current(runtime) if runtime is not None else {"prijzen": {}}
        errors: dict[str, str] = {}
        placeholders = {"seizoenen": str(len(shown["prijzen"].get("seizoenen") or []))}
        if user_input is not None:
            prices, show_breakdown = _prices_from_form(shown["prijzen"], user_input)
            if (reason := prijzen.check(prices, show_breakdown)) is None and runtime is not None:
                await runtime.prices.async_save(prices, show_breakdown)
                return self.async_create_entry(data=self._data)
            errors["base"] = "invalid_prices"
            placeholders["reden"] = reason or "Gastpagina is niet geladen"
        return self.async_show_form(
            step_id="prijzen",
            data_schema=_prices_schema(
                shown["prijzen"], shown.get(prijzen.SHOW_BREAKDOWN, True), user_input
            ),
            errors=errors,
            description_placeholders={"reden": "", **placeholders},
        )


EDIT_PRICES: Final = "prijzen_aanpassen"
# Form field -> key in `prijzen:`; whole euros and percentages.
_PRICE_FIELDS: Final = (
    ("standaard", 0, 10000, "€"),
    ("weekendtoeslag_pct", 0, 200, "%"),
    ("schoonmaak", 0, 10000, "€"),
    ("extra_gast_pn", 0, 1000, "€"),
    ("inbegrepen_gasten", 1, 30, None),
    ("weekkorting_pct", 0, 90, "%"),
    ("toeristenbelasting_pp_pn", 0, 100, "€"),
)
_NR_PCT: Final = "niet_annuleerbaar_pct"
_EARLY_PCT: Final = "vroegboek_pct"
_EARLY_UNTIL: Final = "vroegboek_tot"
_PRICE_DEFAULTS: Final = {"inbegrepen_gasten": 2}


def _money(minimum: int, maximum: int, unit: str | None) -> NumberSelector:
    config = NumberSelectorConfig(
        min=minimum, max=maximum, step=0.01 if unit == "€" else 1, mode=NumberSelectorMode.BOX
    )
    if unit is not None:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _prices_schema(
    prices: dict[str, Any], show_breakdown: bool, user_input: dict[str, Any] | None
) -> vol.Schema:
    values = dict(user_input or {})
    rate = prices.get("niet_annuleerbaar") or {}
    early = rate.get("vroegboek") or {}
    fields: dict[Any, Any] = {}
    for key, low, high, unit in _PRICE_FIELDS:
        value = values.get(key, prices.get(key, _PRICE_DEFAULTS.get(key)))
        marker = (
            vol.Optional(key, description={"suggested_value": value})
            if key == "standaard"
            else vol.Required(key, default=value or 0)
        )
        fields[marker] = _money(low, high, unit)
    fields[vol.Required(_NR_PCT, default=values.get(_NR_PCT, rate.get("korting_pct", 0)))] = _money(
        0, 90, "%"
    )
    early_pct = values.get(_EARLY_PCT, early.get("korting_pct", 0))
    fields[vol.Required(_EARLY_PCT, default=early_pct)] = _money(0, 90, "%")
    early_until = values.get(_EARLY_UNTIL, early.get("tot"))
    fields[vol.Optional(_EARLY_UNTIL, description={"suggested_value": early_until})] = (
        DateSelector()
    )
    fields[
        vol.Required(
            prijzen.SHOW_BREAKDOWN, default=values.get(prijzen.SHOW_BREAKDOWN, show_breakdown)
        )
    ] = BooleanSelector()
    return vol.Schema(fields)


def _prices_from_form(
    old: dict[str, Any], user_input: dict[str, Any]
) -> tuple[dict[str, Any], bool]:
    """The new `prijzen:` block: the form's numbers, the seasons as they were."""
    prices = {k: v for k, v in old.items() if k not in {f[0] for f in _PRICE_FIELDS}}
    for key, *_ in _PRICE_FIELDS:
        value = user_input.get(key)
        if value is None or value == "":
            continue
        prices[key] = int(value) if key == "inbegrepen_gasten" else float(value)
    prices.pop("niet_annuleerbaar", None)
    if pct := float(user_input.get(_NR_PCT) or 0):
        rate: dict[str, Any] = {"korting_pct": pct}
        early_pct = float(user_input.get(_EARLY_PCT) or 0)
        if early_pct and user_input.get(_EARLY_UNTIL):
            rate["vroegboek"] = {"korting_pct": early_pct, "tot": str(user_input[_EARLY_UNTIL])}
        prices["niet_annuleerbaar"] = rate
    return prices, bool(user_input.get(prijzen.SHOW_BREAKDOWN, True))
