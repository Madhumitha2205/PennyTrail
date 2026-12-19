from datetime import date
from decimal import Decimal

import json
from pathlib import Path

from app.models.reconciliation import SourceType
from app.services.ingestion import CsvSourceInput, parse_and_normalize_csv
from app.services.reconciliation_engine import ReconciliationStatus, reconcile_records
from app.services.reconciliation_scoring import ReconcilableRecord

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DATA_DIR = REPO_ROOT / "sample_data"


def _rec(
    ext_id: str,
    source_type: str,
    amount_paise: int,
    *,
    txn_date: date = date(2026, 2, 10),
    counterparty: str | None = "Kaveri Office Supplies Pvt Ltd",
    reference: str | None = "INV-2026-0001",
    currency: str = "INR",
    description: str | None = None,
    linked_invoice_ref: str | None = None,
    narration: str | None = None,
) -> ReconcilableRecord:
    return ReconcilableRecord(
        record_id=ext_id,
        external_record_id=ext_id,
        source_type=source_type,
        counterparty_name=counterparty,
        reference_number=reference,
        transaction_date=txn_date,
        amount_minor_units=amount_paise,
        currency=currency,
        description=description,
        linked_invoice_ref=linked_invoice_ref,
        narration=narration,
    )


def test_exact_three_way_reconciliation():
    invoice = ReconcilableRecord(
        record_id="1",
        external_record_id="INV-001",
        source_type="invoice",
        counterparty_name="ABC Traders",
        reference_number="REF-001",
        transaction_date=date(2026, 12, 10),
        amount_minor_units=100000,
        currency="INR",
    )

    payment = ReconcilableRecord(
        record_id="2",
        external_record_id="PAY-001",
        source_type="payment",
        counterparty_name="ABC Traders",
        reference_number="REF-001",
        transaction_date=date(2026, 12, 11),
        amount_minor_units=100000,
        currency="INR",
    )

    bank = ReconcilableRecord(
        record_id="3",
        external_record_id="BANK-001",
        source_type="bank_transaction",
        counterparty_name="ABC Traders",
        reference_number="REF-001",
        transaction_date=date(2026, 12, 11),
        amount_minor_units=100000,
        currency="INR",
    )

    result = reconcile_records([invoice], [payment], [bank])

    assert result.summary.total_records == 3
    assert result.summary.matched_count == 1
    assert result.summary.unmatched_count == 0
    assert result.summary.discrepancy_count == 0

    match = result.matches[0]

    assert match.status == "matched_exact"
    assert match.invoice_ids == ("INV-001",)
    assert match.payment_ids == ("PAY-001",)
    assert match.bank_transaction_ids == ("BANK-001",)
    assert match.invoice_amount_paise == 100000
    assert match.payment_amount_paise == 100000
    assert match.bank_amount_paise == 100000
    assert match.remaining_amount_paise == 0
    assert match.confidence_score == Decimal("98.00")
    assert any(
        discrepancy.kind == "date_offset"
        for discrepancy in match.discrepancies
    )





def test_exact_match_with_reference_and_counterparty_variations() -> None:
    invoice = _rec(
        "INV-2026-0090",
        "invoice",
        125050,
        counterparty="Kaveri Office Supplies Pvt Ltd",
        reference="INV-2026-0090",
    )
    payment = _rec(
        "PAY-2026-0090",
        "payment",
        125050,
        counterparty="KAVERI OFFICE SUPPLIES PRIVATE LIMITED",
        reference="INV/2026/0090",
    )
    bank = _rec(
        "BNK-2026-0090",
        "bank_transaction",
        125050,
        counterparty="Kaveri Off. Supplies P Ltd",
        reference="INV20260090",
    )

    result = reconcile_records([invoice], [payment], [bank])
    assert result.summary.matched_count == 1
    assert result.summary.unmatched_count == 0
    assert result.summary.discrepancy_count == 0

    match = result.matches[0]
    assert match.status == ReconciliationStatus.MATCHED_EXACT
    assert match.confidence_score == Decimal("100.00")
    assert match.remaining_amount_paise == 0
    assert match.discrepancies == ()
    assert any("Exact normalized reference match" in exp for exp in match.explanations)
    assert len(match.candidate_details) >= 1
    assert any(comp.name == "reference" for comp in match.candidate_details[0].components)


