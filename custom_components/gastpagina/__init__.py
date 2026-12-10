"""Gastpagina: guests control a whitelisted set of devices with their booking code.

No HA account is involved. The integration checks the code against a calendar,
hands out its own session tokens and only ever calls the services that belong
to the devices in gastpagina.yaml.
"""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from . import overview, paymentqr, payments, prijzen
from .const import (
    ATTR_BOOKING,
    ATTR_CHANNEL,
    ATTR_CODE,
    ATTR_NAME,
    ATTR_OWNER,
    ATTR_REASON,
    CALENDAR_REFRESH,
    DOMAIN,
    SERVICE_ADD_OWNER_CODE,
    SERVICE_CONFIRM,
    SERVICE_FEED_LINKS,
    SERVICE_FILL_CODES,
    SERVICE_GENERATE_CODE,
    SERVICE_LIST_OWNER_CODES,
    SERVICE_PAYMENT_QR,
    SERVICE_REJECT,
    SERVICE_RELOAD,
    SERVICE_REMOVE_OWNER_CODE,
    SERVICE_REVOKE_SESSIONS,
    SERVICE_ROTATE_FEED_TOKEN,
    SERVICE_SYNC_NOW,
)
from .http import async_register_views
from .runtime import GastConfigEntry, GastRuntime

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_PAYMENT_QR_SCHEMA = vol.Schema(
    {
        vol.Required("naam"): cv.string,
        vol.Required("iban"): cv.string,
        vol.Required("bedrag"): vol.Coerce(float),
        vol.Optional("mededeling", default=""): cv.string,
    }
)
_REVOKE_SCHEMA = vol.Schema(
    {vol.Optional(ATTR_BOOKING): cv.string, vol.Optional(ATTR_OWNER, default=False): cv.boolean}
)
_ADD_OWNER_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_NAME): cv.string,
        vol.Optional(ATTR_CODE): vol.All(cv.string, vol.Length(max=100)),
    }
)
_REMOVE_OWNER_SCHEMA = vol.Schema({vol.Required(ATTR_NAME): cv.string})
_GENERATE_SCHEMA = vol.Schema({vol.Required(ATTR_BOOKING): cv.string})
_CONFIRM_SCHEMA = vol.Schema({vol.Required(ATTR_BOOKING): cv.string})
_REJECT_SCHEMA = vol.Schema(
    {vol.Required(ATTR_BOOKING): cv.string, vol.Optional(ATTR_REASON): cv.string}
)
_PAID_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_BOOKING): cv.string,
        vol.Optional("deel"): vol.In([payments.PHASE_DEPOSIT, payments.PHASE_FULL]),
    }
)
_EXTEND_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_BOOKING): cv.string,
        vol.Optional("dagen", default=3): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
    }
)
_CANCEL_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_BOOKING): cv.string,
        vol.Optional("oorzaak", default=payments.CAUSE_OWNER): vol.In(
            [payments.CAUSE_OWNER, payments.CAUSE_UNPAID]
        ),
        vol.Optional(ATTR_REASON): cv.string,
    }
)
_ROTATE_SCHEMA = vol.Schema({vol.Optional(ATTR_CHANNEL): cv.string})


