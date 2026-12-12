"""Payments of website bookings: what is due when, marking it paid, cancelling.

The bank account is not visible to HA, so the owner marks a payment (card button or
`gastpagina.betaald`). The calendar stays the only store: `betaald:`, `termijn_tot:`
and `herinnerd:` lines in the event.

Scheme (the same as the guest's confirmation mail):
- flexible rate: 30 % within 7 days of the confirmation, the rest 6 weeks before arrival;
- non-refundable rate, or confirmed less than 7 weeks before arrival: all within 7 days.

When a deadline passes unpaid the hub fires `gastpagina_betaling_te_laat` once per
deadline; the owner decides (cancel, or a few more days). Nothing is cancelled on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from . import metadata as md, occupancy
from .const import DOMAIN

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .calendar_io import CalendarIO

EVENT_PAYMENT_LATE: Final = "gastpagina_betaling_te_laat"
EVENT_OWNER_CANCELLED: Final = "gastpagina_boeking_geannuleerd_door_ons"

PHASE_DEPOSIT: Final = "voorschot"
PHASE_FULL: Final = "volledig"
PHASE_BALANCE: Final = "saldo"
CAUSE_OWNER: Final = "eigenaar"
CAUSE_UNPAID: Final = "niet_betaald"

DEPOSIT_SHARE: Final = 0.3
PAY_WITHIN: Final = timedelta(days=7)
BALANCE_BEFORE: Final = timedelta(weeks=6)
FULL_UPFRONT_WITHIN: Final = timedelta(weeks=7)  # confirmed this close to arrival: all at once
TARIFF_NON_REFUNDABLE: Final = "niet_annuleerbaar"


@dataclass(frozen=True, slots=True)
class Payment:
    """Where a website booking stands."""

    total: float | None
    full_upfront: bool
    paid: str  # "", voorschot or volledig
    phase: str | None  # what is due now; None when all is paid
    amount: float | None  # due in this phase
    due: date | None
    overdue: bool

    @property
    def paid_amount(self) -> float:
        """What the guest paid so far (0 when the total is unknown)."""
        if self.total is None or not self.paid:
            return 0.0
        if self.paid == PHASE_FULL:
            return self.total
        return round(self.total * DEPOSIT_SHARE, 2)

    def as_dict(self) -> dict[str, Any]:
        """For the card and the events."""
        return {
            "fase": self.phase,
            "betaald": self.paid,
            "bedrag": _money(self.amount),
            "totaal": _money(self.total),
            "betaald_bedrag": _money(self.paid_amount),
            "termijn": self.due.isoformat() if self.due else None,
            "te_laat": self.overdue,
        }


def payment(stay: occupancy.Stay, today: date) -> Payment | None:
    """The payment state of a confirmed website booking; None for anything else."""
    confirmed = dt_util.parse_datetime(stay.meta.get(md.CONFIRMED_AT, ""))
    if stay.source != "website" or confirmed is None:
        return None
    confirmed_day = dt_util.as_local(confirmed).date()
    total = _float(stay.meta.get(md.AMOUNT))
    full = stay.meta.get(md.TARIFF, "").casefold() == TARIFF_NON_REFUNDABLE or (
        stay.first - confirmed_day < FULL_UPFRONT_WITHIN
    )
    paid = stay.meta.get(md.PAID, "").strip().casefold()
    if paid not in (PHASE_DEPOSIT, PHASE_FULL):
        paid = ""
    if paid == PHASE_FULL:
        return Payment(total, full, paid, None, None, None, False)
    if paid == PHASE_DEPOSIT:
        phase = PHASE_BALANCE
        due = max(stay.first - BALANCE_BEFORE, confirmed_day + PAY_WITHIN)
        amount = None if total is None else round(total - total * DEPOSIT_SHARE, 2)
    else:
        phase = PHASE_FULL if full else PHASE_DEPOSIT
        due = confirmed_day + PAY_WITHIN
        amount = total if total is None or full else round(total * DEPOSIT_SHARE, 2)
    # Arriving sooner than that: everything before arrival (the day before, at the latest).
    due = max(confirmed_day, min(due, stay.first - timedelta(days=1)))
    if extended := _date(stay.meta.get(md.DUE)):
        due = extended
    return Payment(total, full, paid, phase, amount, due, today > due)


def cancellable(stay: occupancy.Stay) -> bool:
    """Bookings the owner can cancel here: not the platforms' (cancel those there)."""
    return (
        stay.is_booking
        and not stay.is_feed_block
        and md.EXTERNAL not in stay.meta
        and stay.source not in ("airbnb", "booking", "vrbo")
    )


