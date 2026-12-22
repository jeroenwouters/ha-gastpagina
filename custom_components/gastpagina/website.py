"""The public website: availability, an indicative price and booking requests.

A request becomes an *option* in the bookings calendar: its nights are blocked in
the outgoing feeds at once, but it gets no code until the owner confirms it.
Options the owner leaves alone expire.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
import logging
import re
from typing import Any, Final

import aiohttp
from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
import voluptuous as vol

from . import metadata as md, occupancy, risk
from .calendar_io import CalendarIO, CalendarUnavailable
from .const import (
    DOMAIN,
    EVENT_REQUEST,
    EVENT_REQUEST_CONFIRMED,
    EVENT_REQUEST_EXPIRED,
    EVENT_REQUEST_REJECTED,
    MAX_STAY_NIGHTS,
    OPEN_REQUESTS_MAX,
    OPEN_REQUESTS_PER_EMAIL,
    PERSONAL_DATA_DAYS,
    REQUESTS_PER_DAY,
    REQUESTS_PER_IP_HOUR,
)
from .devices import Problem

_LOGGER = logging.getLogger(__name__)
TURNSTILE_VERIFY: Final = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

WEEKDAYS = ("ma", "di", "wo", "do", "vr", "za", "zo")
_MONTH_DAY = re.compile(r"(\d{2})-(\d{2})")
_FULL_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}")
_PHONE = re.compile(r"\+?[0-9 ./()-]{6,30}")


# --- configuration -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StayRules:
    """Minimum stay and allowed weekdays; None means: the global setting."""

    min_nights: int | None = None
    arrival_days: frozenset[int] | None = None
    departure_days: frozenset[int] | None = None


@dataclass(frozen=True, slots=True)
class Season:
    """A period with its own price, minimum or arrival days.

    `MM-DD` bounds repeat every year (and may wrap past New Year); `YYYY-MM-DD`
    bounds hold only for that one period. With `short_from_days`, the `short`
    rules replace the season's own once arrival is that close (staged release:
    full weeks first, short stays for what is left).
    """

    start: tuple[int, int] | date
    end: tuple[int, int] | date
    per_night: float | None
    min_nights: int | None
    arrival_days: frozenset[int] | None = None
    departure_days: frozenset[int] | None = None
    short_from_days: int | None = None
    short: StayRules | None = None

    def rules(self, arrival: date, today: date | None) -> StayRules:
        """The rules for a stay that starts on `arrival`, booked `today`."""
        if (
            self.short is not None
            and self.short_from_days is not None
            and today is not None
            and (arrival - today).days <= self.short_from_days
        ):
            return self.short
        return StayRules(self.min_nights, self.arrival_days, self.departure_days)

    def covers(self, day: date) -> bool:
        """Whether the day lies in the season, both ends included."""
        if isinstance(self.start, date) and isinstance(self.end, date):
            return self.start <= day <= self.end
        if isinstance(self.start, date) or isinstance(self.end, date):
            return False  # the schema never mixes the two
        md_ = (day.month, day.day)
        if self.start <= self.end:
            return self.start <= md_ <= self.end
        return md_ >= self.start or md_ <= self.end

    def labels(self) -> tuple[str, str]:
        """The bounds as written in the config (`MM-DD` or `YYYY-MM-DD`)."""
        return _bound_label(self.start), _bound_label(self.end)


def _bound_label(bound: tuple[int, int] | date) -> str:
    if isinstance(bound, date):
        return bound.isoformat()
    return f"{bound[0]:02d}-{bound[1]:02d}"


def day_names(days: frozenset[int] | None) -> list[str] | None:
    """Weekday numbers as `ma`..`zo`, Monday first."""
    return [WEEKDAYS[d] for d in sorted(days)] if days else None


@dataclass(frozen=True, slots=True)
class NonRefundable:
    """The non-refundable rate: a discount, larger when booked early enough."""

    pct: float
    early_pct: float | None = None
    early_until: date | None = None

    def discount_pct(self, today: date) -> tuple[float, bool]:
        """The discount for a booking made today, and whether it is the early one."""
        if self.early_pct is not None and self.early_until and today <= self.early_until:
            return self.early_pct, True
        return self.pct, False


@dataclass(frozen=True, slots=True)
class PromoPeriod:
    """Nights a promotion covers: `first` to `last` (both nights), on these weekdays."""

    first: date
    last: date
    nights: frozenset[int] | None = None  # weekday of the night; None = every night

    def covers(self, night: date) -> bool:
        return self.first <= night <= self.last and (
            self.nights is None or night.weekday() in self.nights
        )


@dataclass(frozen=True, slots=True)
class Promotion:
    """A temporary discount (e.g. during Airbnb Days) on the night price.

    It counts for bookings made from `book_from` to `book_until` (both included) and
    for the nights its periods cover. It switches itself on and off: nothing to do
    on the day. The cleaning, extra guests and tourist tax are never discounted.
    """

    pct: float
    periods: tuple[PromoPeriod, ...]
    name: str | None = None
    book_from: date | None = None
    book_until: date | None = None
    # Only for guests who pay everything at once (non-refundable, or within 6 weeks).
    full_payment_only: bool = False

    def active(self, today: date) -> bool:
        """Whether a booking made today gets the promotion."""
        return (self.book_from is None or self.book_from <= today) and (
            self.book_until is None or today <= self.book_until
        )

    def covers(self, night: date) -> bool:
        return any(p.covers(night) for p in self.periods)


TARIFF_FLEXIBLE: Final = "flexibel"
TARIFF_NON_REFUNDABLE: Final = "niet_annuleerbaar"
DEPOSIT_PCT: Final = 30  # flexible rate: deposit at booking
BALANCE_DAYS: Final = 42  # the balance is due 6 weeks before arrival; later, everything at once


_WEEKEND_NIGHTS: Final = frozenset({4, 5})  # Friday and Saturday nights
_WEEK: Final = 7  # nights for the weekly discount


@dataclass(frozen=True, slots=True)
class RentalConfig:
    """The `verhuur:` section of gastpagina.yaml."""

    enabled: bool = False
    min_nights: int = 2
    max_guests: int = 4
    lead_hours: int = 24
    months_ahead: int = 18
    arrival_days: frozenset[int] | None = None
    departure_days: frozenset[int] | None = None
    standard: float | None = None
    seasons: tuple[Season, ...] = ()
    cleaning: float = 0.0
    tourist_tax: float = 0.0
    weekend_pct: float = 0.0
    included_guests: int = 0
    extra_guest: float = 0.0
    week_discount_pct: float = 0.0
    non_refundable: NonRefundable | None = None
    promotions: tuple[Promotion, ...] = ()
    # The site shows the breakdown (nights, cleaning, ...) or only the all-in total.
    show_breakdown: bool = True
    # Shown on the site for guests who prefer to e-mail; None = what the HTML says.
    contact_email: str | None = None
    # WhatsApp number for the chat links on the site, digits only (country code first).
    contact_whatsapp: str | None = None
    origins: frozenset[str] = frozenset()
    # Periods sold on the own site first: platform blocks (not reservations) don't count.
    own_sale: tuple[tuple[date, date], ...] = ()
    # Cloudflare Turnstile on the request form: the public site key and the secret.
    turnstile_site_key: str | None = None
    turnstile_secret: str | None = field(default=None, repr=False)

    def busy(self, all_stays: list[occupancy.Stay]) -> list[tuple[date, date]]:
        """Merged ranges of nights the website can't sell.

        Like occupancy.busy, except that a platform block (e.g. Airbnb "not
        available") leaves out its nights in an `eigen_verkoop` period: there the
        owner closed the platform on purpose to sell on the own site first.
        Reservations, options and the owner's own blocks always count.
        """
        ranges: list[tuple[date, date]] = []
        for stay in all_stays:
            if not stay.blocks:
                continue
            parts = [(stay.first, stay.end)]
            if stay.is_feed_block:
                for open_first, open_last in self.own_sale:
                    open_end = open_last + timedelta(days=1)
                    parts = [
                        piece
                        for a, b in parts
                        for piece in ((a, min(b, open_first)), (max(a, open_end), b))
                        if piece[0] < piece[1]
                    ]
            ranges.extend(parts)
        merged: list[tuple[date, date]] = []
        for first, end in sorted(ranges):
            if merged and first <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((first, end))
        return merged

    def is_free(self, all_stays: list[occupancy.Stay], first: date, end: date) -> bool:
        """No night of [first, end) is busy for the website."""
        return not any(a < end and first < b for a, b in self.busy(all_stays))

    def season(self, day: date) -> Season | None:
        """The first season that covers the day."""
        return next((s for s in self.seasons if s.covers(day)), None)

    def _rules(self, arrival: date, today: date | None) -> StayRules:
        season = self.season(arrival)
        return season.rules(arrival, today) if season is not None else StayRules()

    def min_nights_for(self, arrival: date, today: date | None = None) -> int:
        """Minimum stay, as set for the season of the arrival day."""
        return self._rules(arrival, today).min_nights or self.min_nights

    def arrival_days_for(self, arrival: date, today: date | None = None) -> frozenset[int] | None:
        """Allowed arrival weekdays: the arrival day's season, else the global setting."""
        days = self._rules(arrival, today).arrival_days
        return days if days is not None else self.arrival_days

    def departure_days_for(self, arrival: date, today: date | None = None) -> frozenset[int] | None:
        """Allowed departure weekdays, also set by the season of the arrival day."""
        days = self._rules(arrival, today).departure_days
        return days if days is not None else self.departure_days

    def night_price(self, day: date) -> float | None:
        """Price of one night.

        A season price is used as is; the standard price gets the weekend
        surcharge on Friday and Saturday nights, rounded to whole euros.
        """
        season = self.season(day)
        if season is not None and season.per_night is not None:
            return season.per_night
        if self.standard is None:
            return None
        if self.weekend_pct and day.weekday() in _WEEKEND_NIGHTS:
            return float(round(self.standard * (1 + self.weekend_pct / 100)))
        return self.standard

    def promotion(self, night: date, today: date) -> Promotion | None:
        """The promotion a night booked today gets: the first active one that covers it."""
        return next((p for p in self.promotions if p.active(today) and p.covers(night)), None)

    def quote(self, arrival: date, departure: date, guests: int, today: date) -> dict[str, Any]:
        """Indicative price; raises RequestError("geen_prijs") when a night has none.

        `totaal` is the flexible rate. Within BALANCE_DAYS of arrival there is one
        rate only (`volledig_vooraf`). Otherwise, with a non-refundable rate configured,
        `tarieven` holds both; its discount covers the nights and the extra guests.
        The cleaning is always charged in full (it can be outsourced), and the
        tourist tax is never discounted. A promotion (`actiekorting`) takes its
        percentage off the night price of the nights it covers; the other
        discounts come on top of what is left.
        """
        nights = [arrival + timedelta(days=i) for i in range((departure - arrival).days)]
        per_night = [self.night_price(day) for day in nights]
        if any(p is None for p in per_night):
            raise RequestError("geen_prijs", 404)
        lodging = round(sum(p for p in per_night if p is not None), 2)
        # promo_off: for every rate; promo_full: only when everything is paid at once.
        promo_off = promo_full = 0.0
        promo_names: list[str] = []
        full_names: list[str] = []
        for night, price in zip(nights, per_night, strict=True):
            if price is None or (promo := self.promotion(night, today)) is None:
                continue
            names = full_names if promo.full_payment_only else promo_names
            if promo.full_payment_only:
                promo_full += price * promo.pct / 100
            else:
                promo_off += price * promo.pct / 100
            if promo.name and promo.name not in names:
                names.append(promo.name)
        promo_off, promo_full = round(promo_off, 2), round(promo_full, 2)
        extra = round(self.extra_guest * max(0, guests - self.included_guests) * len(nights), 2)
        discount = 0.0
        if len(nights) >= _WEEK and self.week_discount_pct:
            discount = round((lodging - promo_off + extra) * self.week_discount_pct / 100, 2)
        tax = round(self.tourist_tax * guests * len(nights), 2)
        total = round(lodging - promo_off + extra - discount + self.cleaning + tax, 2)
        result: dict[str, Any] = {
            "nachten": len(nights),
            "logies": lodging,
            "extra_gasten": extra,
            "weekkorting": discount,
            "schoonmaak": self.cleaning,
            "toeristenbelasting": tax,
            "totaal": total,
            "indicatief": True,
        }
        full_now = (arrival - today).days < BALANCE_DAYS
        if full_now and promo_full:
            # Paid in full anyway: the full-payment promotion counts too.
            promo_off = round(promo_off + promo_full, 2)
            promo_names += [n for n in full_names if n not in promo_names]
            result["totaal"] = round(total - promo_full, 2)
        if promo_off:
            result["actiekorting"] = promo_off
            result["actie"] = ", ".join(promo_names) or None
        if full_now:
            # Within 6 weeks the whole amount is due at once and cancelling costs it all:
            # flexible and non-refundable are the same thing, so there is no choice.
            result["volledig_vooraf"] = True
        elif (rate := self.non_refundable) is not None:
            pct, early = rate.discount_pct(today)
            off = round((lodging - promo_off - promo_full + extra - discount) * pct / 100, 2)
            non_refundable: dict[str, Any] = {
                "totaal": round(total - promo_full - off, 2),
                "korting_pct": pct,
                "korting": off,
            }
            if promo_full:
                non_refundable["actiekorting"] = promo_full
                non_refundable["actie"] = ", ".join(full_names) or None
            result["tarieven"] = {
                TARIFF_FLEXIBLE: {"totaal": total, "voorschot_pct": DEPOSIT_PCT},
                TARIFF_NON_REFUNDABLE: {
                    **non_refundable,
                    "vroegboek": early,
                    "vroegboek_tot": rate.early_until.isoformat()
                    if early and rate.early_until
                    else None,
                },
            }
        return result

    @staticmethod
    def tariff_total(price: dict[str, Any], tariff: str) -> float:
        """The total of the chosen rate in a quote."""
        if tariff == TARIFF_FLEXIBLE or "tarieven" not in price:
            return price["totaal"]
        return price["tarieven"][tariff]["totaal"]


def _month_day(value: Any) -> tuple[int, int] | date:
    text = str(value).strip()
    if _FULL_DATE.fullmatch(text):
        return date.fromisoformat(text)
    match = _MONTH_DAY.fullmatch(text)
    if not match:
        raise vol.Invalid("verwacht MM-DD of JJJJ-MM-DD")
    month, day = int(match.group(1)), int(match.group(2))
    date(2024, month, day)  # raises for 02-30 and the like (2024: 02-29 is fine)
    return month, day


def _checked_month_day(value: Any) -> tuple[int, int] | date:
    try:
        return _month_day(value)
    except ValueError as err:
        raise vol.Invalid("geen geldige datum") from err


def _full_date(value: Any) -> date:
    text = str(value).strip()
    if not _FULL_DATE.fullmatch(text):
        raise vol.Invalid("verwacht JJJJ-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as err:
        raise vol.Invalid("geen geldige datum") from err


def _check_season(season: dict[str, Any]) -> dict[str, Any]:
    start, end = season["van"], season["tot"]
    if isinstance(start, date) != isinstance(end, date):
        raise vol.Invalid("van en tot: allebei MM-DD of allebei JJJJ-MM-DD")
    if isinstance(start, date) and isinstance(end, date) and start > end:
        raise vol.Invalid("tot ligt vóór van")
    if ("kort" in season) != ("kort_vanaf_dagen" in season):
        raise vol.Invalid("kort en kort_vanaf_dagen horen samen")
    return season


_MONEY = vol.All(vol.Coerce(float), vol.Range(min=0, max=100000))
_PCT = vol.All(vol.Coerce(float), vol.Range(min=0, max=90))
_DAYS = vol.All([vol.In(WEEKDAYS)], vol.Length(min=1))
_MIN_NIGHTS = vol.All(vol.Coerce(int), vol.Range(min=1, max=60))
_SHORT = vol.Schema(
    {
        vol.Optional("min_nachten"): _MIN_NIGHTS,
        vol.Optional("aankomstdagen"): _DAYS,
        vol.Optional("vertrekdagen"): _DAYS,
    }
)
_SEASON = vol.All(
    vol.Schema(
        {
            vol.Required("van"): _checked_month_day,
            vol.Required("tot"): _checked_month_day,
            # Only a label for the owner (Kerst, Pinksteren); guests never see it.
            vol.Optional("naam"): vol.All(str, vol.Length(max=60)),
            vol.Optional("per_nacht"): _MONEY,
            vol.Optional("min_nachten"): _MIN_NIGHTS,
            # Overrule the global days for stays that start in this season.
            vol.Optional("aankomstdagen"): _DAYS,
            vol.Optional("vertrekdagen"): _DAYS,
            # Staged release: these rules instead, this many days before arrival.
            vol.Optional("kort_vanaf_dagen"): vol.All(vol.Coerce(int), vol.Range(min=0, max=365)),
            vol.Optional("kort"): _SHORT,
        }
    ),
    _check_season,
)
_NON_REFUNDABLE = vol.Schema(
    {
        vol.Required("korting_pct"): _PCT,
        vol.Optional("vroegboek"): {
            vol.Required("korting_pct"): _PCT,
            vol.Required("tot"): _full_date,
        },
    }
)


def _check_promo_period(period: dict[str, Any]) -> dict[str, Any]:
    if period["van"] > period["tot"]:
        raise vol.Invalid("actie: tot ligt vóór van")
    return period


def _check_promotion(promo: dict[str, Any]) -> dict[str, Any]:
    start, end = promo.get("boeken_van"), promo.get("boeken_tot")
    if start is not None and end is not None and start > end:
        raise vol.Invalid("actie: boeken tot ligt vóór boeken van")
    return promo


_PROMOTION = vol.All(
    vol.Schema(
        {
            vol.Optional("naam"): vol.All(str, vol.Length(max=60)),
            vol.Required("korting_pct"): vol.All(vol.Coerce(float), vol.Range(min=1, max=90)),
            # Bookings made in this window get it (both days included); none = always.
            vol.Optional("boeken_van"): _full_date,
            vol.Optional("boeken_tot"): _full_date,
            # Only for whoever pays everything at once (niet-annuleerbaar or within 6 weeks).
            vol.Optional("enkel_volledig_betaald", default=False): bool,
            # The nights it covers; `nachten` = weekday of the night (zo-do = midweek).
            vol.Required("verblijf"): vol.All(
                [
                    vol.All(
                        {
                            vol.Required("van"): _full_date,
                            vol.Required("tot"): _full_date,
                            vol.Optional("nachten"): _DAYS,
                        },
                        _check_promo_period,
                    )
                ],
                vol.Length(min=1),
            ),
        }
    ),
    _check_promotion,
)
_PRICES = vol.Schema(
    {
        vol.Optional("standaard"): _MONEY,
        vol.Optional("seizoenen", default=list): [_SEASON],
        vol.Optional("schoonmaak", default=0): _MONEY,
        vol.Optional("toeristenbelasting_pp_pn", default=0): _MONEY,
        vol.Optional("weekendtoeslag_pct", default=0): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=200)
        ),
        vol.Optional("extra_gast_pn", default=0): _MONEY,
        vol.Optional("inbegrepen_gasten", default=2): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=30)
        ),
        vol.Optional("weekkorting_pct", default=0): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=90)
        ),
        vol.Optional("niet_annuleerbaar"): _NON_REFUNDABLE,
        vol.Optional("acties", default=list): [_PROMOTION],
    }
)