def test_unmatched_records_and_missing_counterparts() -> None:
    inv_unpaid = _rec("INV-OPEN-1", "invoice", 50000, reference="INV-OPEN-1")
    inv_missing_bank = _rec("INV-2", "invoice", 75000, reference="INV-2")
    pay_missing_bank = _rec("PAY-2", "payment", 75000, reference="INV-2")
    inv_missing_pay = _rec("INV-3", "invoice", 90000, reference="INV-3")
    bank_missing_pay = _rec("BNK-3", "bank_transaction", 90000, reference="INV-3")
    pay_orphan = _rec("PAY-ORPHAN", "payment", 33000, reference="UNREF-PAY-1", counterparty="Other Vendor")
    bank_orphan = _rec("BNK-ORPHAN", "bank_transaction", 29500, reference="FEE-Q1", counterparty=None)

    result = reconcile_records(
        [inv_unpaid, inv_missing_bank, inv_missing_pay],
        [pay_missing_bank, pay_orphan],
        [bank_missing_pay, bank_orphan],
    )

    by_status: dict[ReconciliationStatus, list] = {}
    for m in result.matches:
        by_status.setdefault(m.status, []).append(m)

    assert len(by_status[ReconciliationStatus.UNMATCHED_INVOICE]) == 1
    assert by_status[ReconciliationStatus.UNMATCHED_INVOICE][0].invoice_ids == ("INV-OPEN-1",)
    assert by_status[ReconciliationStatus.UNMATCHED_INVOICE][0].remaining_amount_paise == 50000

    assert len(by_status[ReconciliationStatus.MISSING_BANK_TRANSACTION]) == 1
    assert by_status[ReconciliationStatus.MISSING_BANK_TRANSACTION][0].invoice_ids == ("INV-2",)
    assert by_status[ReconciliationStatus.MISSING_BANK_TRANSACTION][0].payment_ids == ("PAY-2",)

    assert len(by_status[ReconciliationStatus.MISSING_PAYMENT]) == 1
    assert by_status[ReconciliationStatus.MISSING_PAYMENT][0].invoice_ids == ("INV-3",)
    assert by_status[ReconciliationStatus.MISSING_PAYMENT][0].bank_transaction_ids == ("BNK-3",)

    assert len(by_status[ReconciliationStatus.UNMATCHED_PAYMENT]) == 1
    assert by_status[ReconciliationStatus.UNMATCHED_PAYMENT][0].payment_ids == ("PAY-ORPHAN",)

    assert len(by_status[ReconciliationStatus.ORPHAN_BANK_TRANSACTION]) == 1
    assert by_status[ReconciliationStatus.ORPHAN_BANK_TRANSACTION][0].bank_transaction_ids == ("BNK-ORPHAN",)

    assert result.summary.total_records == 7
    assert result.summary.unmatched_count == 3
    assert result.summary.discrepancy_count == 2


def test_amount_discrepancy_detected_and_not_marked_exact() -> None:
    invoice = _rec("INV-DISC-1", "invoice", 1000000, reference="INV-DISC-1")
    payment = _rec("PAY-DISC-1", "payment", 990000, reference="INV-DISC-1")
    bank = _rec("BNK-DISC-1", "bank_transaction", 988200, reference="INV-DISC-1")

    result = reconcile_records([invoice], [payment], [bank])
    assert result.summary.matched_count == 0
    assert result.summary.discrepancy_count == 1

    match = result.matches[0]
    assert match.status == ReconciliationStatus.MATCHED_WITH_DISCREPANCY
    assert match.invoice_amount_paise == 1000000
    assert match.payment_amount_paise == 990000
    assert match.bank_amount_paise == 988200
    assert match.remaining_amount_paise == 11800
    assert any(d.kind == "payment_amount_mismatch" and d.difference_paise == -10000 for d in match.discrepancies)
    assert any(d.kind == "bank_amount_mismatch" and d.difference_paise == -1800 for d in match.discrepancies)


