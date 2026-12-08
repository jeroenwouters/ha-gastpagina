"""Payment QR code (EPC/SEPA "GiroCode") for the confirmation mail.

Belgian and other European banking apps read it: scanning fills in the
beneficiary, IBAN, amount and message. The PNG goes to the media folder,
which is not served without a login and which notify.smtp may attach from.
"""

from __future__ import annotations

from pathlib import Path
import re
import secrets
import time

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN

KEEP_SECONDS = 7 * 24 * 3600
_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")


def clean_iban(value: str) -> str:
    """`be71 0961 2345 6769` → `BE71096123456769`, checked with mod 97."""
    iban = re.sub(r"\s+", "", value or "").upper()
    if not _IBAN.match(iban):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="iban_invalid")
    digits = "".join(str(int(c, 36)) for c in iban[4:] + iban[:4])
    if int(digits) % 97 != 1:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="iban_invalid")
    return iban


def payload(name: str, iban: str, amount: float, text: str) -> str:
    """The EPC069-12 text, version 002, UTF-8, no BIC (allowed inside the EEA)."""
    name = " ".join(name.split())[:70]
    text = " ".join(text.split())[:140]
    if not name or not 0.01 <= amount <= 999999999.99:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="qr_invalid")
    return "\n".join(
        ["BCD", "002", "1", "SCT", "", name, clean_iban(iban), f"EUR{amount:.2f}", "", "", text]
    )


def folder(hass: HomeAssistant) -> Path:
    """Where the codes go: <media>/gastpagina (allowed for notify attachments)."""
    media = hass.config.media_dirs.get("local") or hass.config.path("media")
    return Path(media) / DOMAIN


def write_png(directory: Path, data: str) -> Path:
    """Write the code with a random name; drop codes older than a week. Blocking."""
    import segno  # noqa: PLC0415 (only needed here, keeps startup light)

    directory.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - KEEP_SECONDS
    for old in directory.glob("betaal-*.png"):
        if old.stat().st_mtime < cutoff:
            old.unlink(missing_ok=True)
    path = directory / f"betaal-{secrets.token_hex(8)}.png"
    segno.make(data, error="m", micro=False, encoding="utf-8").save(
        path, kind="png", scale=6, border=4
    )
    return path


async def async_make(
    hass: HomeAssistant, name: str, iban: str, amount: float, text: str
) -> dict[str, str]:
    """Make the code; the answer is what an automation needs for notify.smtp."""
    data = payload(name, iban, amount, text)
    path = await hass.async_add_executor_job(write_png, folder(hass), data)
    return {"pad": str(path), "bestand": path.name, "cid": f"cid:{path.name}"}