def _check_period(period: dict[str, Any]) -> tuple[date, date]:
    if period["van"] > period["tot"]:
        raise vol.Invalid("tot ligt vóór van")
    return period["van"], period["tot"]


_PERIOD = vol.All({vol.Required("van"): _full_date, vol.Required("tot"): _full_date}, _check_period)


def _whatsapp_number(value: str) -> str:
    """+32 451 06 50 27 or 0032451065027 -> 32451065027 (what wa.me wants)."""
    digits = "".join(ch for ch in value if ch.isdigit())
    if value.strip().startswith("00"):
        digits = digits[2:]
    elif not value.strip().startswith("+"):
        raise vol.Invalid("zet het nummer met landcode, bv. +32 451 06 50 27")
    if not 8 <= len(digits) <= 15 or any(ch not in "0123456789+ -./()" for ch in value.strip()):
        raise vol.Invalid("geen geldig WhatsApp-nummer")
    return digits


_ORIGIN = r"^https://[a-z0-9-]+(\.[a-z0-9-]+)+(:[0-9]{1,5})?/?$"

_RENTAL = vol.Schema(
    {
        vol.Optional("min_nachten", default=2): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
        vol.Optional("max_personen", default=4): vol.All(vol.Coerce(int), vol.Range(min=1, max=30)),
        vol.Optional("termijn_uren", default=24): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=24 * 60)
        ),
        vol.Optional("maanden_vooruit", default=18): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=24)
        ),
        vol.Optional("aankomstdagen"): [vol.In(WEEKDAYS)],
        vol.Optional("vertrekdagen"): [vol.In(WEEKDAYS)],
        vol.Optional("prijzen", default=dict): _PRICES,
        # false: de site toont enkel de totaalprijs, alles inbegrepen.
        vol.Optional("toon_opsplitsing", default=True): bool,
        # E-mailadres op de website voor wie liever mailt dan het formulier gebruikt.
        vol.Optional("contact_email"): vol.All(str, vol.Strip, vol.Length(max=254), vol.Email()),
        # WhatsApp-nummer voor de chatknop op de website, met landcode (bv. +32 451 06 50 27).
        vol.Optional("contact_whatsapp"): vol.All(vol.Coerce(str), _whatsapp_number),
        # Websites elders (bv. https://hetzeemonster.be) die deze API mogen aanspreken.
        vol.Optional("websites", default=list): [vol.All(str, vol.Lower, vol.Match(_ORIGIN))],
        # Eerst via de eigen site verkopen: Airbnb-/Booking-blokkades tellen hier niet.
        vol.Optional("eigen_verkoop", default=list): [_PERIOD],
        # Cloudflare Turnstile tegen spam: sleutels uit het Cloudflare-dashboard.
        vol.Optional("turnstile"): {
            vol.Required("site_key"): vol.All(str, vol.Strip, vol.Length(min=10, max=100)),
            vol.Required("secret"): vol.All(str, vol.Strip, vol.Length(min=10, max=200)),
        },
    }
)


