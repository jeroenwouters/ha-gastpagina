"""Payment QR code for the confirmation mail."""

from __future__ import annotations

from pathlib import Path

from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.gastpagina import paymentqr
from custom_components.gastpagina.const import DOMAIN

from .conftest import Harness

IBAN = "BE71 0961 2345 6769"  # the example number from the Belgian IBAN docs


def test_payload_follows_epc() -> None:
    text = paymentqr.payload("  Jan   Peeters ", IBAN, 123.4, "Peeters 03/04/2027")
    assert text.split("\n") == [
        "BCD",
        "002",
        "1",
        "SCT",
        "",
        "Jan Peeters",
        "BE71096123456769",
        "EUR123.40",
        "",
        "",
        "Peeters 03/04/2027",
    ]


@pytest.mark.parametrize("iban", ["BE71 0961 2345 6768", "XX", "", "BE7109612345676"])
def test_wrong_iban_is_refused(iban: str) -> None:
    with pytest.raises(ServiceValidationError):
        paymentqr.payload("Jan", iban, 10, "")


@pytest.mark.parametrize(("name", "amount"), [("", 10), ("Jan", 0), ("Jan", -5)])
def test_name_and_amount_are_needed(name: str, amount: float) -> None:
    with pytest.raises(ServiceValidationError):
        paymentqr.payload(name, IBAN, amount, "")


async def test_service_writes_a_png_in_the_media_folder(harness: Harness, tmp_path: Path) -> None:
    harness.hass.config.media_dirs = {"local": str(tmp_path / "media")}
    answer = await harness.hass.services.async_call(
        DOMAIN,
        "betaal_qr",
        {"naam": "Jan Peeters", "iban": IBAN, "bedrag": "381.6", "mededeling": "Peeters 04/01"},
        blocking=True,
        return_response=True,
    )
    path = Path(answer["pad"])
    assert path.parent == tmp_path / "media" / DOMAIN
    head = await harness.hass.async_add_executor_job(path.read_bytes)
    assert head.startswith(b"\x89PNG")
    assert answer["cid"] == f"cid:{path.name}"