def _runtime(hass: HomeAssistant) -> GastRuntime:
    runtime: GastRuntime | None = hass.data.get(DOMAIN)
    if runtime is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
    return runtime


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services; they work once an entry is loaded."""

    async def reload(call: ServiceCall) -> None:
        await _runtime(hass).async_reload_config()

    async def revoke(call: ServiceCall) -> ServiceResponse:
        return {
            "revoked": _runtime(hass).revoke(call.data.get(ATTR_BOOKING), call.data[ATTR_OWNER])
        }

    async def generate(call: ServiceCall) -> ServiceResponse:
        return {"code": await _runtime(hass).async_generate_code(call.data[ATTR_BOOKING])}

    async def fill(call: ServiceCall) -> ServiceResponse:
        return {"created": await _runtime(hass).async_fill_codes()}

    async def add_owner(call: ServiceCall) -> ServiceResponse:
        return await _runtime(hass).async_add_owner(call.data[ATTR_NAME], call.data.get(ATTR_CODE))

    async def remove_owner(call: ServiceCall) -> None:
        await _runtime(hass).async_remove_owner(call.data[ATTR_NAME])

    async def list_owners(call: ServiceCall) -> ServiceResponse:
        return {"owners": _runtime(hass).owners.listing()}

    async def confirm(call: ServiceCall) -> ServiceResponse:
        return await _runtime(hass).async_confirm(call.data[ATTR_BOOKING])

    async def reject(call: ServiceCall) -> ServiceResponse:
        return await _runtime(hass).async_reject(
            call.data[ATTR_BOOKING], call.data.get(ATTR_REASON)
        )

    async def mark_paid(call: ServiceCall) -> ServiceResponse:
        return await _runtime(hass).async_mark_paid(call.data[ATTR_BOOKING], call.data.get("deel"))

    async def extend(call: ServiceCall) -> ServiceResponse:
        return await _runtime(hass).async_extend_deadline(
            call.data[ATTR_BOOKING], call.data["dagen"]
        )

    async def cancel(call: ServiceCall) -> ServiceResponse:
        return await _runtime(hass).async_cancel(
            call.data[ATTR_BOOKING], call.data["oorzaak"], call.data.get(ATTR_REASON)
        )

    async def sync_now(call: ServiceCall) -> ServiceResponse:
        return {"feeds": await _runtime(hass).async_sync_now()}

    async def rotate(call: ServiceCall) -> ServiceResponse:
        runtime = _runtime(hass)
        try:
            await runtime.hub.async_rotate(call.data.get(ATTR_CHANNEL))
        except KeyError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_channel",
                translation_placeholders={"channel": str(err)},
            ) from err
        return {"links": runtime.feed_links()}

    async def links(call: ServiceCall) -> ServiceResponse:
        return {"links": _runtime(hass).feed_links()}

    async def payment_qr(call: ServiceCall) -> ServiceResponse:
        return await paymentqr.async_make(
            hass,
            call.data["naam"],
            call.data["iban"],
            call.data["bedrag"],
            call.data["mededeling"],
        )

    hass.services.async_register(DOMAIN, SERVICE_RELOAD, reload)
    hass.services.async_register(
        DOMAIN,
        SERVICE_GENERATE_CODE,
        generate,
        schema=_GENERATE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_FILL_CODES, fill, supports_response=SupportsResponse.OPTIONAL
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_OWNER_CODE,
        add_owner,
        schema=_ADD_OWNER_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REMOVE_OWNER_CODE, remove_owner, schema=_REMOVE_OWNER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_LIST_OWNER_CODES, list_owners, supports_response=SupportsResponse.ONLY
    )
    for name, handler, schema, response in (
        (SERVICE_CONFIRM, confirm, _CONFIRM_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_REJECT, reject, _REJECT_SCHEMA, SupportsResponse.OPTIONAL),
        ("betaald", mark_paid, _PAID_SCHEMA, SupportsResponse.OPTIONAL),
        ("verleng_termijn", extend, _EXTEND_SCHEMA, SupportsResponse.OPTIONAL),
        ("annuleer", cancel, _CANCEL_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_SYNC_NOW, sync_now, None, SupportsResponse.OPTIONAL),
        (SERVICE_ROTATE_FEED_TOKEN, rotate, _ROTATE_SCHEMA, SupportsResponse.OPTIONAL),
        (SERVICE_FEED_LINKS, links, None, SupportsResponse.ONLY),
        (SERVICE_PAYMENT_QR, payment_qr, _PAYMENT_QR_SCHEMA, SupportsResponse.ONLY),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=response
        )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REVOKE_SESSIONS,
        revoke,
        schema=_REVOKE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: GastConfigEntry) -> bool:
    """Load sessions and devices, read the calendar, open the API."""
    runtime = GastRuntime(hass, entry)
    await runtime.sessions.async_load()
    await runtime.owners.async_load()
    await runtime.hub.async_load()
    await runtime.async_reload_config()
    await runtime.bookings.async_refresh()
    entry.runtime_data = runtime
    hass.data[DOMAIN] = runtime

    entry.async_on_unload(async_track_time_interval(hass, runtime.async_tick, CALENDAR_REFRESH))
    entry.async_on_unload(async_at_started(hass, runtime.async_started))
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    async_register_views(hass)
    await overview.async_register(hass)
    await prijzen.async_register(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: GastConfigEntry) -> bool:
    """Persist sessions and close the API (views stay registered but refuse)."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    runtime = entry.runtime_data
    runtime.shutdown()
    await runtime.sessions.async_save()
    await runtime.owners.async_save()
    hass.data.pop(DOMAIN, None)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: GastConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