def parse_rental(raw: Any) -> tuple[RentalConfig, list[Problem]]:
    """Read the `verhuur:` section; absent means the website API is off."""
    if raw is None:
        return RentalConfig(), []
    try:
        data = _RENTAL(raw)
    except vol.Invalid as err:
        return RentalConfig(), [
            Problem("rental_invalid", "rental_invalid", {"error": str(err)[:200]})
        ]
    prices = data["prijzen"]
    non_refundable = None
    if (rate := prices.get("niet_annuleerbaar")) is not None:
        early = rate.get("vroegboek") or {}
        non_refundable = NonRefundable(
            pct=rate["korting_pct"],
            early_pct=early.get("korting_pct"),
            early_until=early.get("tot"),
        )
    return (
        RentalConfig(
            enabled=True,
            min_nights=data["min_nachten"],
            max_guests=data["max_personen"],
            lead_hours=data["termijn_uren"],
            months_ahead=data["maanden_vooruit"],
            arrival_days=_weekdays(data.get("aankomstdagen")),
            departure_days=_weekdays(data.get("vertrekdagen")),
            standard=prices.get("standaard"),
            seasons=tuple(
                Season(
                    s["van"],
                    s["tot"],
                    s.get("per_nacht"),
                    s.get("min_nachten"),
                    _weekdays(s.get("aankomstdagen")),
                    _weekdays(s.get("vertrekdagen")),
                    s.get("kort_vanaf_dagen"),
                    _short_rules(s.get("kort")),
                )
                for s in prices["seizoenen"]
            ),
            cleaning=prices["schoonmaak"],
            tourist_tax=prices["toeristenbelasting_pp_pn"],
            weekend_pct=prices["weekendtoeslag_pct"],
            included_guests=prices["inbegrepen_gasten"],
            extra_guest=prices["extra_gast_pn"],
            week_discount_pct=prices["weekkorting_pct"],
            non_refundable=non_refundable,
            promotions=tuple(
                Promotion(
                    pct=a["korting_pct"],
                    periods=tuple(
                        PromoPeriod(v["van"], v["tot"], _weekdays(v.get("nachten")))
                        for v in a["verblijf"]
                    ),
                    name=a.get("naam"),
                    book_from=a.get("boeken_van"),
                    book_until=a.get("boeken_tot"),
                    full_payment_only=a["enkel_volledig_betaald"],
                )
                for a in prices["acties"]
            ),
            show_breakdown=data["toon_opsplitsing"],
            contact_email=data.get("contact_email"),
            contact_whatsapp=data.get("contact_whatsapp"),
            origins=frozenset(o.rstrip("/") for o in data["websites"]),
            own_sale=tuple(data["eigen_verkoop"]),
            turnstile_site_key=(data.get("turnstile") or {}).get("site_key"),
            turnstile_secret=(data.get("turnstile") or {}).get("secret"),
        ),
        [],
    )


