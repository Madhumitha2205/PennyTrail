"""Tests for deterministic synthetic financial data generation."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

from scripts.generate_synthetic_data import (
    BANK_FIELDS,
    DEFAULT_SEED,
    INVOICE_FIELDS,
    PAYMENT_FIELDS,
    generate_dataset,
    write_datasets,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DATA_DIR = REPO_ROOT / "sample_data"


def test_reproducibility_with_same_and_different_seed() -> None:
    first = generate_dataset(seed=DEFAULT_SEED)
    second = generate_dataset(seed=DEFAULT_SEED)
    different = generate_dataset(seed=999)

    assert first.invoices == second.invoices
    assert first.payments == second.payments
    assert first.bank_transactions == second.bank_transactions
    assert first.anomalies_manifest == second.anomalies_manifest
    assert first.invoices != different.invoices


def test_dataset_counts_columns_and_types() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)

    assert len(dataset.invoices) == 100
    assert len(dataset.payments) == 100
    assert len(dataset.bank_transactions) == 99

    for rows, expected_fields, expected_source in (
        (dataset.invoices, INVOICE_FIELDS, "invoice"),
        (dataset.payments, PAYMENT_FIELDS, "payment"),
        (dataset.bank_transactions, BANK_FIELDS, "bank_transaction"),
    ):
        for row in rows:
            assert tuple(row.keys()) == expected_fields
            assert row["source_type"] == expected_source
            assert isinstance(row["amount_minor_units"], int)
            assert row["amount_minor_units"] > 0
            assert row["currency"] == "INR"
            assert date.fromisoformat(row["transaction_date"])


def test_expected_anomaly_categories_are_planted_accurately() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    manifest = dataset.anomalies_manifest
    counts = manifest["summary"]["anomaly_category_counts"]

    expected_categories = {
        "missing_payment",
        "missing_bank_transaction",
        "duplicate_record",
        "amount_discrepancy",
        "partial_payment",
        "different_reference_format",
        "counterparty_name_variation",
        "date_offset",
        "orphan_bank_transaction",
    }
    assert set(counts.keys()) == expected_categories
    assert all(count >= 2 for count in counts.values())

    inv_by_id = {row["external_record_id"]: row for row in dataset.invoices}
    pay_by_id = {row["external_record_id"]: row for row in dataset.payments}
    bnk_by_id = {row["external_record_id"]: row for row in dataset.bank_transactions}

    # Verify exact match invoices 1..60
    for idx in range(1, 61):
        inv_id = f"INV-2026-{idx:04d}"
        inv = inv_by_id[inv_id]
        matching_pays = [p for p in dataset.payments if p["reference_number"] == inv_id]
        matching_bnks = [b for b in dataset.bank_transactions if b["reference_number"] == inv_id]
        assert len(matching_pays) == 1
        assert len(matching_bnks) == 1
        assert matching_pays[0]["amount_minor_units"] == inv["amount_minor_units"]
        assert matching_bnks[0]["amount_minor_units"] == inv["amount_minor_units"]
        assert matching_pays[0]["counterparty_name"] == inv["counterparty_name"]
        assert matching_bnks[0]["counterparty_name"] == inv["counterparty_name"]
        assert matching_pays[0]["transaction_date"] == inv["transaction_date"]
        assert matching_bnks[0]["transaction_date"] == inv["transaction_date"]

    # Verify planted anomaly records exist and exhibit expected properties
    for case in manifest["planted_anomalies"]:
        cat = case["category"]
        if cat == "missing_payment":
            assert case["payment_ids"] == []
            assert case["invoice_id"] in inv_by_id
        elif cat == "missing_bank_transaction":
            assert case["bank_transaction_ids"] == []
            assert all(pid in pay_by_id for pid in case["payment_ids"])
        elif cat == "duplicate_record":
            assert len(case["payment_ids"]) == 2 or len(case["bank_transaction_ids"]) == 2
        elif cat == "amount_discrepancy":
            inv_amt = inv_by_id[case["invoice_id"]]["amount_minor_units"]
            pay_amt = pay_by_id[case["payment_ids"][0]]["amount_minor_units"]
            bnk_amt = bnk_by_id[case["bank_transaction_ids"][0]]["amount_minor_units"]
            assert len({inv_amt, pay_amt, bnk_amt}) > 1
        elif cat == "partial_payment":
            inv_amt = inv_by_id[case["invoice_id"]]["amount_minor_units"]
            paid_sum = sum(pay_by_id[pid]["amount_minor_units"] for pid in case["payment_ids"])
            if case["subtype"] == "split_installments_full_total":
                assert len(case["payment_ids"]) == 2
                assert paid_sum == inv_amt
            else:
                assert len(case["payment_ids"]) == 1
                assert 0 < paid_sum < inv_amt
        elif cat == "different_reference_format":
            refs = {
                inv_by_id[case["invoice_id"]]["reference_number"],
                pay_by_id[case["payment_ids"][0]]["reference_number"],
                bnk_by_id[case["bank_transaction_ids"][0]]["reference_number"],
            }
            assert len(refs) == 3
        elif cat == "counterparty_name_variation":
            names = {
                inv_by_id[case["invoice_id"]]["counterparty_name"],
                pay_by_id[case["payment_ids"][0]]["counterparty_name"],
                bnk_by_id[case["bank_transaction_ids"][0]]["counterparty_name"],
            }
            assert len(names) == 3
        elif cat == "date_offset":
            inv_dt = date.fromisoformat(inv_by_id[case["invoice_id"]]["transaction_date"])
            pay_dt = date.fromisoformat(pay_by_id[case["payment_ids"][0]]["transaction_date"])
            bnk_dt = date.fromisoformat(
                bnk_by_id[case["bank_transaction_ids"][0]]["transaction_date"]
            )
            assert inv_dt < pay_dt < bnk_dt
        elif cat == "orphan_bank_transaction":
            assert case["invoice_id"] is None
            assert case["bank_transaction_ids"][0] in bnk_by_id


def test_sample_data_files_match_generator_and_csv_json_parity(tmp_path: Path) -> None:
    expected = generate_dataset(seed=DEFAULT_SEED)
    written = write_datasets(expected, output_dir=tmp_path)
    assert all(path.is_file() for path in written.values())

    for name, expected_rows in (
        ("invoices", expected.invoices),
        ("payments", expected.payments),
        ("bank_transactions", expected.bank_transactions),
    ):
        json_path = SAMPLE_DATA_DIR / f"{name}.json"
        csv_path = SAMPLE_DATA_DIR / f"{name}.csv"
        assert json_path.is_file()
        assert csv_path.is_file()

        json_rows = json.loads(json_path.read_text(encoding="utf-8"))
        assert json_rows == expected_rows

        with csv_path.open("r", encoding="utf-8", newline="") as handle:
            csv_rows = list(csv.DictReader(handle))

        assert len(csv_rows) == len(expected_rows)
        for csv_row, exp_row in zip(csv_rows, expected_rows, strict=True):
            assert csv_row["external_record_id"] == exp_row["external_record_id"]
            assert int(csv_row["amount_minor_units"]) == exp_row["amount_minor_units"]
            assert csv_row["currency"] == exp_row["currency"]
            assert csv_row["transaction_date"] == exp_row["transaction_date"]
