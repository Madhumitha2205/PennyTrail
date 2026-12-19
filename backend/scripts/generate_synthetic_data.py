"""Deterministic synthetic financial data generator for PennyTrail.

Generates reproducible invoice, payment, and bank transaction datasets in both
CSV and JSON formats under ``sample_data/`` using a fixed random seed.

All monetary values are represented as integer minor units (paise for INR),
never floating-point numbers.

Planted Scenario Breakdown (100 invoices, seed=42 by default):
1. exact_match (invoices 1-60):
   Clean 1:1:1 matches across invoice, payment, and bank transaction.
2. missing_payment (invoices 61-66):
   4 invoices with a matching bank transaction but missing payment ledger row,
   plus 2 unpaid invoices with neither payment nor bank transaction.
3. missing_bank_transaction (invoices 67-72):
   Invoices with recorded payment entries that have no matching bank row yet.
4. duplicate_record (invoices 73-77):
   3 duplicate payment ledger rows and 2 duplicate bank transaction rows.
5. amount_discrepancy (invoices 78-83):
   Mismatches in minor units due to bank fees, TDS variance, or rounding.
6. partial_payment (invoices 84-89):
   3 split-settlement invoices (2 partial payments summing to full amount)
   and 3 partially paid invoices (single partial payment < invoice amount).
7. different_reference_format (invoices 90-93):
   Equivalent reference numbers formatted differently across sources.
8. counterparty_name_variation (invoices 94-97):
   Abbreviations, casing differences, legal suffix expansions, or minor typos.
9. date_offset (invoices 98-100):
   Payment and bank settlement dates shifted 2-7 days after invoice date.
10. orphan_bank_transaction (2 extra bank rows):
    Bank statement entries with no corresponding invoice or payment record.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

DEFAULT_SEED = 42
DEFAULT_CURRENCY = "INR"
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_DIR = REPO_ROOT / "sample_data"

COUNTERPARTIES: tuple[dict[str, Any], ...] = (
    {
        "canonical": "Kaveri Office Supplies Pvt Ltd",
        "variants": (
            "KAVERI OFFICE SUPPLIES PRIVATE LIMITED",
            "Kaveri Off. Supplies P Ltd",
        ),
        "department": "Operations",
    },
    {
        "canonical": "Deccan Logistics Solutions LLP",
        "variants": (
            "DECCAN LOGISTICS SOLUTIONS",
            "Deccan Logistic Solutions LLP",
        ),
        "department": "Fulfillment",
    },
    {
        "canonical": "Narmada Precision Engineering Ltd",
        "variants": (
            "Narmada Precision Engg Limited",
            "NARMADA PRECISION ENGG. LTD",
        ),
        "department": "Procurement",
    },
    {
        "canonical": "Sahyadri Packaging Systems Pvt Ltd",
        "variants": (
            "Sahyadri Packaging Pvt. Ltd.",
            "SAHYADRI PACKAGING SYSTEMS",
        ),
        "department": "Warehouse",
    },
    {
        "canonical": "Godavari Cloud Services Pvt Ltd",
        "variants": (
            "Godavari Cloud Svcs Private Limited",
            "GODAVARI CLOUD SERVICES",
        ),
        "department": "Infrastructure",
    },
    {
        "canonical": "Vindhya Industrial Components LLP",
        "variants": (
            "Vindhya Ind. Components LLP",
            "VINDHYA INDUSTRIAL COMP. LLP",
        ),
        "department": "Manufacturing",
    },
    {
        "canonical": "Tungabhadra Print & Media Pvt Ltd",
        "variants": (
            "Tungabhadra Print and Media P Ltd",
            "TUNGABHADRA PRINT & MEDIA",
        ),
        "department": "Marketing",
    },
    {
        "canonical": "Chambal Energy Equipment Pvt Ltd",
        "variants": (
            "Chambal Energy Equip. Private Limited",
            "CHAMBAL ENERGY EQUIPMENT",
        ),
        "department": "Facilities",
    },
)

PAYMENT_METHODS = ("NEFT", "RTGS", "IMPS", "UPI")
BANK_ACCOUNTS_LAST4 = ("4821", "9034")
TAX_RATES_BPS = (500, 1200, 1800)

INVOICE_FIELDS = (
    "external_record_id",
    "source_type",
    "counterparty_name",
    "reference_number",
    "transaction_date",
    "due_date",
    "amount_minor_units",
    "currency",
    "tax_rate_bps",
    "department",
    "description",
)

PAYMENT_FIELDS = (
    "external_record_id",
    "source_type",
    "counterparty_name",
    "reference_number",
    "transaction_date",
    "amount_minor_units",
    "currency",
    "payment_method",
    "linked_invoice_ref",
    "description",
)

BANK_FIELDS = (
    "external_record_id",
    "source_type",
    "counterparty_name",
    "reference_number",
    "transaction_date",
    "value_date",
    "amount_minor_units",
    "currency",
    "bank_account_last4",
    "narration",
    "description",
)


@dataclass(frozen=True)
class GeneratedDataset:
    """Container for deterministic generated financial records and anomaly manifest."""

    seed: int
    invoices: list[dict[str, Any]]
    payments: list[dict[str, Any]]
    bank_transactions: list[dict[str, Any]]
    anomalies_manifest: dict[str, Any]


def _make_utr(rng: random.Random, txn_date: date, seq: int) -> str:
    """Generate a deterministic synthetic UTR-like bank reference."""
    suffix = rng.randint(1000, 9999)
    return f"HDFCR5{txn_date.strftime('%Y%m%d')}{seq:04d}{suffix}"


def _format_invoice_ref(index: int) -> str:
    return f"INV-2026-{index:04d}"


def _pick_amount_paise(rng: random.Random) -> int:
    """Return a realistic invoice total in integer paise (₹1,500.00 to ₹2,50,000.00)."""
    whole_rupees = rng.randint(1500, 250000)
    extra_paise = rng.choice((0, 0, 0, 25, 50, 75))
    return whole_rupees * 100 + extra_paise


def _make_invoice(
    index: int,
    counterparty: dict[str, Any],
    txn_date: date,
    amount_minor_units: int,
    rng: random.Random,
) -> dict[str, Any]:
    inv_ref = _format_invoice_ref(index)
    due_date = txn_date + timedelta(days=rng.choice((15, 30, 45)))
    return {
        "external_record_id": inv_ref,
        "source_type": "invoice",
        "counterparty_name": counterparty["canonical"],
        "reference_number": inv_ref,
        "transaction_date": txn_date.isoformat(),
        "due_date": due_date.isoformat(),
        "amount_minor_units": amount_minor_units,
        "currency": DEFAULT_CURRENCY,
        "tax_rate_bps": rng.choice(TAX_RATES_BPS),
        "department": counterparty["department"],
        "description": f"Vendor invoice {inv_ref} from {counterparty['canonical']}",
    }


def _make_payment(
    external_id: str,
    counterparty_name: str,
    reference_number: str,
    txn_date: date,
    amount_minor_units: int,
    payment_method: str,
    linked_invoice_ref: str,
    description: str,
) -> dict[str, Any]:
    return {
        "external_record_id": external_id,
        "source_type": "payment",
        "counterparty_name": counterparty_name,
        "reference_number": reference_number,
        "transaction_date": txn_date.isoformat(),
        "amount_minor_units": amount_minor_units,
        "currency": DEFAULT_CURRENCY,
        "payment_method": payment_method,
        "linked_invoice_ref": linked_invoice_ref,
        "description": description,
    }


def _make_bank_txn(
    external_id: str,
    counterparty_name: str | None,
    reference_number: str,
    txn_date: date,
    value_date: date,
    amount_minor_units: int,
    bank_account_last4: str,
    narration: str,
    description: str,
) -> dict[str, Any]:
    return {
        "external_record_id": external_id,
        "source_type": "bank_transaction",
        "counterparty_name": counterparty_name,
        "reference_number": reference_number,
        "transaction_date": txn_date.isoformat(),
        "value_date": value_date.isoformat(),
        "amount_minor_units": amount_minor_units,
        "currency": DEFAULT_CURRENCY,
        "bank_account_last4": bank_account_last4,
        "narration": narration,
        "description": description,
    }


def _scenario_for_index(index: int) -> str:
    """Map invoice index (1..100) to a deterministic reconciliation scenario."""
    if 1 <= index <= 60:
        return "exact_match"
    if 61 <= index <= 66:
        return "missing_payment"
    if 67 <= index <= 72:
        return "missing_bank_transaction"
    if 73 <= index <= 77:
        return "duplicate_record"
    if 78 <= index <= 83:
        return "amount_discrepancy"
    if 84 <= index <= 89:
        return "partial_payment"
    if 90 <= index <= 93:
        return "different_reference_format"
    if 94 <= index <= 97:
        return "counterparty_name_variation"
    if 98 <= index <= 100:
        return "date_offset"
    raise ValueError(f"Unexpected invoice index: {index}")


def generate_dataset(seed: int = DEFAULT_SEED, num_invoices: int = 100) -> GeneratedDataset:
    """Generate a reproducible synthetic dataset with controlled reconciliation anomalies."""
    if num_invoices != 100:
        raise ValueError("The controlled scenario schedule requires num_invoices=100.")

    rng = random.Random(seed)
    base_start = date(2026, 1, 5)

    invoices: list[dict[str, Any]] = []
    payments: list[dict[str, Any]] = []
    bank_transactions: list[dict[str, Any]] = []
    planted_anomalies: list[dict[str, Any]] = []

    pay_seq = 1
    bank_seq = 1

    for idx in range(1, num_invoices + 1):
        scenario = _scenario_for_index(idx)
        counterparty = COUNTERPARTIES[(idx - 1 + rng.randint(0, 2)) % len(COUNTERPARTIES)]
        inv_date = base_start + timedelta(days=rng.randint(0, 75))
        amount_paise = _pick_amount_paise(rng)
        inv_ref = _format_invoice_ref(idx)
        method = rng.choice(PAYMENT_METHODS)
        acct_last4 = rng.choice(BANK_ACCOUNTS_LAST4)

        invoice = _make_invoice(idx, counterparty, inv_date, amount_paise, rng)
        invoices.append(invoice)

        if scenario == "exact_match":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            bnk_id = f"BNK-2026-{bank_seq:04d}"
            bank_seq += 1

            payments.append(
                _make_payment(
                    external_id=pay_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=inv_date,
                    amount_minor_units=amount_paise,
                    payment_method=method,
                    linked_invoice_ref=inv_ref,
                    description=f"{method} settlement for {inv_ref}",
                )
            )
            utr = _make_utr(rng, inv_date, bank_seq)
            bank_transactions.append(
                _make_bank_txn(
                    external_id=bnk_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=inv_date,
                    value_date=inv_date,
                    amount_minor_units=amount_paise,
                    bank_account_last4=acct_last4,
                    narration=f"{method}/{utr}/{inv_ref}/{counterparty['canonical']}",
                    description=f"Bank settlement {inv_ref}",
                )
            )

        elif scenario == "missing_payment":
            if idx <= 64:
                bnk_id = f"BNK-2026-{bank_seq:04d}"
                bank_seq += 1
                bnk_date = inv_date + timedelta(days=1)
                utr = _make_utr(rng, bnk_date, bank_seq)
                bank_transactions.append(
                    _make_bank_txn(
                        external_id=bnk_id,
                        counterparty_name=counterparty["canonical"],
                        reference_number=inv_ref,
                        txn_date=bnk_date,
                        value_date=bnk_date,
                        amount_minor_units=amount_paise,
                        bank_account_last4=acct_last4,
                        narration=f"{method}/{utr}/{inv_ref}/{counterparty['canonical']}",
                        description=f"Unrecorded payment settlement for {inv_ref}",
                    )
                )
                planted_anomalies.append(
                    {
                        "category": "missing_payment",
                        "subtype": "bank_settled_without_payment_entry",
                        "invoice_id": inv_ref,
                        "payment_ids": [],
                        "bank_transaction_ids": [bnk_id],
                        "details": "Invoice and bank transaction exist; payment ledger entry missing.",
                    }
                )
            else:
                planted_anomalies.append(
                    {
                        "category": "missing_payment",
                        "subtype": "unpaid_open_invoice",
                        "invoice_id": inv_ref,
                        "payment_ids": [],
                        "bank_transaction_ids": [],
                        "details": "Open invoice with neither payment nor bank transaction.",
                    }
                )

        elif scenario == "missing_bank_transaction":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            pay_date = inv_date + timedelta(days=1)
            payments.append(
                _make_payment(
                    external_id=pay_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=pay_date,
                    amount_minor_units=amount_paise,
                    payment_method=method,
                    linked_invoice_ref=inv_ref,
                    description=f"{method} payment recorded for {inv_ref}, pending bank clear",
                )
            )
            planted_anomalies.append(
                {
                    "category": "missing_bank_transaction",
                    "subtype": "uncleared_or_missing_bank_row",
                    "invoice_id": inv_ref,
                    "payment_ids": [pay_id],
                    "bank_transaction_ids": [],
                    "details": "Invoice and payment exist; matching bank statement entry missing.",
                }
            )

        elif scenario == "duplicate_record":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            bnk_id = f"BNK-2026-{bank_seq:04d}"
            bank_seq += 1
            utr = _make_utr(rng, inv_date, bank_seq)

            base_payment = _make_payment(
                external_id=pay_id,
                counterparty_name=counterparty["canonical"],
                reference_number=inv_ref,
                txn_date=inv_date,
                amount_minor_units=amount_paise,
                payment_method=method,
                linked_invoice_ref=inv_ref,
                description=f"{method} settlement for {inv_ref}",
            )
            base_bank = _make_bank_txn(
                external_id=bnk_id,
                counterparty_name=counterparty["canonical"],
                reference_number=inv_ref,
                txn_date=inv_date,
                value_date=inv_date,
                amount_minor_units=amount_paise,
                bank_account_last4=acct_last4,
                narration=f"{method}/{utr}/{inv_ref}/{counterparty['canonical']}",
                description=f"Bank settlement {inv_ref}",
            )
            payments.append(base_payment)
            bank_transactions.append(base_bank)

            if idx <= 75:
                dup_pay_id = f"{pay_id}-DUP"
                dup_payment = dict(base_payment)
                dup_payment["external_record_id"] = dup_pay_id
                dup_payment["description"] = f"Duplicate {method} entry for {inv_ref}"
                payments.append(dup_payment)
                planted_anomalies.append(
                    {
                        "category": "duplicate_record",
                        "subtype": "duplicate_payment",
                        "invoice_id": inv_ref,
                        "payment_ids": [pay_id, dup_pay_id],
                        "bank_transaction_ids": [bnk_id],
                        "details": "Duplicate payment ledger entry with identical amount and reference.",
                    }
                )
            else:
                dup_bnk_id = f"{bnk_id}-DUP"
                dup_bank = dict(base_bank)
                dup_bank["external_record_id"] = dup_bnk_id
                dup_bank["description"] = f"Duplicate bank feed row for {inv_ref}"
                bank_transactions.append(dup_bank)
                planted_anomalies.append(
                    {
                        "category": "duplicate_record",
                        "subtype": "duplicate_bank_transaction",
                        "invoice_id": inv_ref,
                        "payment_ids": [pay_id],
                        "bank_transaction_ids": [bnk_id, dup_bnk_id],
                        "details": "Duplicate bank transaction row with identical amount and reference.",
                    }
                )

        elif scenario == "amount_discrepancy":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            bnk_id = f"BNK-2026-{bank_seq:04d}"
            bank_seq += 1
            utr = _make_utr(rng, inv_date, bank_seq)

            if idx <= 80:
                # Bank charge / TDS deduction on both payment and bank settlement
                delta_paise = rng.choice((5900, 11800, 25000))
                settled_paise = max(10000, amount_paise - delta_paise)
                pay_amount = settled_paise
                bank_amount = settled_paise
                subtype = "fee_or_deduction_shortfall"
            else:
                # Payment matches invoice, bank transaction differs by small rounding/overcharge
                delta_paise = rng.choice((10000, 15000, -5000))
                pay_amount = amount_paise
                bank_amount = max(10000, amount_paise + delta_paise)
                subtype = "bank_settlement_amount_mismatch"

            payments.append(
                _make_payment(
                    external_id=pay_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=inv_date,
                    amount_minor_units=pay_amount,
                    payment_method=method,
                    linked_invoice_ref=inv_ref,
                    description=f"{method} settlement for {inv_ref}",
                )
            )
            bank_transactions.append(
                _make_bank_txn(
                    external_id=bnk_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=inv_date,
                    value_date=inv_date,
                    amount_minor_units=bank_amount,
                    bank_account_last4=acct_last4,
                    narration=f"{method}/{utr}/{inv_ref}/{counterparty['canonical']}",
                    description=f"Bank settlement {inv_ref}",
                )
            )
            planted_anomalies.append(
                {
                    "category": "amount_discrepancy",
                    "subtype": subtype,
                    "invoice_id": inv_ref,
                    "payment_ids": [pay_id],
                    "bank_transaction_ids": [bnk_id],
                    "invoice_amount_minor_units": amount_paise,
                    "payment_amount_minor_units": pay_amount,
                    "bank_amount_minor_units": bank_amount,
                    "details": "Amount mismatch in minor units across invoice/payment/bank.",
                }
            )

        elif scenario == "partial_payment":
            if idx <= 86:
                # Two partial installments summing exactly to invoice amount
                first_part = (amount_paise * 60) // 100
                second_part = amount_paise - first_part
                parts = (
                    (first_part, inv_date + timedelta(days=1)),
                    (second_part, inv_date + timedelta(days=5)),
                )
                subtype = "split_installments_full_total"
            else:
                # Single partial payment covering 50% of invoice
                first_part = amount_paise // 2
                parts = ((first_part, inv_date + timedelta(days=2)),)
                subtype = "single_partial_underpayment"

            pay_ids: list[str] = []
            bnk_ids: list[str] = []
            for part_idx, (part_amount, part_date) in enumerate(parts, start=1):
                pay_id = f"PAY-2026-{pay_seq:04d}"
                pay_seq += 1
                bnk_id = f"BNK-2026-{bank_seq:04d}"
                bank_seq += 1
                utr = _make_utr(rng, part_date, bank_seq)
                pay_ids.append(pay_id)
                bnk_ids.append(bnk_id)

                payments.append(
                    _make_payment(
                        external_id=pay_id,
                        counterparty_name=counterparty["canonical"],
                        reference_number=inv_ref,
                        txn_date=part_date,
                        amount_minor_units=part_amount,
                        payment_method=method,
                        linked_invoice_ref=inv_ref,
                        description=f"Installment {part_idx} for {inv_ref}",
                    )
                )
                bank_transactions.append(
                    _make_bank_txn(
                        external_id=bnk_id,
                        counterparty_name=counterparty["canonical"],
                        reference_number=inv_ref,
                        txn_date=part_date,
                        value_date=part_date,
                        amount_minor_units=part_amount,
                        bank_account_last4=acct_last4,
                        narration=f"{method}/{utr}/{inv_ref}/PART-{part_idx}",
                        description=f"Partial settlement {part_idx} for {inv_ref}",
                    )
                )

            planted_anomalies.append(
                {
                    "category": "partial_payment",
                    "subtype": subtype,
                    "invoice_id": inv_ref,
                    "payment_ids": pay_ids,
                    "bank_transaction_ids": bnk_ids,
                    "invoice_amount_minor_units": amount_paise,
                    "settled_amount_minor_units": sum(p[0] for p in parts),
                    "details": "Invoice settled via partial payment(s).",
                }
            )

        elif scenario == "different_reference_format":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            bnk_id = f"BNK-2026-{bank_seq:04d}"
            bank_seq += 1
            utr = _make_utr(rng, inv_date, bank_seq)

            pay_ref = f"INV/2026/{idx:04d}"
            bnk_ref = f"INV2026{idx:04d}"

            payments.append(
                _make_payment(
                    external_id=pay_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=pay_ref,
                    txn_date=inv_date,
                    amount_minor_units=amount_paise,
                    payment_method=method,
                    linked_invoice_ref=pay_ref,
                    description=f"{method} settlement ref {pay_ref}",
                )
            )
            bank_transactions.append(
                _make_bank_txn(
                    external_id=bnk_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=bnk_ref,
                    txn_date=inv_date,
                    value_date=inv_date,
                    amount_minor_units=amount_paise,
                    bank_account_last4=acct_last4,
                    narration=f"{method}/{utr}/REF:{bnk_ref}",
                    description=f"Bank settlement {bnk_ref}",
                )
            )
            planted_anomalies.append(
                {
                    "category": "different_reference_format",
                    "subtype": "delimiter_and_prefix_variation",
                    "invoice_id": inv_ref,
                    "payment_ids": [pay_id],
                    "bank_transaction_ids": [bnk_id],
                    "references": {
                        "invoice": inv_ref,
                        "payment": pay_ref,
                        "bank_transaction": bnk_ref,
                    },
                    "details": "Same underlying invoice reference formatted differently per source.",
                }
            )

        elif scenario == "counterparty_name_variation":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            bnk_id = f"BNK-2026-{bank_seq:04d}"
            bank_seq += 1
            utr = _make_utr(rng, inv_date, bank_seq)

            pay_name = counterparty["variants"][0]
            bnk_name = counterparty["variants"][1]

            payments.append(
                _make_payment(
                    external_id=pay_id,
                    counterparty_name=pay_name,
                    reference_number=inv_ref,
                    txn_date=inv_date,
                    amount_minor_units=amount_paise,
                    payment_method=method,
                    linked_invoice_ref=inv_ref,
                    description=f"{method} settlement for {inv_ref}",
                )
            )
            bank_transactions.append(
                _make_bank_txn(
                    external_id=bnk_id,
                    counterparty_name=bnk_name,
                    reference_number=inv_ref,
                    txn_date=inv_date,
                    value_date=inv_date,
                    amount_minor_units=amount_paise,
                    bank_account_last4=acct_last4,
                    narration=f"{method}/{utr}/{inv_ref}/{bnk_name}",
                    description=f"Bank settlement {inv_ref}",
                )
            )
            planted_anomalies.append(
                {
                    "category": "counterparty_name_variation",
                    "subtype": "casing_abbreviation_or_typo",
                    "invoice_id": inv_ref,
                    "payment_ids": [pay_id],
                    "bank_transaction_ids": [bnk_id],
                    "names": {
                        "invoice": counterparty["canonical"],
                        "payment": pay_name,
                        "bank_transaction": bnk_name,
                    },
                    "details": "Counterparty name varies across invoice, payment, and bank statement.",
                }
            )

        elif scenario == "date_offset":
            pay_id = f"PAY-2026-{pay_seq:04d}"
            pay_seq += 1
            bnk_id = f"BNK-2026-{bank_seq:04d}"
            bank_seq += 1

            pay_date = inv_date + timedelta(days=rng.randint(2, 4))
            bnk_date = pay_date + timedelta(days=rng.randint(2, 3))
            utr = _make_utr(rng, bnk_date, bank_seq)

            payments.append(
                _make_payment(
                    external_id=pay_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=pay_date,
                    amount_minor_units=amount_paise,
                    payment_method=method,
                    linked_invoice_ref=inv_ref,
                    description=f"{method} settlement for {inv_ref}",
                )
            )
            bank_transactions.append(
                _make_bank_txn(
                    external_id=bnk_id,
                    counterparty_name=counterparty["canonical"],
                    reference_number=inv_ref,
                    txn_date=bnk_date,
                    value_date=bnk_date,
                    amount_minor_units=amount_paise,
                    bank_account_last4=acct_last4,
                    narration=f"{method}/{utr}/{inv_ref}/{counterparty['canonical']}",
                    description=f"Bank settlement {inv_ref}",
                )
            )
            planted_anomalies.append(
                {
                    "category": "date_offset",
                    "subtype": "settlement_lag",
                    "invoice_id": inv_ref,
                    "payment_ids": [pay_id],
                    "bank_transaction_ids": [bnk_id],
                    "dates": {
                        "invoice": inv_date.isoformat(),
                        "payment": pay_date.isoformat(),
                        "bank_transaction": bnk_date.isoformat(),
                    },
                    "details": "Payment and bank clearing dates lag behind invoice date by 2-7 days.",
                }
            )

    # Add 2 orphan bank transactions with no invoice or payment match
    orphan_specs = (
        (
            "BNK-2026-ORPHAN-01",
            "Axis Bank Service Fee",
            "FEE-2026-Q1-01",
            date(2026, 2, 15),
            29500,
            "4821",
            "CHG/Q1-MAINTENANCE-FEE",
            "Quarterly bank account maintenance fee with no invoice/payment",
        ),
        (
            "BNK-2026-ORPHAN-02",
            None,
            "UNREF-IMPS-88412",
            date(2026, 3, 2),
            175000,
            "9034",
            "IMPS/88412/UNALLOCATED-RECEIPT",
            "Unreferenced bank transaction without counterparty name or invoice",
        ),
    )
    for ext_id, cp_name, ref, txn_dt, amt, acct, narr, desc in orphan_specs:
        bank_transactions.append(
            _make_bank_txn(
                external_id=ext_id,
                counterparty_name=cp_name,
                reference_number=ref,
                txn_date=txn_dt,
                value_date=txn_dt,
                amount_minor_units=amt,
                bank_account_last4=acct,
                narration=narr,
                description=desc,
            )
        )
        planted_anomalies.append(
            {
                "category": "orphan_bank_transaction",
                "subtype": "unmatched_bank_entry",
                "invoice_id": None,
                "payment_ids": [],
                "bank_transaction_ids": [ext_id],
                "details": desc,
            }
        )

    category_counts: dict[str, int] = {}
    for item in planted_anomalies:
        cat = item["category"]
        category_counts[cat] = category_counts.get(cat, 0) + 1

    manifest = {
        "seed": seed,
        "currency": DEFAULT_CURRENCY,
        "amount_unit": "minor_units_paise",
        "summary": {
            "invoice_count": len(invoices),
            "payment_count": len(payments),
            "bank_transaction_count": len(bank_transactions),
            "exact_match_invoice_count": 60,
            "anomaly_case_count": len(planted_anomalies),
            "anomaly_category_counts": category_counts,
        },
        "planted_anomalies": planted_anomalies,
    }

    return GeneratedDataset(
        seed=seed,
        invoices=invoices,
        payments=payments,
        bank_transactions=bank_transactions,
        anomalies_manifest=manifest,
    )


def _write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: tuple[str, ...]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def write_datasets(dataset: GeneratedDataset, output_dir: Path = DEFAULT_OUTPUT_DIR) -> dict[str, Path]:
    """Write generated datasets and anomaly manifest to CSV and JSON files."""
    output_dir.mkdir(parents=True, exist_ok=True)

    outputs = {
        "invoices_csv": output_dir / "invoices.csv",
        "invoices_json": output_dir / "invoices.json",
        "payments_csv": output_dir / "payments.csv",
        "payments_json": output_dir / "payments.json",
        "bank_transactions_csv": output_dir / "bank_transactions.csv",
        "bank_transactions_json": output_dir / "bank_transactions.json",
        "anomalies_manifest": output_dir / "anomalies_manifest.json",
    }

    _write_csv(outputs["invoices_csv"], dataset.invoices, INVOICE_FIELDS)
    _write_json(outputs["invoices_json"], dataset.invoices)

    _write_csv(outputs["payments_csv"], dataset.payments, PAYMENT_FIELDS)
    _write_json(outputs["payments_json"], dataset.payments)

    _write_csv(outputs["bank_transactions_csv"], dataset.bank_transactions, BANK_FIELDS)
    _write_json(outputs["bank_transactions_json"], dataset.bank_transactions)

    _write_json(outputs["anomalies_manifest"], dataset.anomalies_manifest)
    return outputs


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate synthetic PennyTrail financial datasets.")
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Random seed for deterministic generation (default: {DEFAULT_SEED}).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Target directory for CSV/JSON files (default: {DEFAULT_OUTPUT_DIR}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dataset = generate_dataset(seed=args.seed)
    outputs = write_datasets(dataset, output_dir=args.output_dir)
    summary = dataset.anomalies_manifest["summary"]
    print(
        f"Generated synthetic data (seed={dataset.seed}): "
        f"{summary['invoice_count']} invoices, "
        f"{summary['payment_count']} payments, "
        f"{summary['bank_transaction_count']} bank transactions, "
        f"{summary['anomaly_case_count']} planted anomaly cases."
    )
    for name, path in outputs.items():
        print(f"  - {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