def _weekdays(days: list[str] | None) -> frozenset[int] | None:
    return frozenset(WEEKDAYS.index(d) for d in days) if days else None


def _short_rules(raw: dict[str, Any] | None) -> StayRules | None:
    if raw is None:
        return None
    return StayRules(
        raw.get("min_nachten"),
        _weekdays(raw.get("aankomstdagen")),
        _weekdays(raw.get("vertrekdagen")),
    )


# --- requests ------------------------------------------------------------------------------


def _one_line(max_len: int) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        text = " ".join(str(value).split())
        if not 1 <= len(text) <= max_len:
            raise vol.Invalid("lengte")
        return text

    return check


def _iso_date(value: Any) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as err:
        raise vol.Invalid("datum") from err


REQUEST_SCHEMA = vol.Schema(
    {
        vol.Required("naam"): vol.All(_one_line(80), vol.Length(min=2)),
        vol.Required("email"): vol.All(_one_line(254), vol.Match(_EMAIL)),
        vol.Required("telefoon"): vol.All(_one_line(30), vol.Match(_PHONE)),
        vol.Required("personen"): vol.All(int, vol.Range(min=1, max=30)),
        vol.Required("aankomst"): _iso_date,
        vol.Required("vertrek"): _iso_date,
        vol.Optional("bericht", default=""): vol.All(str, vol.Length(max=1000)),
        vol.Optional("babybedje", default=False): bool,
        vol.Optional("tarief", default=TARIFF_FLEXIBLE): vol.In(
            [TARIFF_FLEXIBLE, TARIFF_NON_REFUNDABLE]
        ),
        # Honeypot: hidden on the page, so only bots fill it in.
        vol.Optional("website", default=""): vol.All(str, vol.Length(max=200)),
        # Cloudflare Turnstile token, when the site uses it.
        vol.Optional("turnstile", default=""): vol.All(str, vol.Length(max=4096)),
    }
)


