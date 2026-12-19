"""Unit tests for non-destructive duplicate detection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from app.models.reconciliation import SourceType
from app.services.duplicate_detection import detect_duplicates
from app.services.ingestion import CsvSourceInput, parse_and_normalize_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DATA_DIR = REPO_ROOT / "sample_data"


@dataclass(frozen=True)
class _DummyRecord:
    source_type: str
    external_record_id: str
    counterparty_name: str | None
    reference_number: str | None
    transaction_date: date
    amount_minor_units: int
    currency: str


def test_detects_exact_external_id_and_content_duplicates_without_discarding() -> None:
    records = [
        _DummyRecord(
            source_type="payment",
            external_record_id="PAY-1",
            counterparty_name="kaveri office supplies pvt ltd",
            reference_number="INV20260001",
            transaction_date=date(2026, 1, 19),
            amount_minor_units=100000,
            currency="INR",
        ),
        _DummyRecord(
            source_type="payment",
            external_record_id="PAY-1",
            counterparty_name="kaveri office supplies pvt ltd",
            reference_number="INV20260001",
            transaction_date=date(2026, 1, 19),
            amount_minor_units=100000,
            currency="INR",
        ),
        _DummyRecord(
            source_type="bank_transaction",
            external_record_id="BNK-1",
            counterparty_name="deccan logistics solutions llp",
            reference_number="INV20260002",
            transaction_date=date(2026, 2, 1),
            amount_minor_units=50000,
            currency="INR",
        ),
        _DummyRecord(
            source_type="bank_transaction",
            external_record_id="BNK-1-DUP",
            counterparty_name="deccan logistics solutions llp",
            reference_number="INV20260002",
            transaction_date=date(2026, 2, 1),
            amount_minor_units=50000,
            currency="INR",
        ),
        _DummyRecord(
            source_type="invoice",
            external_record_id="INV-2026-0001",
            counterparty_name="kaveri office supplies pvt ltd",
            reference_number="INV20260001",
            transaction_date=date(2026, 1, 19),
            amount_minor_units=100000,
            currency="INR",
        ),
    ]

    result = detect_duplicates(records)

    # All 5 records remain represented in flags_by_index (none removed).
    assert len(result.flags_by_index) == 5
    assert result.duplicate_group_count == 2
    assert result.flagged_record_count == 4
    assert result.repeat_occurrence_count == 2

    # Payment pair (both ID and content match)
    assert result.flags_by_index[0].is_duplicate is True
    assert result.flags_by_index[0].is_repeat_occurrence is False
    assert result.flags_by_index[0].occurrence_number == 1
    assert result.flags_by_index[0].reason == "identical_external_id_and_content"

    assert result.flags_by_index[1].is_duplicate is True
    assert result.flags_by_index[1].is_repeat_occurrence is True
    assert result.flags_by_index[1].occurrence_number == 2

    # Bank pair (distinct ID, identical content fingerprint)
    assert result.flags_by_index[2].is_duplicate is True
    assert result.flags_by_index[3].is_duplicate is True
    assert result.flags_by_index[3].is_repeat_occurrence is True
    assert result.flags_by_index[3].reason == "identical_content_fingerprint"
    assert result.flags_by_index[2].duplicate_group_id == result.flags_by_index[3].duplicate_group_id

    # Cross-source invoice with same ref/date/amount is NOT marked duplicate
    assert result.flags_by_index[4].is_duplicate is False
    assert result.flags_by_index[4].duplicate_group_id is None


def test_detects_unreferenced_counterparty_duplicates() -> None:
    records = [
        _DummyRecord(
            source_type="bank_transaction",
            external_record_id="BNK-FEE-1",
            counterparty_name="axis bank service fee",
            reference_number=None,
            transaction_date=date(2026, 2, 15),
            amount_minor_units=29500,
            currency="INR",
        ),
        _DummyRecord(
            source_type="bank_transaction",
            external_record_id="BNK-FEE-2",
            counterparty_name="axis bank service fee",
            reference_number=None,
            transaction_date=date(2026, 2, 15),
            amount_minor_units=29500,
            currency="INR",
        ),
    ]

    result = detect_duplicates(records)
    assert result.duplicate_group_count == 1
    assert result.flags_by_index[0].is_duplicate is True
    assert result.flags_by_index[1].is_repeat_occurrence is True


def test_sample_data_duplicate_detection_matches_planted_five_cases() -> None:
    drafts = []
    drafts.extend(
        parse_and_normalize_csv(
            CsvSourceInput.from_path(SourceType.INVOICE, SAMPLE_DATA_DIR / "invoices.csv")
        )
    )
    drafts.extend(
        parse_and_normalize_csv(
            CsvSourceInput.from_path(SourceType.PAYMENT, SAMPLE_DATA_DIR / "payments.csv")
        )
    )
    drafts.extend(
        parse_and_normalize_csv(
            CsvSourceInput.from_path(
                SourceType.BANK_TRANSACTION, SAMPLE_DATA_DIR / "bank_transactions.csv"
            )
        )
    )

    result = detect_duplicates(drafts)

    # 3 duplicate payment pairs + 2 duplicate bank transaction pairs = 5 groups
    assert result.duplicate_group_count == 5
    assert result.flagged_record_count == 10
    assert result.repeat_occurrence_count == 5

    flagged_pairs = [set(group.external_record_ids) for group in result.groups]
    assert {"PAY-2026-0067", "PAY-2026-0067-DUP"} in flagged_pairs
    assert {"PAY-2026-0068", "PAY-2026-0068-DUP"} in flagged_pairs
    assert {"PAY-2026-0069", "PAY-2026-0069-DUP"} in flagged_pairs
    assert {"BNK-2026-0068", "BNK-2026-0068-DUP"} in flagged_pairs
    assert {"BNK-2026-0069", "BNK-2026-0069-DUP"} in flagged_pairs
