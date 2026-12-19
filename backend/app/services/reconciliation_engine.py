"""Explainable financial reconciliation matching engine for PennyTrail."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any, Sequence

import numpy as np
from scipy.optimize import linear_sum_assignment

from app.models.reconciliation import SourceType
from app.services.duplicate_detection import DuplicateDetectionResult, detect_duplicates
from app.services.reconciliation_scoring import (
    CandidateMatch,
    ReconcilableRecord,
    ReconciliationConfig,
    generate_candidates,
    score_pair,
    to_reconcilable_record,
)

_PROHIBITIVE_COST = 1_000_000.0


class ReconciliationStatus(str, Enum):
    """Explicit outcome statuses produced by the reconciliation engine."""

    MATCHED_EXACT = "matched_exact"
    SPLIT_MATCHED = "split_matched"
    PARTIALLY_PAID = "partially_paid"
    MATCHED_WITH_DISCREPANCY = "matched_with_discrepancy"
    MISSING_BANK_TRANSACTION = "missing_bank_transaction"
    MISSING_PAYMENT = "missing_payment"
    AMBIGUOUS = "ambiguous"
    CURRENCY_MISMATCH = "currency_mismatch"
    DUPLICATE = "duplicate"
    UNMATCHED_INVOICE = "unmatched_invoice"
    UNMATCHED_PAYMENT = "unmatched_payment"
    ORPHAN_BANK_TRANSACTION = "orphan_bank_transaction"


@dataclass(frozen=True)
class DiscrepancyDetail:
    """Structured explanation of monetary, date, or currency discrepancies."""

    kind: str
    description: str
    expected_amount_paise: int | None = None
    actual_amount_paise: int | None = None
    difference_paise: int | None = None
    currency_expected: str | None = None
    currency_actual: str | None = None
    date_offset_days: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize discrepancy details to a JSON-friendly dictionary."""
        return {
            "kind": self.kind,
            "description": self.description,
            "expected_amount_paise": self.expected_amount_paise,
            "actual_amount_paise": self.actual_amount_paise,
            "difference_paise": self.difference_paise,
            "currency_expected": self.currency_expected,
            "currency_actual": self.currency_actual,
            "date_offset_days": self.date_offset_days,
        }


@dataclass(frozen=True)
class ReconciliationMatch:
    """Structured reconciliation outcome linking related records with explanations."""

    match_id: str
    status: ReconciliationStatus
    invoice_ids: tuple[str, ...]
    payment_ids: tuple[str, ...]
    bank_transaction_ids: tuple[str, ...]
    invoice_amount_paise: int | None
    payment_amount_paise: int | None
    bank_amount_paise: int | None
    remaining_amount_paise: int | None
    currency: str | None
    confidence_score: Decimal | None
    explanations: tuple[str, ...]
    candidate_details: tuple[CandidateMatch, ...] = field(default_factory=tuple)
    discrepancies: tuple[DiscrepancyDetail, ...] = field(default_factory=tuple)
    duplicate_group_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize structured match result to a JSON-friendly dictionary."""
        return {
            "match_id": self.match_id,
            "status": self.status.value,
            "invoice_ids": list(self.invoice_ids),
            "payment_ids": list(self.payment_ids),
            "bank_transaction_ids": list(self.bank_transaction_ids),
            "invoice_amount_paise": self.invoice_amount_paise,
            "payment_amount_paise": self.payment_amount_paise,
            "bank_amount_paise": self.bank_amount_paise,
            "remaining_amount_paise": self.remaining_amount_paise,
            "currency": self.currency,
            "confidence_score": str(self.confidence_score) if self.confidence_score is not None else None,
            "explanations": list(self.explanations),
            "candidate_details": [cand.to_dict() for cand in self.candidate_details],
            "discrepancies": [disc.to_dict() for disc in self.discrepancies],
            "duplicate_group_id": self.duplicate_group_id,
        }


@dataclass(frozen=True)
class ReconciliationSummary:
    """Aggregate counts across all reconciliation outcome statuses."""

    total_invoices: int
    total_payments: int
    total_bank_transactions: int
    total_records: int
    matched_count: int
    unmatched_count: int
    discrepancy_count: int
    status_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary counts to a JSON-friendly dictionary."""
        return {
            "total_invoices": self.total_invoices,
            "total_payments": self.total_payments,
            "total_bank_transactions": self.total_bank_transactions,
            "total_records": self.total_records,
            "matched_count": self.matched_count,
            "unmatched_count": self.unmatched_count,
            "discrepancy_count": self.discrepancy_count,
            "status_counts": dict(self.status_counts),
        }


@dataclass(frozen=True)
class ReconciliationResult:
    """Complete deterministic output of a reconciliation run."""

    summary: ReconciliationSummary
    matches: tuple[ReconciliationMatch, ...]
    duplicate_detection: DuplicateDetectionResult

    def to_dict(self) -> dict[str, Any]:
        """Serialize complete reconciliation result to a JSON-friendly dictionary."""
        return {
            "summary": self.summary.to_dict(),
            "duplicate_detection": self.duplicate_detection.to_metadata_dict(),
            "matches": [match.to_dict() for match in self.matches],
        }


