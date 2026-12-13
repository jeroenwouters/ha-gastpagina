"""Warning signs on a website request, for the owner to weigh (nothing is refused here).

A person filling in the form by hand gets past every bot check, so the owner sees
short notes instead: `let_op: last minute; telefoon NL, bezoeker uit NG`.
"""

from __future__ import annotations

from datetime import date
from typing import Final

LAST_MINUTE_DAYS: Final = 3

# Where a phone number points, from its prefix (international form).
_PREFIXES: Final = {
    "32": "BE",
    "31": "NL",
    "33": "FR",
    "49": "DE",
    "352": "LU",
    "44": "GB",
    "41": "CH",
    "43": "AT",
    "34": "ES",
    "39": "IT",
    "351": "PT",
    "353": "IE",
    "45": "DK",
    "46": "SE",
    "47": "NO",
    "48": "PL",
    "1": "US",
}

# Visitors from these countries are usual for a stay at the Belgian coast.
USUAL_COUNTRIES: Final = frozenset(
    {"BE", "NL", "FR", "DE", "LU", "GB", "CH", "AT", "DK", "SE", "NO", "IE", "ES", "IT", "PT", "PL"}
)

# Throw-away mailboxes: the address stops working after a few hours.
DISPOSABLE_DOMAINS: Final = frozenset(
    {
        "10minutemail.com",
        "dispostable.com",
        "emailondeck.com",
        "fakeinbox.com",
        "getnada.com",
        "guerrillamail.com",
        "guerrillamail.net",
        "maildrop.cc",
        "mailinator.com",
        "mailnesia.com",
        "mintemail.com",
        "mohmal.com",
        "sharklasers.com",
        "spamgourmet.com",
        "temp-mail.org",
        "tempmail.com",
        "tempmail.net",
        "throwawaymail.com",
        "trashmail.com",
        "yopmail.com",
    }
)


def phone_country(phone: str) -> str | None:
    """BE, NL, ... from the number; None when it cannot be told."""
    text = phone.strip()
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("+") or text.startswith("00"):
        if text.startswith("00"):
            digits = digits[2:]
        for length in (3, 2, 1):
            if (country := _PREFIXES.get(digits[:length])) is not None:
                return country
        return "?"
    # National form: Belgian mobiles are 04xx xx xx xx (10 digits), other Belgian
    # numbers 0x xxx xx xx (9 digits); Dutch numbers are 10 digits, mobiles 06.
    if digits.startswith("04") and len(digits) == 10:
        return "BE"
    if digits.startswith("0") and len(digits) == 9:
        return "BE"
    if digits.startswith("06") and len(digits) == 10:
        return "NL"
    return None


def warnings(
    *, email: str, phone: str, arrival: date, today: date, country: str | None
) -> list[str]:
    """Short notes, in Dutch, on what is unusual about this request."""
    notes: list[str] = []
    if (arrival - today).days <= LAST_MINUTE_DAYS:
        notes.append("last minute")
    domain = email.rpartition("@")[2].strip().casefold()
    if domain in DISPOSABLE_DOMAINS:
        notes.append("wegwerp-mailadres")
    country = (country or "").strip().upper() or None
    if country == "T1":
        notes.append("bezoeker via Tor")
        country = None
    elif country == "XX":
        country = None
    by_phone = phone_country(phone)
    if by_phone == "?":
        notes.append("onbekende landcode")
    elif country and by_phone and by_phone != country:
        notes.append(f"telefoon {by_phone}, bezoeker uit {country}")
    if country and country not in USUAL_COUNTRIES:
        note = f"bezoeker uit {country}"
        if not any(note in n for n in notes):
            notes.append(note)
    return notes
