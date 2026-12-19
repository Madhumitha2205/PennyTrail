"""Unit tests for financial data normalization helpers."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.services.normalization import (
    normalize_amount_to_paise,
    normalize_counterparty_name,
    normalize_currency,
    normalize_date,
    normalize_reference,
)


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("2026-01-19", date(2026, 1, 19)),
        (" 2026/01/19 ", date(2026, 1, 19)),
        ("19-01-2026", date(2026, 1, 19)),
        ("19/01/2026", date(2026, 1, 19)),
        ("19-Jan-2026", date(2026, 1, 19)),
        ("19 Jan 2026", date(2026, 1, 19)),
        ("19 January 2026", date(2026, 1, 19)),
        ("20260119", date(2026, 1, 19)),
        ("2026-01-19T14:30:00Z", date(2026, 1, 19)),
        ("2026-01-19T14:30:00+05:30", date(2026, 1, 19)),
        (date(2026, 1, 19), date(2026, 1, 19)),
        (datetime(2026, 1, 19, 9, 15, tzinfo=timezone.utc), date(2026, 1, 19)),
    ],
)
def test_normalize_date_valid_formats(raw_value: object, expected: date) -> None:
    assert normalize_date(raw_value) == expected


@pytest.mark.parametrize(
    "bad_value",
    [
        "",
        "   ",
        None,
        "2026-02-30",
        "2026-13-01",
        "not-a-date",
        12345,
        True,
    ],
)
def test_normalize_date_rejects_invalid_values(bad_value: object) -> None:
    with pytest.raises(ValueError):
        normalize_date(bad_value)


def test_normalize_counterparty_name_handles_synthetic_variants() -> None:
    assert normalize_counterparty_name("Kaveri Office Supplies Pvt Ltd") == (
        normalize_counterparty_name("KAVERI OFFICE SUPPLIES PRIVATE LIMITED")
    )
    assert normalize_counterparty_name("Kaveri Office Supplies Pvt Ltd") == (
        normalize_counterparty_name("Kaveri Off. Supplies P Ltd")
    )
    assert normalize_counterparty_name("Narmada Precision Engineering Ltd") == (
        normalize_counterparty_name("Narmada Precision Engg Limited")
    )
    assert normalize_counterparty_name("Narmada Precision Engineering Ltd") == (
        normalize_counterparty_name("NARMADA PRECISION ENGG. LTD")
    )
    assert normalize_counterparty_name("Godavari Cloud Services Pvt Ltd") == (
        normalize_counterparty_name("Godavari Cloud Svcs Private Limited")
    )
    assert normalize_counterparty_name("Tungabhadra Print & Media Pvt Ltd") == (
        normalize_counterparty_name("Tungabhadra Print and Media P Ltd")
    )
    assert normalize_counterparty_name("Chambal Energy Equipment Pvt Ltd") == (
        normalize_counterparty_name("Chambal Energy Equip. Private Limited")
    )
    assert normalize_counterparty_name("Sahyadri Packaging Pvt. Ltd.") == (
        "sahyadri packaging pvt ltd"
    )
    assert normalize_counterparty_name("Deccan Logistics Solutions LLP") == (
        "deccan logistics solutions llp"
    )


def test_normalize_counterparty_name_handles_blank_and_none() -> None:
    assert normalize_counterparty_name(None) is None
    assert normalize_counterparty_name("") is None
    assert normalize_counterparty_name("   \t ") is None


@pytest.mark.parametrize(
    ("raw_ref", "expected"),
    [
        ("INV-2026-0090", "INV20260090"),
        ("INV/2026/0090", "INV20260090"),
        ("INV20260090", "INV20260090"),
        ("  ref: inv-2026_0090 ", "INV20260090"),
        ("REF#PAY.2026.0001", "PAY20260001"),
        (None, None),
        ("   ", None),
        ("---", None),
    ],
)
def test_normalize_reference(raw_ref: str | None, expected: str | None) -> None:
    assert normalize_reference(raw_ref) == expected


def test_normalize_amount_to_paise_minor_units_without_floats() -> None:
    assert normalize_amount_to_paise("805675", unit="minor") == 805675
    assert normalize_amount_to_paise(805675, unit="minor") == 805675
    assert isinstance(normalize_amount_to_paise("805675", unit="minor"), int)

    for bad_minor in (0, -100, "0", "-50", "8056.75", 8056.75, True, "", "abc"):
        with pytest.raises(ValueError):
            normalize_amount_to_paise(bad_minor, unit="minor")


def test_normalize_amount_to_paise_major_units_exact_decimal() -> None:
    assert normalize_amount_to_paise("1250.50", unit="major") == 125050
    assert normalize_amount_to_paise("₹1,25,000.75", unit="major") == 12500075
    assert normalize_amount_to_paise("INR 500", unit="major") == 50000
    assert normalize_amount_to_paise("Rs. 19.99", unit="major") == 1999
    assert normalize_amount_to_paise(Decimal("0.10"), unit="major") + normalize_amount_to_paise(
        Decimal("0.20"), unit="major"
    ) == 30

    for bad_major in (19.99, True, "0", "-10.00", "10.125", "NaN", "Infinity", "₹", ""):
        with pytest.raises(ValueError):
            normalize_amount_to_paise(bad_major, unit="major")


def test_normalize_currency() -> None:
    assert normalize_currency(" inr ") == "INR"
    assert normalize_currency("usd") == "USD"

    for bad_currency in (None, "", "  ", "IN", "INRR", "123", "IN1"):
        with pytest.raises(ValueError):
            normalize_currency(bad_currency)
