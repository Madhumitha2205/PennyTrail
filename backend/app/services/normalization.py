"""Normalization helpers for financial dates, counterparty names, references, and amounts."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

_SUPPORTED_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%B-%Y",
    "%d %B %Y",
    "%Y%m%d",
)

_LEGAL_AND_ABBREV_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bprivate\s+limited\b"), "pvt ltd"),
    (re.compile(r"\bpvt\s+limited\b"), "pvt ltd"),
    (re.compile(r"\bp\s+ltd\b"), "pvt ltd"),
    (re.compile(r"\blimited\s+liability\s+partnership\b"), "llp"),
    (re.compile(r"(?<!\bpvt\s)\blimited\b"), "ltd"),
    (re.compile(r"\bengg\b"), "engineering"),
    (re.compile(r"\bsvcs\b"), "services"),
    (re.compile(r"\bequip\b"), "equipment"),
    (re.compile(r"\boff\b"), "office"),
)

_COUNTERPARTY_PUNCT_RE = re.compile(r"[.,;/\\()'\"_]+")
_WHITESPACE_RE = re.compile(r"\s+")
_REF_PREFIX_RE = re.compile(r"^REF[:#]\s*")
_REF_SEPARATORS_RE = re.compile(r"[-/_\s.]+")
_MINOR_INT_RE = re.compile(r"^[+-]?\d+$")
_CURRENCY_WRAPPER_RE = re.compile(r"^(?:INR|RS\.?|USD|EUR|GBP|[₹$€£])\s*|\s*(?:INR|RS\.?|USD|EUR|GBP|[₹$€£])$", re.IGNORECASE)


def normalize_date(value: object, *, field_name: str = "transaction_date") -> date:
    """Parse and normalize a date value into a ``datetime.date`` object.

    Supports ISO dates (``YYYY-MM-DD``), slash/dash ``DD/MM/YYYY`` and ``DD-MM-YYYY``,
    named months (``19-Jan-2026``), compact ``YYYYMMDD``, and ISO datetime strings.
    """
    if isinstance(value, bool) or isinstance(value, (int, float)):
        raise ValueError(
            f"Invalid date for '{field_name}': expected a date string, got {type(value).__name__}."
        )
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"Missing or invalid date for '{field_name}'.")

    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"Missing required date value for '{field_name}'.")

    for fmt in _SUPPORTED_DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue

    if "T" in cleaned or (" " in cleaned and ":" in cleaned):
        iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        try:
            return datetime.fromisoformat(iso_candidate).date()
        except ValueError:
            pass

    raise ValueError(
        f"Invalid date '{cleaned}' for '{field_name}'. "
        "Accepted formats include YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY, and DD-MMM-YYYY."
    )


def normalize_counterparty_name(value: str | None) -> str | None:
    """Normalize a counterparty name for consistent matching and storage.

    Returns ``None`` when the input is ``None`` or blank.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"Invalid counterparty_name: expected string or None, got {type(value).__name__}."
        )

    cleaned = unicodedata.normalize("NFKC", value).strip()
    if not cleaned:
        return None

    cleaned = cleaned.replace("&", " and ")
    cleaned = _COUNTERPARTY_PUNCT_RE.sub(" ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip().lower()

    for pattern, replacement in _LEGAL_AND_ABBREV_RULES:
        cleaned = pattern.sub(replacement, cleaned)

    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned or None


def normalize_reference(value: str | None) -> str | None:
    """Normalize an invoice or payment reference number by uppercasing and stripping separators.

    Returns ``None`` when the input is ``None``, blank, or contains only separators.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"Invalid reference_number: expected string or None, got {type(value).__name__}."
        )

    cleaned = unicodedata.normalize("NFKC", value).strip().upper()
    if not cleaned:
        return None

    cleaned = _REF_PREFIX_RE.sub("", cleaned)
    cleaned = _REF_SEPARATORS_RE.sub("", cleaned)
    return cleaned or None


def normalize_currency(value: str | None, *, field_name: str = "currency") -> str:
    """Normalize and validate an uppercase 3-letter ISO 4217 currency code."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing required value for '{field_name}'.")

    cleaned = value.strip().upper()
    if len(cleaned) != 3 or not (cleaned.isascii() and cleaned.isalpha()):
        raise ValueError(
            f"Invalid currency '{value}' for '{field_name}': expected a 3-letter ISO code such as 'INR'."
        )
    return cleaned