@dataclass(slots=True)
class _Limiter:
    per_ip: dict[str, deque[datetime]] = field(default_factory=dict)
    total: deque[datetime] = field(default_factory=deque)

    def allow(self, ip: str, now: datetime) -> bool:
        hits = self.per_ip.setdefault(ip, deque())
        while hits and now - hits[0] >= timedelta(hours=1):
            hits.popleft()
        while self.total and now - self.total[0] >= timedelta(days=1):
            self.total.popleft()
        if len(hits) >= REQUESTS_PER_IP_HOUR or len(self.total) >= REQUESTS_PER_DAY:
            return False
        hits.append(now)
        self.total.append(now)
        return True


@dataclass(frozen=True, slots=True)
class WebsiteSettings:
    """Times and the option lifetime, from the options flow."""

    check_in: time
    check_out: time
    option_lifetime: timedelta


class RequestError(Exception):
    """A request the website should refuse; `error` is the code in the JSON reply."""

    def __init__(self, error: str, status: int = 400, **details: Any) -> None:
        """Remember the reply; `details` go into the JSON next to `error`."""
        super().__init__(error)
        self.error = error
        self.status = status
        self.details = details

    def reply(self) -> dict[str, Any]:
        """The JSON body."""
        return {"error": self.error, **self.details}