@dataclass(frozen=True)
class _SettlementUnit:
    """Internal unit pairing a payment and/or bank transaction before invoice matching."""

    unit_id: str
    payment: ReconcilableRecord | None
    bank_txn: ReconcilableRecord | None
    pay_bank_candidate: CandidateMatch | None

    @property
    def representative_record(self) -> ReconcilableRecord:
        assert self.payment is not None or self.bank_txn is not None
        return self.payment if self.payment is not None else self.bank_txn

    @property
    def settled_amount_paise(self) -> int:
        if self.payment is not None:
            return self.payment.amount_minor_units
        assert self.bank_txn is not None
        return self.bank_txn.amount_minor_units

    @property
    def currency(self) -> str:
        return self.representative_record.currency


def _solve_global_assignment(
    left_count: int,
    right_count: int,
    eligible_pairs: dict[tuple[int, int], CandidateMatch],
    min_match_score: Decimal,
) -> list[tuple[int, int]]:
    """Solve maximum-weight 1:1 bipartite matching with slack slots via SciPy."""
    if left_count == 0 or right_count == 0 or not eligible_pairs:
        return []

    total_cols = right_count + left_count
    cost_matrix = np.full((left_count, total_cols), _PROHIBITIVE_COST, dtype=np.float64)

    for (i, j), candidate in eligible_pairs.items():
        cost_matrix[i, j] = -float(candidate.total_score)

    slack_cost = -(float(min_match_score) - 0.01)
    for i in range(left_count):
        cost_matrix[i, right_count + i] = slack_cost

    row_ind, col_ind = linear_sum_assignment(cost_matrix)
    assignments: list[tuple[int, int]] = []
    for i, j in zip(row_ind.tolist(), col_ind.tolist(), strict=True):
        if j < right_count and (i, j) in eligible_pairs:
            assignments.append((i, j))
    return assignments


def _is_ambiguous_pair(
    top: CandidateMatch,
    runner_up: CandidateMatch,
    config: ReconciliationConfig,
) -> bool:
    """Return True when two competing 1:1 candidates are too close to auto-select safely."""
    score_gap = top.total_score - runner_up.total_score
    if score_gap > config.ambiguity_margin:
        return False
    # If both tie exactly, or if the best candidate isn't a near-perfect 99+ match,
    # treat the close race as ambiguous instead of guessing.
    return score_gap == Decimal("0.00") or top.total_score < Decimal("99.00")


def _score_invoice_against_unit(
    invoice: ReconcilableRecord,
    unit: _SettlementUnit,
    config: ReconciliationConfig,
) -> tuple[CandidateMatch, CandidateMatch | None]:
    """Score an invoice against a settlement unit (payment, bank, or paired payment+bank)."""
    if unit.payment is not None and unit.bank_txn is not None:
        inv_pay = score_pair(invoice, unit.payment, config)
        inv_bank = score_pair(invoice, unit.bank_txn, config)
        return inv_pay, inv_bank
    if unit.payment is not None:
        return score_pair(invoice, unit.payment, config), None
    assert unit.bank_txn is not None
    return score_pair(invoice, unit.bank_txn, config), None


def _build_settlement_discrepancies(
    invoice: ReconcilableRecord,
    unit: _SettlementUnit,
    inv_primary_cand: CandidateMatch,
    inv_bank_cand: CandidateMatch | None,
) -> tuple[DiscrepancyDetail, ...]:
    """Collect explicit discrepancy objects across invoice, payment, and bank records."""
    discrepancies: list[DiscrepancyDetail] = []
    pay = unit.payment
    bank = unit.bank_txn

    if pay is not None and pay.amount_minor_units != invoice.amount_minor_units:
        diff = pay.amount_minor_units - invoice.amount_minor_units
        discrepancies.append(
            DiscrepancyDetail(
                kind="payment_amount_mismatch",
                description=(
                    f"Payment {pay.external_record_id} amount ({pay.amount_minor_units} paise) "
                    f"differs from invoice {invoice.external_record_id} "
                    f"({invoice.amount_minor_units} paise) by {diff:+d} paise."
                ),
                expected_amount_paise=invoice.amount_minor_units,
                actual_amount_paise=pay.amount_minor_units,
                difference_paise=diff,
            )
        )

    if bank is not None:
        expected_bank = pay.amount_minor_units if pay is not None else invoice.amount_minor_units
        if bank.amount_minor_units != expected_bank:
            diff = bank.amount_minor_units - expected_bank
            discrepancies.append(
                DiscrepancyDetail(
                    kind="bank_amount_mismatch",
                    description=(
                        f"Bank transaction {bank.external_record_id} amount ({bank.amount_minor_units} paise) "
                        f"differs from expected settlement ({expected_bank} paise) by {diff:+d} paise."
                    ),
                    expected_amount_paise=expected_bank,
                    actual_amount_paise=bank.amount_minor_units,
                    difference_paise=diff,
                )
            )
        elif pay is not None and bank.amount_minor_units != invoice.amount_minor_units and not discrepancies:
            diff = bank.amount_minor_units - invoice.amount_minor_units
            discrepancies.append(
                DiscrepancyDetail(
                    kind="bank_amount_mismatch",
                    description=(
                        f"Bank amount ({bank.amount_minor_units} paise) differs from invoice "
                        f"({invoice.amount_minor_units} paise) by {diff:+d} paise."
                    ),
                    expected_amount_paise=invoice.amount_minor_units,
                    actual_amount_paise=bank.amount_minor_units,
                    difference_paise=diff,
                )
            )

    if inv_primary_cand.date_difference_days != 0:
        discrepancies.append(
            DiscrepancyDetail(
                kind="date_offset",
                description=(
                    f"Settlement date offset of {inv_primary_cand.date_difference_days:+d} day(s) "
                    f"relative to invoice date {invoice.transaction_date.isoformat()}."
                ),
                date_offset_days=inv_primary_cand.date_difference_days,
            )
        )
    elif inv_bank_cand is not None and inv_bank_cand.date_difference_days != 0:
        discrepancies.append(
            DiscrepancyDetail(
                kind="date_offset",
                description=(
                    f"Bank date offset of {inv_bank_cand.date_difference_days:+d} day(s) "
                    f"relative to invoice date {invoice.transaction_date.isoformat()}."
                ),
                date_offset_days=inv_bank_cand.date_difference_days,
            )
        )

    return tuple(discrepancies)