class Payments:
    """Marking payments, extending deadlines, reminding and cancelling."""

    def __init__(self, hass: HomeAssistant, io: CalendarIO) -> None:
        """Share the hub's calendar access."""
        self.hass = hass
        self.io = io

    async def _stays(self) -> list[occupancy.Stay]:
        return occupancy.stays(await self.io.events(*occupancy.window(dt_util.now())))

    async def _find(self, query: str, *, website: bool) -> occupancy.Stay:
        wanted = query.strip().casefold()
        today = dt_util.now().date()
        matches = [
            s
            for s in await self._stays()
            if wanted in ((s.event.uid or "").casefold(), s.event.summary.strip().casefold())
            and (payment(s, today) is not None if website else cancellable(s))
        ]
        if len(matches) != 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="booking_ambiguous" if matches else "booking_not_found",
                translation_placeholders={"booking": query},
            )
        return matches[0]

    async def _find_paying(self, query: str, today: date) -> tuple[occupancy.Stay, Payment]:
        stay = await self._find(query, website=True)
        state = payment(stay, today)
        if state is None:  # _find checked it; keeps the type checker happy
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="booking_not_found",
                translation_placeholders={"booking": query},
            )
        return stay, state

    async def async_mark_paid(self, query: str, part: str | None) -> dict[str, Any]:
        """The owner saw the money: `voorschot` or `volledig` (default: what is due now)."""
        today = dt_util.now().date()
        async with self.io.lock:
            stay, state = await self._find_paying(query, today)
            if part is None:
                part = PHASE_DEPOSIT if state.phase == PHASE_DEPOSIT else PHASE_FULL
            await self.io.update(
                stay.event,
                description=md.write(
                    stay.event.description, {md.PAID: part, md.DUE: None, md.REMINDED: None}
                ),
            )
        return {"boeking": stay.event.summary, "betaald": part}

    async def async_extend(self, query: str, days: int) -> dict[str, Any]:
        """A few more days for the payment that is due now."""
        today = dt_util.now().date()
        async with self.io.lock:
            stay, state = await self._find_paying(query, today)
            if state.due is None:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="nothing_due",
                    translation_placeholders={"booking": query},
                )
            due = max(today, state.due) + timedelta(days=days)
            await self.io.update(
                stay.event,
                description=md.write(
                    stay.event.description, {md.DUE: due.isoformat(), md.REMINDED: None}
                ),
            )
        return {"boeking": stay.event.summary, "termijn": due.isoformat()}

    async def async_cancel(self, query: str, cause: str, reason: str | None) -> dict[str, Any]:
        """The owner cancels a booking: the nights come free, the guest gets a mail."""
        today = dt_util.now().date()
        async with self.io.lock:
            stay = await self._find(query, website=False)
            await self.io.delete(stay.event)
        state = payment(stay, today)
        paid = state.paid_amount if state else 0.0
        refund = paid if cause == CAUSE_OWNER else 0.0
        data = {
            **public(stay),
            "oorzaak": cause,
            "reden": reason or "",
            "betaald_bedrag": _money(paid),
            "terugbetaling": _money(refund),
        }
        self.hass.bus.async_fire(EVENT_OWNER_CANCELLED, data)
        return data

    async def async_remind(self) -> int:
        """Fire `gastpagina_betaling_te_laat` once per missed deadline; returns how many."""
        today = dt_util.now().date()
        late: list[tuple[occupancy.Stay, Payment]] = []
        async with self.io.lock:
            for stay in await self._stays():
                state = payment(stay, today)
                if state is None or not state.overdue or state.due is None:
                    continue
                if stay.meta.get(md.REMINDED) == state.due.isoformat():
                    continue
                await self.io.update(
                    stay.event,
                    description=md.write(
                        stay.event.description, {md.REMINDED: state.due.isoformat()}
                    ),
                )
                late.append((stay, state))
        for stay, state in late:
            self.hass.bus.async_fire(EVENT_PAYMENT_LATE, {**public(stay), **state.as_dict()})
        return len(late)


def public(stay: occupancy.Stay) -> dict[str, Any]:
    """What events and mails need about a booking."""
    return {
        "uid": stay.event.uid or "",
        "titel": stay.event.summary,
        "naam": stay.event.summary.removesuffix(" (website)"),
        "email": stay.meta.get(md.EMAIL, ""),
        "telefoon": stay.meta.get(md.PHONE, ""),
        "personen": stay.meta.get(md.GUESTS, ""),
        "aankomst": dt_util.as_local(stay.event.start_datetime_local).isoformat(),
        "vertrek": dt_util.as_local(stay.event.end_datetime_local).isoformat(),
        "tarief": stay.meta.get(md.TARIFF, ""),
        "bedrag": stay.meta.get(md.AMOUNT, ""),
    }


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value.strip()) if value else None
    except ValueError:
        return None


def _money(value: float | None) -> str | None:
    return None if value is None else f"{value:.2f}"