class Website:
    """Availability, prices and requests."""

    def __init__(
        self,
        hass: HomeAssistant,
        io: CalendarIO,
        settings: WebsiteSettings,
        config: Callable[[], RentalConfig],
    ) -> None:
        """`config` returns the current `verhuur:` section (it reloads with the file)."""
        self.hass = hass
        self.io = io
        self.settings = settings
        self._config = config
        self._limiter = _Limiter()

    @property
    def config(self) -> RentalConfig:
        """The current rental settings."""
        return self._config()

    async def _stays(self) -> list[occupancy.Stay]:
        return occupancy.stays(await self.io.events(*occupancy.window(dt_util.now())))

    # --- read ------------------------------------------------------------------------------

    async def async_availability(self, first: date | None, end: date | None) -> dict[str, Any]:
        """Busy nights as date ranges, and the rules the form needs; no guest data."""
        config = self.config
        today = dt_util.now().date()
        horizon = _add_months(today, config.months_ahead)
        first = max(first or today, today)
        end = min(end or horizon, horizon)
        ranges = [
            (max(a, first), min(b, end))
            for a, b in config.busy(await self._stays())
            if b > first and a < end
        ]
        return {
            "bezet": [[a.isoformat(), b.isoformat()] for a, b in ranges],
            "van": first.isoformat(),
            "tot": end.isoformat(),
            "min_nachten": config.min_nights,
            "max_personen": config.max_guests,
            "termijn_uren": config.lead_hours,
            "aankomstdagen": day_names(config.arrival_days),
            "vertrekdagen": day_names(config.departure_days),
            "seizoenen": [_season_rules(s) for s in config.seasons if _has_rules(s)],
            "tarieven": [TARIFF_FLEXIBLE, TARIFF_NON_REFUNDABLE]
            if config.non_refundable
            else [TARIFF_FLEXIBLE],
            "toon_opsplitsing": config.show_breakdown,
            "contact_email": config.contact_email,
            "contact_whatsapp": config.contact_whatsapp,
            "turnstile": config.turnstile_site_key,
            "inchecken": self.settings.check_in.strftime("%H:%M"),
            "uitchecken": self.settings.check_out.strftime("%H:%M"),
            **self._calendar(config, ranges, first, end),
        }

    def _calendar(
        self,
        config: RentalConfig,
        ranges: list[tuple[date, date]],
        first: date,
        end: date,
    ) -> dict[str, Any]:
        """Per day from `first` to `end`: is the night free, can a stay start, which rules.

        The site draws its calendar from this, so it never needs the season logic:
        `aankomst[i]` is "" when a stay can start that day, else why not (bezet,
        te_laat, aankomstdag, te_kort: no allowed stay fits before the next busy
        night). `regel[i]` points into `regels`, the rules for a stay starting then;
        a departure is valid when it keeps to them and every night between is free.
        """
        now = dt_util.now()
        today = now.date()
        tz = dt_util.get_default_time_zone()
        lead = timedelta(hours=config.lead_hours)
        count = (end - first).days
        free = [True] * count
        for a, b in ranges:
            for i in range(max(0, (a - first).days), min(count, (b - first).days)):
                free[i] = False
        # Days from i to the next busy night (or the horizon).
        run = [0] * (count + 1)
        for i in range(count - 1, -1, -1):
            run[i] = run[i + 1] + 1 if free[i] else 0
        rules: list[dict[str, Any]] = []
        index: dict[tuple[Any, ...], int] = {}
        reasons: list[str] = []
        rule_of: list[int] = []
        for i in range(count):
            day = first + timedelta(days=i)
            minimum = config.min_nights_for(day, today)
            departs = config.departure_days_for(day, today)
            arrives = config.arrival_days_for(day, today)
            key = (minimum, arrives, departs)
            if key not in index:
                index[key] = len(rules)
                rules.append(
                    {
                        "min_nachten": minimum,
                        "aankomstdagen": day_names(arrives),
                        "vertrekdagen": day_names(departs),
                    }
                )
            rule_of.append(index[key])
            if not free[i]:
                reasons.append("bezet")
            elif datetime.combine(day, self.settings.check_in, tz) - now < lead:
                reasons.append("te_laat")
            elif arrives is not None and day.weekday() not in arrives:
                reasons.append("aankomstdag")
            elif not any(
                departs is None or (day + timedelta(days=n)).weekday() in departs
                for n in range(minimum, min(run[i], MAX_STAY_NIGHTS) + 1)
            ):
                reasons.append("te_kort")
            else:
                reasons.append("")
        return {
            "dagen": {
                "nacht_vrij": "".join("1" if f else "0" for f in free),
                "aankomst": reasons,
                "regel": rule_of,
            },
            "regels": rules,
        }

    def price(self, arrival: date, departure: date, guests: int) -> dict[str, Any]:
        """Indicative price; raises RequestError."""
        self._check_stay(arrival, departure, guests, check_lead=False)
        return self.config.quote(arrival, departure, guests, dt_util.now().date())

    def _check_stay(
        self, arrival: date, departure: date, guests: int, *, check_lead: bool = True
    ) -> None:
        config = self.config
        now = dt_util.now()
        nights = (departure - arrival).days
        if nights < 1 or nights > MAX_STAY_NIGHTS:
            raise RequestError("datums")
        today = now.date()
        if nights < config.min_nights_for(arrival, today):
            raise RequestError("te_kort")
        if not 1 <= guests <= config.max_guests:
            raise RequestError("personen")
        if departure > _add_months(now.date(), config.months_ahead):
            raise RequestError("te_ver")
        if arrival < now.date():
            raise RequestError("verleden")
        if check_lead:
            tz = dt_util.get_default_time_zone()
            if datetime.combine(arrival, self.settings.check_in, tz) - now < timedelta(
                hours=config.lead_hours
            ):
                raise RequestError("te_laat")
        allowed = config.arrival_days_for(arrival, today)
        if allowed is not None and arrival.weekday() not in allowed:
            raise RequestError("aankomstdag", aankomstdagen=day_names(allowed))
        allowed = config.departure_days_for(arrival, today)
        if allowed is not None and departure.weekday() not in allowed:
            raise RequestError("vertrekdag", vertrekdagen=day_names(allowed))

    # --- requests ----------------------------------------------------------------------------

    async def async_request(
        self, body: dict[str, Any], ip: str, country: str | None = None
    ) -> dict[str, Any]:
        """Turn a validated request into an option; raises RequestError.

        `country` is Cloudflare's CF-IPCountry header, when the site runs behind it.
        """
        now = dt_util.now()
        if body["website"]:
            return {"status": md.STATUS_OPTION}  # a bot: pretend it worked
        if not self._limiter.allow(ip, now):
            raise RequestError("te_veel_aanvragen", 429)
        checked = await self._async_turnstile(body["turnstile"], ip)
        arrival, departure = body["aankomst"], body["vertrek"]
        tariff = body["tarief"]
        self._check_stay(arrival, departure, body["personen"])
        if tariff == TARIFF_NON_REFUNDABLE and self.config.non_refundable is None:
            raise RequestError("tarief")
        try:
            price = self.price(arrival, departure, body["personen"])
        except RequestError:
            price = None
        if price and price.get("volledig_vooraf"):
            tariff = TARIFF_FLEXIBLE  # one rate within 6 weeks: no discount, all due at once
        amount = RentalConfig.tariff_total(price, tariff) if price else None
        tz = dt_util.get_default_time_zone()
        start = datetime.combine(arrival, self.settings.check_in, tz)
        end = datetime.combine(departure, self.settings.check_out, tz)
        email = body["email"].casefold()
        country = (country or "").strip().upper()[:2] or None
        if country is not None and not country.isalnum():
            country = None
        notes = risk.warnings(
            email=email, phone=body["telefoon"], arrival=arrival, today=now.date(), country=country
        )
        if checked is None:
            notes.append("spamcontrole niet bereikbaar")
        async with self.io.lock:
            try:
                all_stays = await self._stays()
            except CalendarUnavailable as err:
                raise RequestError("niet_beschikbaar", 503) from err
            options = [s for s in all_stays if s.is_option]
            if len(options) >= OPEN_REQUESTS_MAX or (
                sum(s.meta.get(md.EMAIL, "").casefold() == email for s in options)
                >= OPEN_REQUESTS_PER_EMAIL
            ):
                raise RequestError("te_veel_aanvragen", 429)
            if not self.config.is_free(all_stays, arrival, departure):
                raise RequestError("bezet", 409)
            description = _quoted(body["bericht"])
            description = md.write(
                description,
                {
                    md.SOURCE: "website",
                    md.STATUS: md.STATUS_OPTION,
                    md.GUESTS: str(body["personen"]),
                    md.EMAIL: body["email"],
                    md.PHONE: body["telefoon"],
                    md.REQUESTED: dt_util.utcnow().isoformat(timespec="seconds"),
                    md.TARIFF: tariff,
                    md.AMOUNT: _amount(amount),
                    md.COT: "ja" if body["babybedje"] else None,
                    md.COUNTRY: country,
                    md.WARNINGS: "; ".join(notes) or None,
                    md.PROMOTION: _promotion_note(price, tariff),
                },
            )
            try:
                await self.io.create(f"{body['naam']} (website)", start, end, description)
            except CalendarUnavailable as err:
                raise RequestError("niet_beschikbaar", 503) from err
        expires = dt_util.utcnow() + self.settings.option_lifetime
        self.hass.bus.async_fire(
            EVENT_REQUEST,
            {
                "naam": body["naam"],
                "email": body["email"],
                "telefoon": body["telefoon"],
                "personen": body["personen"],
                "aankomst": start.isoformat(),
                "vertrek": end.isoformat(),
                "bericht": body["bericht"],
                "babybedje": body["babybedje"],
                "land": country or "",
                "let_op": "; ".join(notes),
                "prijs": amount,
                "tarief": tariff,
                "vervalt": dt_util.as_local(expires).isoformat(),
            },
        )
        persistent_notification.async_create(
            self.hass,
            f"{body['naam']}, {body['personen']} personen, {arrival:%d-%m-%Y} tot "
            f"{departure:%d-%m-%Y}, tarief {_TARIFF_LABEL[tariff]}"
            + (f" (€ {_amount(amount)})" if amount is not None else "")
            + (", babybedje gevraagd" if body["babybedje"] else "")
            + (f". ⚠ Let op: {'; '.join(notes)}" if notes else "")
            + ". Bevestigen of weigeren: open de afspraak in de kalender Gasten en zet in de "
            "beschrijving `status: bevestigd` of `status: geweigerd` (binnen een minuut verwerkt), "
            "of gebruik de acties gastpagina.bevestig / gastpagina.weiger.",
            title="Nieuwe aanvraag via de website",
            notification_id=f"{DOMAIN}_request_{arrival:%Y%m%d}_{email[:20]}",
        )
        return {
            "status": md.STATUS_OPTION,
            "nachten": (departure - arrival).days,
            "prijs": price,
            "tarief": tariff,
            "bedrag": amount,
        }

    async def _async_turnstile(self, token: str, ip: str) -> bool | None:
        """Check the Turnstile token with Cloudflare; raises RequestError when it fails.

        True: passed (or Turnstile is off). None: Cloudflare could not be reached; the
        request goes through with a warning rather than losing a real guest.
        """
        secret = self.config.turnstile_secret
        if not secret:
            return True
        if not token:
            raise RequestError("controle")
        data = {"secret": secret, "response": token}
        if ip and ip != "unknown":
            data["remoteip"] = ip
        try:
            async with async_get_clientsession(self.hass).post(
                TURNSTILE_VERIFY, data=data, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                result = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Turnstile could not be checked: %s", err)
            return None
        if not isinstance(result, dict) or result.get("success") is not True:
            codes = result.get("error-codes") if isinstance(result, dict) else None
            _LOGGER.info("Turnstile refused a request: %s", codes)
            raise RequestError("controle")
        return True

    async def _find_option(self, query: str) -> occupancy.Stay:
        wanted = query.strip().casefold()
        matches = [
            s
            for s in await self._stays()
            if s.is_option
            and wanted in ((s.event.uid or "").casefold(), s.event.summary.strip().casefold())
        ]
        if not matches:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="request_not_found",
                translation_placeholders={"booking": query},
            )
        if len(matches) > 1:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="booking_ambiguous",
                translation_placeholders={"booking": query},
            )
        return matches[0]

    async def async_confirm(self, query: str) -> dict[str, Any]:
        """The owner accepts: the option becomes a booking (the code follows)."""
        async with self.io.lock:
            stay = await self._find_option(query)
            await self._write_confirmed(stay)
        return self._confirmed(stay)

    async def async_reject(self, query: str, reason: str | None = None) -> dict[str, Any]:
        """The owner declines: the option goes, the nights are free again."""
        async with self.io.lock:
            stay = await self._find_option(query)
            await self.io.delete(stay.event)
        return self._rejected(stay, reason)

    async def async_calendar_decisions(self) -> int:
        """Handle requests the owner decided on in the calendar itself; returns how many.

        In the event's description `status: optie` becomes `status: bevestigd` (or ja, ok)
        or `status: geweigerd` (or nee); an optional `reden:` line goes to the guest.
        """
        now = dt_util.utcnow()
        confirmed: list[occupancy.Stay] = []
        rejected: list[occupancy.Stay] = []
        async with self.io.lock:
            for stay in await self._stays():
                decision = md.decision(stay.meta)
                if decision == md.DECISION_REJECT:
                    await self.io.delete(stay.event)
                    rejected.append(stay)
                elif decision == md.DECISION_CONFIRM:
                    requested = dt_util.parse_datetime(stay.meta.get(md.REQUESTED, ""))
                    window = self.settings.option_lifetime + timedelta(days=1)
                    if requested is None or now - requested > window:
                        continue  # confirmed long ago, before bevestigd_op existed
                    await self._write_confirmed(stay)
                    confirmed.append(stay)
        for stay in confirmed:
            self._confirmed(stay)
        for stay in rejected:
            self._rejected(stay, stay.meta.get(md.REASON))
        return len(confirmed) + len(rejected)

    async def _write_confirmed(self, stay: occupancy.Stay) -> None:
        await self.io.update(
            stay.event,
            description=md.write(
                stay.event.description,
                {
                    md.STATUS: md.STATUS_CONFIRMED,
                    md.CONFIRMED_AT: dt_util.utcnow().isoformat(timespec="seconds"),
                },
            ),
        )

    def _confirmed(self, stay: occupancy.Stay) -> dict[str, Any]:
        data = self._public(stay)
        self.hass.bus.async_fire(EVENT_REQUEST_CONFIRMED, data)
        persistent_notification.async_dismiss(self.hass, self._notification_id(stay))
        return data

    def _rejected(self, stay: occupancy.Stay, reason: str | None) -> dict[str, Any]:
        data = {**self._public(stay), "reden": reason or ""}
        self.hass.bus.async_fire(EVENT_REQUEST_REJECTED, data)
        persistent_notification.async_dismiss(self.hass, self._notification_id(stay))
        return data

    def _public(self, stay: occupancy.Stay) -> dict[str, Any]:
        return {
            "naam": stay.event.summary.removesuffix(" (website)"),
            "email": stay.meta.get(md.EMAIL, ""),
            "telefoon": stay.meta.get(md.PHONE, ""),
            "personen": stay.meta.get(md.GUESTS, ""),
            "aankomst": dt_util.as_local(stay.event.start_datetime_local).isoformat(),
            "vertrek": dt_util.as_local(stay.event.end_datetime_local).isoformat(),
            "tarief": stay.meta.get(md.TARIFF, ""),
            "bedrag": stay.meta.get(md.AMOUNT, ""),
            "babybedje": md.wants_cot(stay.meta),
        }

    @staticmethod
    def _notification_id(stay: occupancy.Stay) -> str:
        email = stay.meta.get(md.EMAIL, "").casefold()
        return f"{DOMAIN}_request_{stay.first:%Y%m%d}_{email[:20]}"

    async def async_expire(self) -> int:
        """Remove options older than their lifetime; returns how many."""
        now = dt_util.utcnow()
        expired: list[occupancy.Stay] = []
        async with self.io.lock:
            for stay in await self._stays():
                if not stay.is_option:
                    continue
                requested = dt_util.parse_datetime(stay.meta.get(md.REQUESTED, ""))
                if requested is None or now - requested < self.settings.option_lifetime:
                    continue
                await self.io.delete(stay.event)
                expired.append(stay)
        for stay in expired:
            data = self._public(stay)
            self.hass.bus.async_fire(EVENT_REQUEST_EXPIRED, data)
            persistent_notification.async_dismiss(self.hass, self._notification_id(stay))
            persistent_notification.async_create(
                self.hass,
                f"De aanvraag van {data['naam']} ({stay.first:%d-%m-%Y}) is vervallen; "
                "de nachten zijn weer vrij.",
                title="Aanvraag vervallen",
                notification_id=f"{DOMAIN}_expired_{stay.key}",
            )
        return len(expired)

    async def async_cleanup(self) -> int:
        """Remove guests' personal data some weeks after they left; returns how many."""
        now = dt_util.now()
        cutoff = now - timedelta(days=PERSONAL_DATA_DAYS)
        cleaned = 0
        async with self.io.lock:
            events = await self.io.events(now - timedelta(days=800), cutoff)
            for event in events:
                if event.end_datetime_local > cutoff:
                    continue
                meta = md.read(event.description)
                source = meta.get(md.SOURCE, "").casefold()
                personal = [k for k in md.PERSONAL if k in meta]
                summary: str | None = None
                if source in ("website", "facebook") and not event.summary.startswith("Boeking ("):
                    summary = f"Boeking ({source})"
                elif (phone := meta.get(md.PHONE4)) and phone in event.summary:
                    summary = source.capitalize() or "Boeking"
                if not personal and summary is None:
                    continue
                await self.io.update(
                    event,
                    summary=summary,
                    description=md.write(event.description, dict.fromkeys(personal)),
                )
                cleaned += 1
        return cleaned

    def open_requests(self, all_stays: list[occupancy.Stay]) -> int:
        """Options waiting for the owner."""
        return sum(s.is_option for s in all_stays)