def test_currency_mismatch_blocks_auto_match_and_preserves_records() -> None:
    invoice = _rec("INV-FX-1", "invoice", 100000, reference="INV-FX-1", currency="INR")
    payment = _rec("PAY-FX-1", "payment", 100000, reference="INV-FX-1", currency="USD")
    bank = _rec("BNK-FX-1", "bank_transaction", 100000, reference="INV-FX-1", currency="USD")

    result = reconcile_records([invoice], [payment], [bank])
    assert result.summary.matched_count == 0
    assert result.summary.discrepancy_count == 1

    match = result.matches[0]
    assert match.status == ReconciliationStatus.CURRENCY_MISMATCH
    assert match.invoice_ids == ("INV-FX-1",)
    assert match.payment_ids == ("PAY-FX-1",)
    assert match.bank_transaction_ids == ("BNK-FX-1",)
    assert any(
        d.kind == "currency_mismatch" and d.currency_expected == "INR" and d.currency_actual == "USD"
        for d in match.discrepancies
    )


def test_split_and_partial_payments_and_one_to_one_exclusivity() -> None:
    # Split settlement: 60,000 + 40,000 = 100,000 paise
    inv_split = _rec("INV-SPLIT", "invoice", 100000, reference="INV-SPLIT", txn_date=date(2026, 2, 1))
    pay_s1 = _rec("PAY-S1", "payment", 60000, reference="INV-SPLIT", txn_date=date(2026, 2, 2))
    pay_s2 = _rec("PAY-S2", "payment", 40000, reference="INV-SPLIT", txn_date=date(2026, 2, 5))
    bnk_s1 = _rec("BNK-S1", "bank_transaction", 60000, reference="INV-SPLIT", txn_date=date(2026, 2, 2))
    bnk_s2 = _rec("BNK-S2", "bank_transaction", 40000, reference="INV-SPLIT", txn_date=date(2026, 2, 5))

    # Partial settlement: 50,000 of 120,000 paise
    inv_part = _rec("INV-PART", "invoice", 120000, reference="INV-PART", txn_date=date(2026, 2, 1))
    pay_part = _rec("PAY-PART", "payment", 50000, reference="INV-PART", txn_date=date(2026, 2, 3))
    bnk_part = _rec("BNK-PART", "bank_transaction", 50000, reference="INV-PART", txn_date=date(2026, 2, 3))

    # Two identical invoices competing for one payment: payment must NOT be assigned to both
    inv_a = _rec("INV-COMP-A", "invoice", 80000, reference=None, txn_date=date(2026, 2, 10))
    inv_b = _rec("INV-COMP-B", "invoice", 80000, reference=None, txn_date=date(2026, 2, 12))
    pay_one = _rec("PAY-SINGLE", "payment", 80000, reference=None, txn_date=date(2026, 2, 10))

    result = reconcile_records(
        [inv_split, inv_part, inv_a, inv_b],
        [pay_s1, pay_s2, pay_part, pay_one],
        [bnk_s1, bnk_s2, bnk_part],
    )

    split_match = next(m for m in result.matches if m.invoice_ids == ("INV-SPLIT",))
    assert split_match.status == ReconciliationStatus.SPLIT_MATCHED
    assert set(split_match.payment_ids) == {"PAY-S1", "PAY-S2"}
    assert set(split_match.bank_transaction_ids) == {"BNK-S1", "BNK-S2"}
    assert split_match.payment_amount_paise == 100000
    assert split_match.bank_amount_paise == 100000
    assert split_match.remaining_amount_paise == 0

    part_match = next(m for m in result.matches if m.invoice_ids == ("INV-PART",))
    assert part_match.status == ReconciliationStatus.PARTIALLY_PAID
    assert part_match.payment_ids == ("PAY-PART",)
    assert part_match.remaining_amount_paise == 70000
    assert any(d.kind == "partial_payment_shortfall" for d in part_match.discrepancies)

    # Verify PAY-SINGLE appears in at most one match
    pay_single_mentions = [m for m in result.matches if "PAY-SINGLE" in m.payment_ids]
    assert len(pay_single_mentions) == 1