def normalize_minor_units_to_paise(
    value: object,
    *,
    field_name: str = "amount_minor_units",
) -> int:
    """Validate and convert an integer minor-unit amount to positive integer paise.

    Floating-point inputs are rejected to preserve exact monetary precision.
    """
    if isinstance(value, (bool, float)):
        raise ValueError(
            f"Invalid amount for '{field_name}': floating-point and boolean values are not permitted."
        )

    if isinstance(value, int):
        paise = value
    elif isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError(f"Missing required amount for '{field_name}'.")
        if not _MINOR_INT_RE.match(cleaned):
            raise ValueError(
                f"Invalid integer minor-unit amount '{value}' for '{field_name}': "
                "expected a positive whole number of paise."
            )
        paise = int(cleaned)
    else:
        raise ValueError(
            f"Invalid amount for '{field_name}': expected integer paise, got {type(value).__name__}."
        )

    if paise <= 0:
        raise ValueError(
            f"Invalid amount '{paise}' for '{field_name}': amount must be greater than zero."
        )
    return paise


def normalize_major_amount_to_paise(
    value: object,
    *,
    field_name: str = "amount",
) -> int:
    """Convert a major-unit monetary value (e.g. rupees) to positive integer paise using Decimal.

    Floating-point inputs are rejected to avoid binary rounding errors.
    """
    if isinstance(value, (bool, float)):
        raise ValueError(
            f"Invalid amount for '{field_name}': floating-point and boolean values are not permitted."
        )

    if isinstance(value, int):
        dec = Decimal(value)
    elif isinstance(value, Decimal):
        dec = value
    elif isinstance(value, str):
        cleaned = unicodedata.normalize("NFKC", value).strip()
        if not cleaned:
            raise ValueError(f"Missing required amount for '{field_name}'.")
        # Strip leading/trailing currency tokens (e.g. "₹", "INR", "Rs.") repeatedly if needed.
        prev = None
        while cleaned != prev:
            prev = cleaned
            cleaned = _CURRENCY_WRAPPER_RE.sub("", cleaned).strip()
        cleaned = cleaned.replace(",", "")
        if not cleaned:
            raise ValueError(f"Missing numeric value in amount '{value}' for '{field_name}'.")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid monetary amount '{value}' for '{field_name}'.") from exc
    else:
        raise ValueError(
            f"Invalid amount for '{field_name}': expected string, int, or Decimal, "
            f"got {type(value).__name__}."
        )

    if not dec.is_finite():
        raise ValueError(f"Invalid non-finite monetary amount '{value}' for '{field_name}'.")
    if dec <= 0:
        raise ValueError(
            f"Invalid amount '{value}' for '{field_name}': amount must be greater than zero."
        )

    paise_dec = dec * Decimal(100)
    if paise_dec != paise_dec.to_integral_value():
        raise ValueError(
            f"Invalid amount '{value}' for '{field_name}': more than 2 decimal places cannot be "
            "represented as whole paise without rounding."
        )
    return int(paise_dec)


def normalize_amount_to_paise(
    value: object,
    *,
    unit: Literal["minor", "major"] = "minor",
    field_name: str | None = None,
) -> int:
    """Normalize a monetary value into positive integer paise without floating-point arithmetic."""
    if unit == "minor":
        return normalize_minor_units_to_paise(
            value,
            field_name=field_name or "amount_minor_units",
        )
    if unit == "major":
        return normalize_major_amount_to_paise(
            value,
            field_name=field_name or "amount",
        )
    raise ValueError(f"Unsupported amount unit '{unit}'. Expected 'minor' or 'major'.")