_TARIFF_LABEL: Final = {TARIFF_FLEXIBLE: "flexibel", TARIFF_NON_REFUNDABLE: "niet-annuleerbaar"}


def _has_rules(season: Season) -> bool:
    return bool(season.min_nights or season.arrival_days or season.departure_days or season.short)


def _season_rules(season: Season) -> dict[str, Any]:
    start, end = season.labels()
    short = season.short
    return {
        "van": start,
        "tot": end,
        "min_nachten": season.min_nights,
        "aankomstdagen": day_names(season.arrival_days),
        "vertrekdagen": day_names(season.departure_days),
        "kort_vanaf_dagen": season.short_from_days,
        "kort": {
            "min_nachten": short.min_nights,
            "aankomstdagen": day_names(short.arrival_days),
            "vertrekdagen": day_names(short.departure_days),
        }
        if short
        else None,
    }


def _promotion_note(price: dict[str, Any] | None, tariff: str) -> str | None:
    """`Airbnb Days (-€ 45.90)` when the chosen rate holds a promotion discount."""
    if not price:
        return None
    off = price.get("actiekorting") or 0.0
    names = [price["actie"]] if price.get("actie") else []
    rate = (price.get("tarieven") or {}).get(tariff) or {}
    if tariff == TARIFF_NON_REFUNDABLE and rate.get("actiekorting"):
        off += rate["actiekorting"]
        names += [rate["actie"]] if rate.get("actie") else []
    if not off:
        return None
    return f"{', '.join(names) or 'actiekorting'} (-€ {_amount(round(off, 2))})"


def _amount(value: float | None) -> str | None:
    """An amount for the calendar: `1234.5` → `1234.50`; None stays None."""
    return None if value is None else f"{value:.2f}"


def _quoted(message: str) -> str:
    """The guest's message, each line quoted so it can never pass for metadata or a code."""
    lines = [" ".join(line.split()) for line in message.splitlines()]
    return "\n".join(f"> {line}" for line in lines if line)[:1200]


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    for last in (31, 30, 29, 28):
        try:
            return date(year, month, min(day.day, last))
        except ValueError:
            continue
    return day  # unreachable
