"""Candidate generation and explainable scoring for PennyTrail reconciliation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Any, Sequence

from app.services.normalization import (
    normalize_counterparty_name,
    normalize_currency,
    normalize_minor_units_to_paise,
    normalize_reference,
)

_LEGAL_SUFFIX_STRIP_RE = re.compile(r"\s+(?:pvt\s+ltd|ltd|llp)$")
_NARRATION_SPLIT_RE = re.compile(r"[/|\s,;]+")
_TWO_DP = Decimal("0.01")


@dataclass(frozen=True)
class ReconciliationConfig:
    """Deterministic thresholds and tolerances for the reconciliation engine."""

    min_match_score: Decimal = Decimal("55.00")
    ambiguity_margin: Decimal = Decimal("5.00")
    max_date_window_days: int = 30
    settlement_lag_close_days: int = 3
    settlement_lag_standard_days: int = 7
    discrepancy_max_paise: int = 50_000
    discrepancy_max_ratio: Decimal = Decimal("0.05")
    discrepancy_small_ratio_cap: Decimal = Decimal("0.10")


@dataclass(frozen=True)
class ReconcilableRecord:
    """Normalized immutable view of a financial record for matching."""

    record_id: str
    external_record_id: str
    source_type: str
    counterparty_name: str | None
    reference_number: str | None
    transaction_date: date
    amount_minor_units: int
    currency: str
    description: str | None = None
    linked_invoice_ref: str | None = None
    narration: str | None = None
    duplicate_info: dict[str, Any] | None = None


@dataclass(frozen=True)
class ScoreComponent:
    """Single explainable dimension contributing to a candidate match score."""

    name: str
    points: Decimal
    max_points: Decimal
    reason: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize score component to a JSON-friendly dictionary."""
        return {
            "name": self.name,
            "points": str(self.points),
            "max_points": str(self.max_points),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CandidateMatch:
    """Scored and explained candidate link between two financial records."""

    left_record_id: str
    right_record_id: str
    left_external_id: str
    right_external_id: str
    left_source_type: str
    right_source_type: str
    total_score: Decimal
    components: tuple[ScoreComponent, ...]
    reasons: tuple[str, ...]
    currency_compatible: bool
    is_amount_exact: bool
    is_within_discrepancy_tolerance: bool
    is_partial_amount: bool
    amount_difference_paise: int
    date_difference_days: int
    reference_matched: bool
    reference_conflict: bool
    disqualifiers: tuple[str, ...] = field(default_factory=tuple)

    @property
    def eligible(self) -> bool:
        """Whether the pair passes hard rules (currency, conflicts) for matching."""
        return self.currency_compatible and not self.disqualifiers

    def to_dict(self) -> dict[str, Any]:
        """Serialize candidate score and explanation to a JSON-friendly dictionary."""
        return {
            "left_external_id": self.left_external_id,
            "right_external_id": self.right_external_id,
            "left_source_type": self.left_source_type,
            "right_source_type": self.right_source_type,
            "total_score": str(self.total_score),
            "eligible": self.eligible,
            "currency_compatible": self.currency_compatible,
            "is_amount_exact": self.is_amount_exact,
            "is_within_discrepancy_tolerance": self.is_within_discrepancy_tolerance,
            "is_partial_amount": self.is_partial_amount,
            "amount_difference_paise": self.amount_difference_paise,
            "date_difference_days": self.date_difference_days,
            "reference_matched": self.reference_matched,
            "reference_conflict": self.reference_conflict,
            "disqualifiers": list(self.disqualifiers),
            "reasons": list(self.reasons),
            "components": [component.to_dict() for component in self.components],
        }


def _extract_raw_field(raw_data: dict[str, Any] | None, field_name: str) -> str | None:
    if not isinstance(raw_data, dict):
        return None
    raw_row = raw_data.get("raw_row")
    if isinstance(raw_row, dict):
        val = raw_row.get(field_name)
        if isinstance(val, str) and val.strip():
            return val.strip()
    val = raw_data.get(field_name)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return None


def to_reconcilable_record(record: Any) -> ReconcilableRecord:
    """Convert an ORM FinancialRecord, NormalizedRecordDraft, or ReconcilableRecord into a unified view."""
    if isinstance(record, ReconcilableRecord):
        return ReconcilableRecord(
            record_id=record.record_id,
            external_record_id=record.external_record_id.strip(),
            source_type=record.source_type,
            counterparty_name=normalize_counterparty_name(record.counterparty_name),
            reference_number=normalize_reference(record.reference_number),
            transaction_date=record.transaction_date,
            amount_minor_units=normalize_minor_units_to_paise(
                record.amount_minor_units, field_name="amount_minor_units"
            ),
            currency=normalize_currency(record.currency),
            description=record.description,
            linked_invoice_ref=normalize_reference(record.linked_invoice_ref),
            narration=record.narration,
            duplicate_info=record.duplicate_info,
        )

    raw_data = getattr(record, "raw_data", None)
    raw_row = getattr(record, "raw_row", None)
    if raw_data is None and isinstance(raw_row, dict):
        raw_data = {"raw_row": raw_row}

    normalized_extras = getattr(record, "normalized_extras", None)
    linked_ref = None
    if isinstance(normalized_extras, dict) and normalized_extras.get("linked_invoice_ref"):
        linked_ref = normalize_reference(str(normalized_extras["linked_invoice_ref"]))
    elif isinstance(raw_data, dict) and isinstance(raw_data.get("normalized"), dict):
        raw_linked = raw_data["normalized"].get("linked_invoice_ref")
        if raw_linked:
            linked_ref = normalize_reference(str(raw_linked))
    if linked_ref is None:
        linked_ref = normalize_reference(_extract_raw_field(raw_data, "linked_invoice_ref"))

    narration = _extract_raw_field(raw_data, "narration")
    duplicate_info = raw_data.get("duplicate") if isinstance(raw_data, dict) else None

    raw_id = getattr(record, "id", None)
    external_id = str(getattr(record, "external_record_id")).strip()
    record_id = str(raw_id) if raw_id is not None else external_id

    raw_amount = getattr(record, "amount_minor_units")
    amount_paise = normalize_minor_units_to_paise(raw_amount, field_name="amount_minor_units")

    return ReconcilableRecord(
        record_id=record_id,
        external_record_id=external_id,
        source_type=str(getattr(record, "source_type")),
        counterparty_name=normalize_counterparty_name(getattr(record, "counterparty_name", None)),
        reference_number=normalize_reference(getattr(record, "reference_number", None)),
        transaction_date=getattr(record, "transaction_date"),
        amount_minor_units=amount_paise,
        currency=normalize_currency(getattr(record, "currency")),
        description=getattr(record, "description", None),
        linked_invoice_ref=linked_ref,
        narration=narration,
        duplicate_info=duplicate_info if isinstance(duplicate_info, dict) else None,
    )


def _extract_narration_tokens(narration: str | None) -> tuple[str, ...]:
    """Extract normalized candidate reference tokens from a bank narration string."""
    if not narration:
        return ()
    tokens: list[str] = []
    for raw_token in _NARRATION_SPLIT_RE.split(narration.strip()):
        norm = normalize_reference(raw_token)
        if norm and len(norm) >= 4 and any(ch.isdigit() for ch in norm):
            tokens.append(norm)
    return tuple(dict.fromkeys(tokens))


def _strip_legal_suffix(normalized_name: str) -> str:
    return _LEGAL_SUFFIX_STRIP_RE.sub("", normalized_name).strip()


def _score_reference(left: ReconcilableRecord, right: ReconcilableRecord) -> tuple[ScoreComponent, bool, bool]:
    """Score reference alignment (max 40 points) and detect reference match/conflict."""
    max_pts = Decimal("40.00")
    ref_l = left.reference_number
    ref_r = right.reference_number

    if ref_l and ref_r:
        if ref_l == ref_r:
            return (
                ScoreComponent(
                    name="reference",
                    points=max_pts,
                    max_points=max_pts,
                    reason=f"Exact normalized reference match ({ref_l}).",
                ),
                True,
                False,
            )

    # Check secondary links: linked_invoice_ref or narration tokens
    secondary_left = {ref for ref in (ref_l, left.linked_invoice_ref) if ref} | set(
        _extract_narration_tokens(left.narration)
    )
    secondary_right = {ref for ref in (ref_r, right.linked_invoice_ref) if ref} | set(
        _extract_narration_tokens(right.narration)
    )
    shared_secondary = sorted(secondary_left & secondary_right)
    if shared_secondary:
        return (
            ScoreComponent(
                name="reference",
                points=Decimal("35.00"),
                max_points=max_pts,
                reason=f"Reference matched via linked reference/narration ({shared_secondary[0]}).",
            ),
            True,
            False,
        )

    if ref_l and ref_r:
        shorter, longer = (ref_l, ref_r) if len(ref_l) <= len(ref_r) else (ref_r, ref_l)
        if len(shorter) >= 6 and shorter in longer:
            return (
                ScoreComponent(
                    name="reference",
                    points=Decimal("20.00"),
                    max_points=max_pts,
                    reason=f"Partial reference containment ({ref_l} ~ {ref_r}).",
                ),
                True,
                False,
            )
        return (
            ScoreComponent(
                name="reference",
                points=Decimal("-25.00"),
                max_points=max_pts,
                reason=f"Conflicting reference numbers ({ref_l} vs {ref_r}).",
            ),
            False,
            True,
        )

    return (
        ScoreComponent(
            name="reference",
            points=Decimal("0.00"),
            max_points=max_pts,
            reason="Reference number missing on one or both records.",
        ),
        False,
        False,
    )


def _is_within_discrepancy_tolerance(
    base_amount_paise: int,
    diff_paise: int,
    config: ReconciliationConfig,
) -> bool:
    """Evaluate minor-unit discrepancy tolerance strictly with int and Decimal."""
    abs_diff = abs(diff_paise)
    if abs_diff == 0 or base_amount_paise <= 0:
        return False
    ratio = Decimal(abs_diff) / Decimal(base_amount_paise)
    if ratio <= config.discrepancy_max_ratio:
        return True
    return abs_diff <= config.discrepancy_max_paise and ratio <= config.discrepancy_small_ratio_cap


def _score_amount(
    left: ReconcilableRecord,
    right: ReconcilableRecord,
    config: ReconciliationConfig,
) -> tuple[ScoreComponent, bool, bool, bool, int]:
    """Score monetary amount alignment (max 30 points) using integer paise and Decimal."""
    max_pts = Decimal("30.00")
    amt_l = left.amount_minor_units
    amt_r = right.amount_minor_units
    diff_paise = amt_r - amt_l
    abs_diff = abs(diff_paise)

    if abs_diff == 0:
        return (
            ScoreComponent(
                name="amount",
                points=max_pts,
                max_points=max_pts,
                reason=f"Exact integer-paise amount match ({amt_l} paise).",
            ),
            True,
            False,
            False,
            0,
        )

    base_amt = max(amt_l, amt_r)
    ratio = Decimal(abs_diff) / Decimal(base_amt)
    if _is_within_discrepancy_tolerance(base_amt, abs_diff, config):
        pts = Decimal("22.00") if ratio <= Decimal("0.02") else Decimal("16.00")
        pct_display = (ratio * Decimal(100)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
        return (
            ScoreComponent(
                name="amount",
                points=pts,
                max_points=max_pts,
                reason=(
                    f"Amount within discrepancy tolerance: difference of {diff_paise:+d} paise "
                    f"({pct_display}%)."
                ),
            ),
            False,
            True,
            False,
            diff_paise,
        )

    # Partial settlement: right amount is smaller than left invoice/payment amount
    if 0 < amt_r < amt_l:
        pct_paid = ((Decimal(amt_r) / Decimal(amt_l)) * Decimal(100)).quantize(
            _TWO_DP, rounding=ROUND_HALF_UP
        )
        return (
            ScoreComponent(
                name="amount",
                points=Decimal("10.00"),
                max_points=max_pts,
                reason=f"Partial amount coverage: {amt_r} of {amt_l} paise ({pct_paid}%).",
            ),
            False,
            False,
            True,
            diff_paise,
        )

    return (
        ScoreComponent(
            name="amount",
            points=Decimal("-15.00"),
            max_points=max_pts,
            reason=f"Significant amount mismatch ({amt_l} vs {amt_r} paise).",
        ),
        False,
        False,
        False,
        diff_paise,
    )


def _score_counterparty(left: ReconcilableRecord, right: ReconcilableRecord) -> ScoreComponent:
    """Score counterparty similarity (max 20 points)."""
    max_pts = Decimal("20.00")
    cp_l = left.counterparty_name
    cp_r = right.counterparty_name

    if not cp_l or not cp_r:
        return ScoreComponent(
            name="counterparty",
            points=Decimal("0.00"),
            max_points=max_pts,
            reason="Counterparty name missing on one or both records.",
        )

    if cp_l == cp_r:
        return ScoreComponent(
            name="counterparty",
            points=max_pts,
            max_points=max_pts,
            reason=f"Exact normalized counterparty match ({cp_l}).",
        )

    base_l = _strip_legal_suffix(cp_l)
    base_r = _strip_legal_suffix(cp_r)
    if base_l and base_l == base_r:
        return ScoreComponent(
            name="counterparty",
            points=Decimal("18.00"),
            max_points=max_pts,
            reason=f"Counterparty base name match after legal suffix normalization ({base_l}).",
        )

    full_ratio = SequenceMatcher(None, cp_l, cp_r).ratio()
    base_ratio = SequenceMatcher(None, base_l, base_r).ratio() if base_l and base_r else full_ratio
    best_ratio = max(full_ratio, base_ratio)
    pct = Decimal(str(round(best_ratio * 100, 2))).quantize(_TWO_DP)

    if best_ratio >= 0.85:
        return ScoreComponent(
            name="counterparty",
            points=Decimal("16.00"),
            max_points=max_pts,
            reason=f"High counterparty similarity ({pct}%): '{cp_l}' ~ '{cp_r}'.",
        )
    if best_ratio >= 0.70:
        return ScoreComponent(
            name="counterparty",
            points=Decimal("10.00"),
            max_points=max_pts,
            reason=f"Moderate counterparty similarity ({pct}%): '{cp_l}' ~ '{cp_r}'.",
        )

    return ScoreComponent(
        name="counterparty",
        points=Decimal("-15.00"),
        max_points=max_pts,
        reason=f"Counterparty mismatch ({pct}%): '{cp_l}' vs '{cp_r}'.",
    )


def _score_date(
    left: ReconcilableRecord,
    right: ReconcilableRecord,
    config: ReconciliationConfig,
) -> tuple[ScoreComponent, int]:
    """Score transaction date proximity (max 10 points)."""
    max_pts = Decimal("10.00")
    day_diff = (right.transaction_date - left.transaction_date).days
    abs_days = abs(day_diff)

    if abs_days == 0:
        return (
            ScoreComponent(
                name="date",
                points=max_pts,
                max_points=max_pts,
                reason=f"Exact date match ({left.transaction_date.isoformat()}).",
            ),
            0,
        )

    if abs_days <= config.settlement_lag_close_days:
        pts = Decimal("8.00") if day_diff > 0 else Decimal("5.00")
        direction = "after" if day_diff > 0 else "before"
        return (
            ScoreComponent(
                name="date",
                points=pts,
                max_points=max_pts,
                reason=f"Close date offset: {abs_days} day(s) {direction} source date.",
            ),
            day_diff,
        )

    if abs_days <= config.settlement_lag_standard_days:
        pts = Decimal("6.00") if day_diff > 0 else Decimal("4.00")
        direction = "after" if day_diff > 0 else "before"
        return (
            ScoreComponent(
                name="date",
                points=pts,
                max_points=max_pts,
                reason=f"Settlement lag of {abs_days} day(s) {direction} source date.",
            ),
            day_diff,
        )

    if abs_days <= config.max_date_window_days:
        return (
            ScoreComponent(
                name="date",
                points=Decimal("3.00"),
                max_points=max_pts,
                reason=f"Extended date offset of {abs_days} day(s).",
            ),
            day_diff,
        )

    return (
        ScoreComponent(
            name="date",
            points=Decimal("-5.00"),
            max_points=max_pts,
            reason=f"Date offset of {abs_days} day(s) exceeds {config.max_date_window_days}-day window.",
        ),
        day_diff,
    )


def score_pair(
    left: ReconcilableRecord,
    right: ReconcilableRecord,
    config: ReconciliationConfig | None = None,
) -> CandidateMatch:
    """Compute an explainable candidate score and disqualifiers between two records."""
    cfg = config or ReconciliationConfig()

    ref_comp, ref_matched, ref_conflict = _score_reference(left, right)
    amt_comp, amt_exact, within_tol, is_partial, diff_paise = _score_amount(left, right, cfg)
    cp_comp = _score_counterparty(left, right)
    date_comp, day_diff = _score_date(left, right, cfg)

    currency_compatible = left.currency == right.currency
    if currency_compatible:
        curr_comp = ScoreComponent(
            name="currency",
            points=Decimal("0.00"),
            max_points=Decimal("0.00"),
            reason=f"Matching currency ({left.currency}).",
        )
    else:
        curr_comp = ScoreComponent(
            name="currency",
            points=Decimal("0.00"),
            max_points=Decimal("0.00"),
            reason=f"Currency mismatch ({left.currency} vs {right.currency}).",
        )

    components = (ref_comp, amt_comp, cp_comp, date_comp, curr_comp)
    raw_total = sum((comp.points for comp in components), Decimal("0.00"))
    clamped_total = max(Decimal("0.00"), min(Decimal("100.00"), raw_total)).quantize(_TWO_DP)

    disqualifiers: list[str] = []
    if not currency_compatible:
        disqualifiers.append(f"Currency mismatch: {left.currency} vs {right.currency}")
    if ref_conflict:
        disqualifiers.append(
            f"Conflicting references: {left.reference_number} vs {right.reference_number}"
        )
    if clamped_total < cfg.min_match_score:
        disqualifiers.append(
            f"Score {clamped_total} is below minimum match threshold {cfg.min_match_score}"
        )

    reasons = tuple(comp.reason for comp in components)
    return CandidateMatch(
        left_record_id=left.record_id,
        right_record_id=right.record_id,
        left_external_id=left.external_record_id,
        right_external_id=right.external_record_id,
        left_source_type=left.source_type,
        right_source_type=right.source_type,
        total_score=clamped_total,
        components=components,
        reasons=reasons,
        currency_compatible=currency_compatible,
        is_amount_exact=amt_exact,
        is_within_discrepancy_tolerance=within_tol,
        is_partial_amount=is_partial,
        amount_difference_paise=diff_paise,
        date_difference_days=day_diff,
        reference_matched=ref_matched,
        reference_conflict=ref_conflict,
        disqualifiers=tuple(disqualifiers),
    )


def generate_candidates(
    left_records: Sequence[ReconcilableRecord],
    right_records: Sequence[ReconcilableRecord],
    config: ReconciliationConfig | None = None,
) -> list[CandidateMatch]:
    """Generate scored candidate matches between two record collections.

    Includes eligible candidates as well as currency-mismatched strong candidates
    so callers can surface currency mismatch exceptions explicitly rather than
    silently ignoring them.
    """
    cfg = config or ReconciliationConfig()
    candidates: list[CandidateMatch] = []

    for left in left_records:
        for right in right_records:
            candidate = score_pair(left, right, cfg)
            is_currency_blocked_strong = (
                not candidate.currency_compatible
                and not candidate.reference_conflict
                and candidate.total_score >= cfg.min_match_score
            )
            if candidate.eligible or is_currency_blocked_strong:
                candidates.append(candidate)

    candidates.sort(
        key=lambda c: (
            -c.total_score,
            c.left_external_id,
            c.right_external_id,
        )
    )
    return candidates