def test_duplicate_records_preserved_and_flagged() -> None:
    inv = _rec("INV-DUP", "invoice", 45000, reference="INV-DUP")
    pay1 = _rec("PAY-DUP-1", "payment", 45000, reference="INV-DUP")
    pay2 = _rec("PAY-DUP-1-COPY", "payment", 45000, reference="INV-DUP")
    bnk = _rec("BNK-DUP-1", "bank_transaction", 45000, reference="INV-DUP")

    result = reconcile_records([inv], [pay1, pay2], [bnk])
    assert result.duplicate_detection.duplicate_group_count == 1

    dup_matches = [m for m in result.matches if m.status == ReconciliationStatus.DUPLICATE]
    exact_matches = [m for m in result.matches if m.status == ReconciliationStatus.MATCHED_EXACT]
    assert len(dup_matches) == 1
    assert len(exact_matches) == 1
    assert dup_matches[0].payment_ids == ("PAY-DUP-1-COPY",)
    assert dup_matches[0].duplicate_group_id is not None
    assert exact_matches[0].payment_ids == ("PAY-DUP-1",)
    assert exact_matches[0].duplicate_group_id == dup_matches[0].duplicate_group_id


def test_ambiguous_candidates_not_forced_into_confident_match() -> None:
    inv1 = _rec(
        "INV-AMB-1",
        "invoice",
        50000,
        reference=None,
        counterparty="Deccan Logistics Solutions LLP",
        txn_date=date(2026, 2, 9),
    )
    inv2 = _rec(
        "INV-AMB-2",
        "invoice",
        50000,
        reference=None,
        counterparty="Deccan Logistics Solutions LLP",
        txn_date=date(2026, 2, 11),
    )
    pay1 = _rec(
        "PAY-AMB-1",
        "payment",
        50000,
        reference=None,
        counterparty="Deccan Logistics Solutions LLP",
        txn_date=date(2026, 2, 10),
    )
    bnk1 = _rec(
        "BNK-AMB-1",
        "bank_transaction",
        50000,
        reference=None,
        counterparty="Deccan Logistics Solutions LLP",
        txn_date=date(2026, 2, 10),
    )

    result = reconcile_records([inv1, inv2], [pay1], [bnk1])
    assert result.summary.matched_count == 0
    assert any(m.status == ReconciliationStatus.AMBIGUOUS for m in result.matches)


def test_reconcile_records_is_deterministic_across_input_permutations() -> None:
    invoices = [
        _rec("INV-1", "invoice", 100000, reference="INV-1", txn_date=date(2026, 1, 10)),
        _rec("INV-2", "invoice", 200000, reference="INV-2", txn_date=date(2026, 1, 15)),
        _rec("INV-3", "invoice", 300000, reference="INV-3", txn_date=date(2026, 1, 20)),
    ]
    payments = [
        _rec("PAY-1", "payment", 100000, reference="INV-1", txn_date=date(2026, 1, 10)),
        _rec("PAY-2", "payment", 195000, reference="INV-2", txn_date=date(2026, 1, 16)),
    ]
    banks = [
        _rec("BNK-1", "bank_transaction", 100000, reference="INV-1", txn_date=date(2026, 1, 10)),
        _rec("BNK-ORPHAN", "bank_transaction", 5000, reference="FEE-1", counterparty=None, txn_date=date(2026, 1, 25)),
    ]

    first = reconcile_records(invoices, payments, banks).to_dict()
    second = reconcile_records(list(reversed(invoices)), list(reversed(payments)), list(reversed(banks))).to_dict()
    assert first == second