def _find_exact_sum_subset(
    units: Sequence[_SettlementUnit],
    target_paise: int,
) -> list[int] | None:
    """Deterministically find a subset of >= 2 unit indices whose amounts equal target_paise."""
    if len(units) < 2 or len(units) > 12:
        return None
    amounts = [u.settled_amount_paise for u in units]
    n = len(amounts)
    for mask in range(1, 1 << n):
        if mask.bit_count() < 2:
            continue
        subset_indices = [idx for idx in range(n) if mask & (1 << idx)]
        if sum(amounts[idx] for idx in subset_indices) == target_paise:
            return subset_indices
    return None


def reconcile_records(
    invoices: Sequence[Any],
    payments: Sequence[Any],
    bank_transactions: Sequence[Any],
    *,
    config: ReconciliationConfig | None = None,
) -> ReconciliationResult:
    """Run deterministic, explainable 3-way reconciliation across invoices, payments, and bank rows.

    Preserves every record (including duplicates, discrepancies, split/partial payments,
    ambiguous candidates, currency mismatches, and unmatched/orphan records) without discarding rows.
    """
    cfg = config or ReconciliationConfig()

    norm_invoices = sorted(
        (to_reconcilable_record(rec) for rec in invoices),
        key=lambda r: (r.external_record_id, r.record_id),
    )
    norm_payments = sorted(
        (to_reconcilable_record(rec) for rec in payments),
        key=lambda r: (r.external_record_id, r.record_id),
    )
    norm_bank_txns = sorted(
        (to_reconcilable_record(rec) for rec in bank_transactions),
        key=lambda r: (r.external_record_id, r.record_id),
    )

    all_records = [*norm_invoices, *norm_payments, *norm_bank_txns]
    dup_result = detect_duplicates(all_records)

    dup_group_peers: dict[str, list[str]] = {
        group.group_id: list(group.external_record_ids) for group in dup_result.groups
    }

    primary_invoices: list[ReconcilableRecord] = []
    primary_payments: list[ReconcilableRecord] = []
    primary_bank_txns: list[ReconcilableRecord] = []
    primary_dup_group_by_ext: dict[tuple[str, str], str] = {}

    matches: list[ReconciliationMatch] = []
    match_seq = 1

    def next_match_id() -> str:
        nonlocal match_seq
        val = f"REC-{match_seq:04d}"
        match_seq += 1
        return val

    for rec, flag in zip(all_records, dup_result.flags_by_index, strict=True):
        if flag.is_duplicate and flag.duplicate_group_id is not None:
            primary_dup_group_by_ext[(rec.source_type, rec.external_record_id)] = flag.duplicate_group_id

        if flag.is_repeat_occurrence:
            peers = dup_group_peers.get(flag.duplicate_group_id or "", [])
            matches.append(
                ReconciliationMatch(
                    match_id=next_match_id(),
                    status=ReconciliationStatus.DUPLICATE,
                    invoice_ids=(rec.external_record_id,)
                    if rec.source_type == SourceType.INVOICE.value
                    else (),
                    payment_ids=(rec.external_record_id,)
                    if rec.source_type == SourceType.PAYMENT.value
                    else (),
                    bank_transaction_ids=(rec.external_record_id,)
                    if rec.source_type == SourceType.BANK_TRANSACTION.value
                    else (),
                    invoice_amount_paise=rec.amount_minor_units
                    if rec.source_type == SourceType.INVOICE.value
                    else None,
                    payment_amount_paise=rec.amount_minor_units
                    if rec.source_type == SourceType.PAYMENT.value
                    else None,
                    bank_amount_paise=rec.amount_minor_units
                    if rec.source_type == SourceType.BANK_TRANSACTION.value
                    else None,
                    remaining_amount_paise=None,
                    currency=rec.currency,
                    confidence_score=None,
                    explanations=(
                        f"Repeat occurrence #{flag.occurrence_number} in duplicate group "
                        f"{flag.duplicate_group_id} ({flag.reason}); peers={peers}. "
                        "Preserved for auditability and excluded from duplicate settlement.",
                    ),
                    duplicate_group_id=flag.duplicate_group_id,
                )
            )
            continue

        if rec.source_type == SourceType.INVOICE.value:
            primary_invoices.append(rec)
        elif rec.source_type == SourceType.PAYMENT.value:
            primary_payments.append(rec)
        elif rec.source_type == SourceType.BANK_TRANSACTION.value:
            primary_bank_txns.append(rec)

    # ------------------------------------------------------------------
    # Stage A: Payment <-> Bank Transaction 1:1 global assignment
    # ------------------------------------------------------------------
    pay_bank_candidates = generate_candidates(primary_payments, primary_bank_txns, cfg)
    pb_eligible_by_pay: dict[int, list[tuple[int, CandidateMatch]]] = {}
    pb_eligible_by_bank: dict[int, list[tuple[int, CandidateMatch]]] = {}
    pay_idx_map = {rec.external_record_id: i for i, rec in enumerate(primary_payments)}
    bank_idx_map = {rec.external_record_id: j for j, rec in enumerate(primary_bank_txns)}

    pb_eligible_pairs: dict[tuple[int, int], CandidateMatch] = {}
    for cand in pay_bank_candidates:
        if not cand.eligible:
            continue
        i = pay_idx_map[cand.left_external_id]
        j = bank_idx_map[cand.right_external_id]
        pb_eligible_pairs[(i, j)] = cand
        pb_eligible_by_pay.setdefault(i, []).append((j, cand))
        pb_eligible_by_bank.setdefault(j, []).append((i, cand))

    # Guard against genuinely ambiguous Payment <-> Bank pairings (e.g., missing refs + tied scores)
    ambiguous_pay_indices: set[int] = set()
    ambiguous_bank_indices: set[int] = set()
    for i, cands in pb_eligible_by_pay.items():
        if len(cands) >= 2:
            cands_sorted = sorted(cands, key=lambda item: (-item[1].total_score, item[0]))
            if _is_ambiguous_pair(cands_sorted[0][1], cands_sorted[1][1], cfg):
                ambiguous_pay_indices.add(i)
    for j, cands in pb_eligible_by_bank.items():
        if len(cands) >= 2:
            cands_sorted = sorted(cands, key=lambda item: (-item[1].total_score, item[0]))
            if _is_ambiguous_pair(cands_sorted[0][1], cands_sorted[1][1], cfg):
                ambiguous_bank_indices.add(j)

    filtered_pb_pairs = {
        (i, j): cand
        for (i, j), cand in pb_eligible_pairs.items()
        if i not in ambiguous_pay_indices and j not in ambiguous_bank_indices
    }
    pb_assignments = _solve_global_assignment(
        len(primary_payments),
        len(primary_bank_txns),
        filtered_pb_pairs,
        cfg.min_match_score,
    )

    paired_pays: set[int] = set()
    paired_banks: set[int] = set()
    settlement_units: list[_SettlementUnit] = []
    unit_seq = 1

    for i, j in sorted(pb_assignments):
        paired_pays.add(i)
        paired_banks.add(j)
        settlement_units.append(
            _SettlementUnit(
                unit_id=f"UNIT-{unit_seq:04d}",
                payment=primary_payments[i],
                bank_txn=primary_bank_txns[j],
                pay_bank_candidate=filtered_pb_pairs[(i, j)],
            )
        )
        unit_seq += 1

    for i, pay in enumerate(primary_payments):
        if i not in paired_pays:
            settlement_units.append(
                _SettlementUnit(
                    unit_id=f"UNIT-{unit_seq:04d}",
                    payment=pay,
                    bank_txn=None,
                    pay_bank_candidate=None,
                )
            )
            unit_seq += 1

    for j, bank in enumerate(primary_bank_txns):
        if j not in paired_banks:
            settlement_units.append(
                _SettlementUnit(
                    unit_id=f"UNIT-{unit_seq:04d}",
                    payment=None,
                    bank_txn=bank,
                    pay_bank_candidate=None,
                )
            )
            unit_seq += 1

    # ------------------------------------------------------------------
    # Stage B: Score Invoices against Settlement Units & check blockers
    # ------------------------------------------------------------------
    unit_scores: dict[tuple[int, int], tuple[CandidateMatch, CandidateMatch | None]] = {}
    eligible_by_inv: dict[int, list[tuple[int, CandidateMatch]]] = {}
    eligible_by_unit: dict[int, list[tuple[int, CandidateMatch]]] = {}
    currency_blocked_by_inv: dict[int, list[tuple[int, CandidateMatch]]] = {}
    currency_blocked_by_unit: dict[int, list[tuple[int, CandidateMatch]]] = {}

    for inv_idx, inv in enumerate(primary_invoices):
        for unit_idx, unit in enumerate(settlement_units):
            primary_cand, bank_cand = _score_invoice_against_unit(inv, unit, cfg)
            unit_scores[(inv_idx, unit_idx)] = (primary_cand, bank_cand)

            if primary_cand.eligible:
                eligible_by_inv.setdefault(inv_idx, []).append((unit_idx, primary_cand))
                eligible_by_unit.setdefault(unit_idx, []).append((inv_idx, primary_cand))
            elif (
                not primary_cand.currency_compatible
                and not primary_cand.reference_conflict
                and primary_cand.total_score >= cfg.min_match_score
            ):
                currency_blocked_by_inv.setdefault(inv_idx, []).append((unit_idx, primary_cand))
                currency_blocked_by_unit.setdefault(unit_idx, []).append((inv_idx, primary_cand))

    # Ambiguity detection on Invoice <-> SettlementUnit before split/1:1 assignment:
    # Two units targeting the SAME invoice via exact reference are split candidates (not ambiguous),
    # whereas unreferenced/competing 1:1 candidates within ambiguity_margin ARE ambiguous.
    ambiguous_inv_indices: set[int] = set()
    ambiguous_unit_indices: set[int] = set()

    for unit_idx, inv_cands in eligible_by_unit.items():
        if len(inv_cands) >= 2:
            cands_sorted = sorted(inv_cands, key=lambda item: (-item[1].total_score, item[0]))
            if _is_ambiguous_pair(cands_sorted[0][1], cands_sorted[1][1], cfg):
                ambiguous_unit_indices.add(unit_idx)
                for inv_idx, cand in cands_sorted:
                    if cands_sorted[0][1].total_score - cand.total_score <= cfg.ambiguity_margin:
                        ambiguous_inv_indices.add(inv_idx)

    for inv_idx, unit_cands in eligible_by_inv.items():
        if len(unit_cands) >= 2:
            cands_sorted = sorted(unit_cands, key=lambda item: (-item[1].total_score, item[0]))
            top_cand = cands_sorted[0][1]
            second_cand = cands_sorted[1][1]
            # If both units explicitly match this invoice's reference, they belong to a split/partial group,
            # NOT an ambiguous 1:1 tie—unless they are full-amount indistinguishable duplicates.
            both_ref_matched = top_cand.reference_matched and second_cand.reference_matched
            if not both_ref_matched and _is_ambiguous_pair(top_cand, second_cand, cfg):
                ambiguous_inv_indices.add(inv_idx)
                for u_idx, cand in cands_sorted:
                    if top_cand.total_score - cand.total_score <= cfg.ambiguity_margin:
                        ambiguous_unit_indices.add(u_idx)

    assigned_inv_indices: set[int] = set()
    assigned_unit_indices: set[int] = set()

    # Group connected ambiguous invoices and units into single AMBIGUOUS clusters
    ambiguous_clusters_visited_invs: set[int] = set()
    ambiguous_clusters_visited_units: set[int] = set()

    for seed_inv in sorted(ambiguous_inv_indices):
        if seed_inv in ambiguous_clusters_visited_invs:
            continue
        cluster_invs: set[int] = set()
        cluster_units: set[int] = set()
        stack: list[tuple[str, int]] = [("inv", seed_inv)]

        while stack:
            kind, idx = stack.pop()
            if kind == "inv":
                if idx in cluster_invs:
                    continue
                cluster_invs.add(idx)
                for u_idx, _ in eligible_by_inv.get(idx, []):
                    if u_idx in ambiguous_unit_indices and u_idx not in cluster_units:
                        stack.append(("unit", u_idx))
            else:
                if idx in cluster_units:
                    continue
                cluster_units.add(idx)
                for i_idx, _ in eligible_by_unit.get(idx, []):
                    if i_idx in ambiguous_inv_indices and i_idx not in cluster_invs:
                        stack.append(("inv", i_idx))

        ambiguous_clusters_visited_invs.update(cluster_invs)
        ambiguous_clusters_visited_units.update(cluster_units)
        assigned_inv_indices.update(cluster_invs)
        assigned_unit_indices.update(cluster_units)

        sorted_invs = sorted(cluster_invs)
        sorted_units = sorted(cluster_units)
        cands = [
            unit_scores[(i_idx, u_idx)][0]
            for i_idx in sorted_invs
            for u_idx in sorted_units
            if (i_idx, u_idx) in unit_scores and unit_scores[(i_idx, u_idx)][0].eligible
        ]
        cands.sort(key=lambda c: (-c.total_score, c.left_external_id, c.right_external_id))

        inv_ids = tuple(primary_invoices[idx].external_record_id for idx in sorted_invs)
        pay_ids = tuple(
            settlement_units[u_idx].payment.external_record_id
            for u_idx in sorted_units
            if settlement_units[u_idx].payment is not None
        )
        bank_ids = tuple(
            settlement_units[u_idx].bank_txn.external_record_id
            for u_idx in sorted_units
            if settlement_units[u_idx].bank_txn is not None
        )
        matches.append(
            ReconciliationMatch(
                match_id=next_match_id(),
                status=ReconciliationStatus.AMBIGUOUS,
                invoice_ids=inv_ids,
                payment_ids=pay_ids,
                bank_transaction_ids=bank_ids,
                invoice_amount_paise=primary_invoices[sorted_invs[0]].amount_minor_units
                if len(sorted_invs) == 1
                else None,
                payment_amount_paise=settlement_units[sorted_units[0]].payment.amount_minor_units
                if len(sorted_units) == 1 and settlement_units[sorted_units[0]].payment is not None
                else None,
                bank_amount_paise=settlement_units[sorted_units[0]].bank_txn.amount_minor_units
                if len(sorted_units) == 1 and settlement_units[sorted_units[0]].bank_txn is not None
                else None,
                remaining_amount_paise=None,
                currency=primary_invoices[sorted_invs[0]].currency,
                confidence_score=cands[0].total_score if cands else None,
                explanations=(
                    f"Ambiguous match cluster across invoices={list(inv_ids)}, "
                    f"payments={list(pay_ids)}, bank_transactions={list(bank_ids)}: "
                    f"competing candidates scored within {cfg.ambiguity_margin} points.",
                ),
                candidate_details=tuple(cands),
            )
        )

    # ------------------------------------------------------------------
    # Stage C: Split & Partial Payment Resolution
    # ------------------------------------------------------------------
    for inv_idx, inv in enumerate(primary_invoices):
        if inv_idx in assigned_inv_indices:
            continue

        candidate_units: list[tuple[int, CandidateMatch]] = []
        for u_idx, cand in eligible_by_inv.get(inv_idx, []):
            if u_idx in assigned_unit_indices:
                continue
            # Ensure this unit doesn't strictly belong to another invoice via better score
            best_for_unit = max(
                (
                    other_cand.total_score
                    for other_inv_idx, other_cand in eligible_by_unit.get(u_idx, [])
                    if other_inv_idx not in assigned_inv_indices
                ),
                default=cand.total_score,
            )
            if cand.total_score < best_for_unit:
                continue
            if cand.reference_matched or cand.total_score >= Decimal("75.00"):
                candidate_units.append((u_idx, cand))

        if not candidate_units:
            continue

        candidate_units.sort(key=lambda item: item[0])
        is_multi_unit = len(candidate_units) >= 2
        is_single_partial = len(candidate_units) == 1 and candidate_units[0][1].is_partial_amount

        if not (is_multi_unit or is_single_partial):
            continue

        chosen_items = candidate_units
        if is_multi_unit:
            total_candidate_paise = sum(
                settlement_units[u_idx].settled_amount_paise for u_idx, _ in candidate_units
            )
            if total_candidate_paise > inv.amount_minor_units:
                subset = _find_exact_sum_subset(
                    [settlement_units[u_idx] for u_idx, _ in candidate_units],
                    inv.amount_minor_units,
                )
                if subset is not None:
                    chosen_items = [candidate_units[pos] for pos in subset]

        chosen_units = [settlement_units[u_idx] for u_idx, _ in chosen_items]
        chosen_cands = [cand for _, cand in chosen_items]

        total_paid_paise = sum(u.settled_amount_paise for u in chosen_units)
        bank_vals = [u.bank_txn.amount_minor_units for u in chosen_units if u.bank_txn is not None]
        pay_vals = [u.payment.amount_minor_units for u in chosen_units if u.payment is not None]
        total_payment_paise = sum(pay_vals) if pay_vals else None
        total_bank_paise = sum(bank_vals) if bank_vals else None
        remaining_paise = inv.amount_minor_units - total_paid_paise

        avg_score = (
            sum((c.total_score for c in chosen_cands), Decimal("0.00")) / Decimal(len(chosen_cands))
        ).quantize(Decimal("0.01"))

        discrepancies: list[DiscrepancyDetail] = []
        explanations: list[str] = []

        if remaining_paise == 0 and len(chosen_units) >= 2:
            status = ReconciliationStatus.SPLIT_MATCHED
            explanations.append(
                f"Split settlement: {len(chosen_units)} payments combine to exact invoice total "
                f"({inv.amount_minor_units} paise)."
            )
        elif remaining_paise > 0:
            status = ReconciliationStatus.PARTIALLY_PAID
            explanations.append(
                f"Partial payment: {total_paid_paise} of {inv.amount_minor_units} paise settled "
                f"({remaining_paise} paise remaining)."
            )
            discrepancies.append(
                DiscrepancyDetail(
                    kind="partial_payment_shortfall",
                    description=f"Remaining unpaid balance of {remaining_paise} paise.",
                    expected_amount_paise=inv.amount_minor_units,
                    actual_amount_paise=total_paid_paise,
                    difference_paise=-remaining_paise,
                )
            )
        else:
            status = ReconciliationStatus.MATCHED_WITH_DISCREPANCY
            overpaid = -remaining_paise
            explanations.append(
                f"Overpayment across {len(chosen_units)} linked entries: {total_paid_paise} paise "
                f"exceeds invoice {inv.amount_minor_units} paise by {overpaid} paise."
            )
            discrepancies.append(
                DiscrepancyDetail(
                    kind="overpayment_discrepancy",
                    description=f"Combined settlement exceeds invoice by {overpaid} paise.",
                    expected_amount_paise=inv.amount_minor_units,
                    actual_amount_paise=total_paid_paise,
                    difference_paise=overpaid,
                )
            )

        for cand in chosen_cands:
            explanations.extend(cand.reasons)

        matches.append(
            ReconciliationMatch(
                match_id=next_match_id(),
                status=status,
                invoice_ids=(inv.external_record_id,),
                payment_ids=tuple(u.payment.external_record_id for u in chosen_units if u.payment is not None),
                bank_transaction_ids=tuple(
                    u.bank_txn.external_record_id for u in chosen_units if u.bank_txn is not None
                ),
                invoice_amount_paise=inv.amount_minor_units,
                payment_amount_paise=total_payment_paise,
                bank_amount_paise=total_bank_paise,
                remaining_amount_paise=max(0, remaining_paise),
                currency=inv.currency,
                confidence_score=avg_score,
                explanations=tuple(dict.fromkeys(explanations)),
                candidate_details=tuple(chosen_cands),
                discrepancies=tuple(discrepancies),
            )
        )
        assigned_inv_indices.add(inv_idx)
        for u_idx, _ in chosen_items:
            assigned_unit_indices.add(u_idx)

    # ------------------------------------------------------------------
    # Stage D: Global 1:1 Assignment for remaining Invoices <-> Units
    # ------------------------------------------------------------------
    rem_invs = [i for i in range(len(primary_invoices)) if i not in assigned_inv_indices]
    rem_units = [u for u in range(len(settlement_units)) if u not in assigned_unit_indices]

    inv_pos = {orig_idx: pos for pos, orig_idx in enumerate(rem_invs)}
    unit_pos = {orig_idx: pos for pos, orig_idx in enumerate(rem_units)}

    global_pairs: dict[tuple[int, int], CandidateMatch] = {}
    for orig_inv in rem_invs:
        for orig_unit, cand in eligible_by_inv.get(orig_inv, []):
            if orig_unit in unit_pos:
                global_pairs[(inv_pos[orig_inv], unit_pos[orig_unit])] = cand

    global_assignments = _solve_global_assignment(
        len(rem_invs),
        len(rem_units),
        global_pairs,
        cfg.min_match_score,
    )

    for r_i, r_j in sorted(global_assignments):
        inv_idx = rem_invs[r_i]
        unit_idx = rem_units[r_j]
        assigned_inv_indices.add(inv_idx)
        assigned_unit_indices.add(unit_idx)

        inv = primary_invoices[inv_idx]
        unit = settlement_units[unit_idx]
        primary_cand, bank_cand = unit_scores[(inv_idx, unit_idx)]

        pay = unit.payment
        bank = unit.bank_txn
        pay_amt = pay.amount_minor_units if pay is not None else None
        bank_amt = bank.amount_minor_units if bank is not None else None
        discrepancies = _build_settlement_discrepancies(inv, unit, primary_cand, bank_cand)

        explanations: list[str] = list(primary_cand.reasons)
        candidate_details: list[CandidateMatch] = [primary_cand]
        if unit.pay_bank_candidate is not None:
            candidate_details.append(unit.pay_bank_candidate)
        if bank_cand is not None:
            candidate_details.append(bank_cand)

        dup_group_id = None
        for rec in (inv, pay, bank):
            if rec is not None and (rec.source_type, rec.external_record_id) in primary_dup_group_by_ext:
                dup_group_id = primary_dup_group_by_ext[(rec.source_type, rec.external_record_id)]
                peers = dup_group_peers.get(dup_group_id, [])
                explanations.append(
                    f"Duplicate group {dup_group_id} detected for {rec.external_record_id} "
                    f"(all group records: {peers})."
                )

        if pay is not None and bank is not None:
            if inv.amount_minor_units == pay.amount_minor_units == bank.amount_minor_units:
                status = ReconciliationStatus.MATCHED_EXACT
                remaining_paise = 0
            else:
                status = ReconciliationStatus.MATCHED_WITH_DISCREPANCY
                remaining_paise = max(0, inv.amount_minor_units - bank.amount_minor_units)
        elif pay is not None:
            status = ReconciliationStatus.MISSING_BANK_TRANSACTION
            remaining_paise = max(0, inv.amount_minor_units - pay.amount_minor_units)
            explanations.append(
                f"Payment {pay.external_record_id} is linked to {inv.external_record_id}, "
                "but no matching bank transaction was found."
            )
        else:
            assert bank is not None
            status = ReconciliationStatus.MISSING_PAYMENT
            remaining_paise = max(0, inv.amount_minor_units - bank.amount_minor_units)
            explanations.append(
                f"Bank transaction {bank.external_record_id} matches {inv.external_record_id}, "
                "but the payment ledger entry is missing."
            )

        matches.append(
            ReconciliationMatch(
                match_id=next_match_id(),
                status=status,
                invoice_ids=(inv.external_record_id,),
                payment_ids=(pay.external_record_id,) if pay is not None else (),
                bank_transaction_ids=(bank.external_record_id,) if bank is not None else (),
                invoice_amount_paise=inv.amount_minor_units,
                payment_amount_paise=pay_amt,
                bank_amount_paise=bank_amt,
                remaining_amount_paise=remaining_paise,
                currency=inv.currency,
                confidence_score=primary_cand.total_score,
                explanations=tuple(dict.fromkeys(explanations)),
                candidate_details=tuple(candidate_details),
                discrepancies=discrepancies,
                duplicate_group_id=dup_group_id,
            )
        )

    # ------------------------------------------------------------------
    # Stage E: Currency Mismatches, Unmatched Invoices/Payments, & Orphan Bank Rows
    # ------------------------------------------------------------------
    currency_handled_units: set[int] = set()

    for inv_idx, inv in enumerate(primary_invoices):
        if inv_idx in assigned_inv_indices:
            continue

        curr_cands = [
            (u_idx, cand)
            for u_idx, cand in currency_blocked_by_inv.get(inv_idx, [])
            if u_idx not in assigned_unit_indices and u_idx not in currency_handled_units
        ]
        if curr_cands:
            u_idx, cand = max(curr_cands, key=lambda item: item[1].total_score)
            unit = settlement_units[u_idx]
            currency_handled_units.add(u_idx)
            assigned_unit_indices.add(u_idx)
            assigned_inv_indices.add(inv_idx)

            disc = DiscrepancyDetail(
                kind="currency_mismatch",
                description=(
                    f"Blocked auto-match due to currency mismatch: invoice {inv.external_record_id} "
                    f"is in {inv.currency} while settlement is in {unit.currency}."
                ),
                expected_amount_paise=inv.amount_minor_units,
                actual_amount_paise=unit.settled_amount_paise,
                currency_expected=inv.currency,
                currency_actual=unit.currency,
            )
            matches.append(
                ReconciliationMatch(
                    match_id=next_match_id(),
                    status=ReconciliationStatus.CURRENCY_MISMATCH,
                    invoice_ids=(inv.external_record_id,),
                    payment_ids=(unit.payment.external_record_id,) if unit.payment else (),
                    bank_transaction_ids=(unit.bank_txn.external_record_id,) if unit.bank_txn else (),
                    invoice_amount_paise=inv.amount_minor_units,
                    payment_amount_paise=unit.payment.amount_minor_units if unit.payment else None,
                    bank_amount_paise=unit.bank_txn.amount_minor_units if unit.bank_txn else None,
                    remaining_amount_paise=inv.amount_minor_units,
                    currency=inv.currency,
                    confidence_score=cand.total_score,
                    explanations=(
                        f"Strong heuristic link ({cand.total_score}/100) blocked by currency mismatch "
                        f"({inv.currency} vs {unit.currency}).",
                        *cand.reasons,
                    ),
                    candidate_details=(cand,),
                    discrepancies=(disc,),
                )
            )
            continue

        matches.append(
            ReconciliationMatch(
                match_id=next_match_id(),
                status=ReconciliationStatus.UNMATCHED_INVOICE,
                invoice_ids=(inv.external_record_id,),
                payment_ids=(),
                bank_transaction_ids=(),
                invoice_amount_paise=inv.amount_minor_units,
                payment_amount_paise=None,
                bank_amount_paise=None,
                remaining_amount_paise=inv.amount_minor_units,
                currency=inv.currency,
                confidence_score=None,
                explanations=(
                    f"No eligible payment or bank transaction matched invoice {inv.external_record_id}.",
                ),
            )
        )

    for unit_idx, unit in enumerate(settlement_units):
        if unit_idx in assigned_unit_indices:
            continue

        pay = unit.payment
        bank = unit.bank_txn
        unit_curr_cands = currency_blocked_by_unit.get(unit_idx, [])
        if unit_curr_cands:
            inv_idx, cand = max(unit_curr_cands, key=lambda item: item[1].total_score)
            inv = primary_invoices[inv_idx]
            disc = DiscrepancyDetail(
                kind="currency_mismatch",
                description=(
                    f"Blocked auto-match due to currency mismatch: settlement {unit.representative_record.external_record_id} "
                    f"is in {unit.currency} while invoice {inv.external_record_id} is in {inv.currency}."
                ),
                expected_amount_paise=inv.amount_minor_units,
                actual_amount_paise=unit.settled_amount_paise,
                currency_expected=inv.currency,
                currency_actual=unit.currency,
            )
            matches.append(
                ReconciliationMatch(
                    match_id=next_match_id(),
                    status=ReconciliationStatus.CURRENCY_MISMATCH,
                    invoice_ids=(inv.external_record_id,),
                    payment_ids=(pay.external_record_id,) if pay is not None else (),
                    bank_transaction_ids=(bank.external_record_id,) if bank is not None else (),
                    invoice_amount_paise=inv.amount_minor_units,
                    payment_amount_paise=pay.amount_minor_units if pay is not None else None,
                    bank_amount_paise=bank.amount_minor_units if bank is not None else None,
                    remaining_amount_paise=None,
                    currency=unit.currency,
                    confidence_score=cand.total_score,
                    explanations=(
                        f"Strong heuristic link ({cand.total_score}/100) blocked by currency mismatch "
                        f"({inv.currency} vs {unit.currency}).",
                        *cand.reasons,
                    ),
                    candidate_details=(cand,),
                    discrepancies=(disc,),
                )
            )
            continue

        if pay is not None:
            status = ReconciliationStatus.UNMATCHED_PAYMENT
            expl = (
                f"Payment {pay.external_record_id} has no matching invoice"
                + (
                    f" (linked with bank transaction {bank.external_record_id})."
                    if bank is not None
                    else " or bank transaction."
                )
            )
        else:
            assert bank is not None
            status = ReconciliationStatus.ORPHAN_BANK_TRANSACTION
            expl = (
                f"Orphan bank transaction {bank.external_record_id} has no matching invoice or payment."
            )

        matches.append(
            ReconciliationMatch(
                match_id=next_match_id(),
                status=status,
                invoice_ids=(),
                payment_ids=(pay.external_record_id,) if pay is not None else (),
                bank_transaction_ids=(bank.external_record_id,) if bank is not None else (),
                invoice_amount_paise=None,
                payment_amount_paise=pay.amount_minor_units if pay is not None else None,
                bank_amount_paise=bank.amount_minor_units if bank is not None else None,
                remaining_amount_paise=None,
                currency=unit.currency,
                confidence_score=None,
                explanations=(expl,),
                candidate_details=(unit.pay_bank_candidate,) if unit.pay_bank_candidate else (),
            )
        )

    # Sort matches deterministically by match_id
    matches.sort(key=lambda m: m.match_id)

    status_counts: dict[str, int] = {}
    for m in matches:
        key = m.status.value
        status_counts[key] = status_counts.get(key, 0) + 1

    matched_statuses = {
        ReconciliationStatus.MATCHED_EXACT,
        ReconciliationStatus.SPLIT_MATCHED,
    }
    discrepancy_statuses = {
        ReconciliationStatus.PARTIALLY_PAID,
        ReconciliationStatus.MATCHED_WITH_DISCREPANCY,
        ReconciliationStatus.MISSING_BANK_TRANSACTION,
        ReconciliationStatus.MISSING_PAYMENT,
        ReconciliationStatus.AMBIGUOUS,
        ReconciliationStatus.CURRENCY_MISMATCH,
        ReconciliationStatus.DUPLICATE,
    }
    unmatched_statuses = {
        ReconciliationStatus.UNMATCHED_INVOICE,
        ReconciliationStatus.UNMATCHED_PAYMENT,
        ReconciliationStatus.ORPHAN_BANK_TRANSACTION,
    }

    matched_count = sum(1 for m in matches if m.status in matched_statuses)
    discrepancy_count = sum(1 for m in matches if m.status in discrepancy_statuses)
    unmatched_count = sum(1 for m in matches if m.status in unmatched_statuses)

    summary = ReconciliationSummary(
        total_invoices=len(norm_invoices),
        total_payments=len(norm_payments),
        total_bank_transactions=len(norm_bank_txns),
        total_records=len(all_records),
        matched_count=matched_count,
        unmatched_count=unmatched_count,
        discrepancy_count=discrepancy_count,
        status_counts=status_counts,
    )

    return ReconciliationResult(
        summary=summary,
        matches=tuple(matches),
        duplicate_detection=dup_result,
    )