def test_empty_invoice_only_and_out_of_window_edge_cases() -> None:
    empty = reconcile_records([], [], [])
    assert empty.summary.total_records == 0
    assert empty.summary.matched_count == 0
    assert empty.summary.unmatched_count == 0
    assert empty.summary.discrepancy_count == 0
    assert empty.matches == ()

    inv_only = reconcile_records([_rec("INV-ONLY", "invoice", 25000, reference="INV-ONLY")], [], [])
    assert inv_only.summary.unmatched_count == 1
    assert inv_only.matches[0].status == ReconciliationStatus.UNMATCHED_INVOICE

    # Outside 30-day date window without reference -> score below min_match_score -> unmatched
    inv_old = _rec("INV-OLD", "invoice", 50000, reference=None, txn_date=date(2026, 1, 1))
    pay_late = _rec("PAY-LATE", "payment", 50000, reference=None, txn_date=date(2026, 3, 15))
    out_of_window = reconcile_records([inv_old], [pay_late], [])
    assert out_of_window.summary.matched_count == 0
    assert out_of_window.summary.unmatched_count == 2


def test_sample_data_reconciliation_aligns_with_anomaly_manifest() -> None:
    invoices = parse_and_normalize_csv(
        CsvSourceInput.from_path(SourceType.INVOICE, SAMPLE_DATA_DIR / "invoices.csv")
    )
    payments = parse_and_normalize_csv(
        CsvSourceInput.from_path(SourceType.PAYMENT, SAMPLE_DATA_DIR / "payments.csv")
    )
    banks = parse_and_normalize_csv(
        CsvSourceInput.from_path(SourceType.BANK_TRANSACTION, SAMPLE_DATA_DIR / "bank_transactions.csv")
    )
    manifest = json.loads((SAMPLE_DATA_DIR / "anomalies_manifest.json").read_text(encoding="utf-8"))

    result = reconcile_records(invoices, payments, banks)

    assert result.summary.total_invoices == 100
    assert result.summary.total_payments == 100
    assert result.summary.total_bank_transactions == 99
    assert result.summary.total_records == 299

    status_by_inv: dict[str, ReconciliationStatus] = {}
    for match in result.matches:
        for inv_id in match.invoice_ids:
            if match.status != ReconciliationStatus.DUPLICATE:
                status_by_inv[inv_id] = match.status

    # Invoices 1..60 are exact_match
    for idx in range(1, 61):
        assert status_by_inv[f"INV-2026-{idx:04d}"] == ReconciliationStatus.MATCHED_EXACT

    # Verify planted anomaly categories from manifest
    for case in manifest["planted_anomalies"]:
        cat = case["category"]
        inv_id = case["invoice_id"]
        if cat == "missing_payment":
            expected = (
                ReconciliationStatus.MISSING_PAYMENT
                if case["subtype"] == "bank_settled_without_payment_entry"
                else ReconciliationStatus.UNMATCHED_INVOICE
            )
            assert status_by_inv[inv_id] == expected
        elif cat == "missing_bank_transaction":
            assert status_by_inv[inv_id] == ReconciliationStatus.MISSING_BANK_TRANSACTION
        elif cat == "amount_discrepancy":
            assert status_by_inv[inv_id] == ReconciliationStatus.MATCHED_WITH_DISCREPANCY
        elif cat == "partial_payment":
            expected = (
                ReconciliationStatus.SPLIT_MATCHED
                if case["subtype"] == "split_installments_full_total"
                else ReconciliationStatus.PARTIALLY_PAID
            )
            assert status_by_inv[inv_id] == expected
        elif cat in {"different_reference_format", "counterparty_name_variation", "date_offset"}:
            assert status_by_inv[inv_id] == ReconciliationStatus.MATCHED_EXACT

    assert result.duplicate_detection.duplicate_group_count == 5
    assert result.summary.status_counts[ReconciliationStatus.ORPHAN_BANK_TRANSACTION.value] == 2
