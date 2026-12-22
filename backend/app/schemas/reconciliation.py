"""Pydantic schemas for explainable reconciliation responses."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.schemas.ingestion import DuplicateSummarySchema


class ScoreComponentSchema(BaseModel):
    """Single explainable dimension contributing to a candidate match score."""

    name: str
    points: str
    max_points: str
    reason: str


class CandidateMatchSchema(BaseModel):
    """Scored and explained candidate link between two financial records."""

    left_external_id: str
    right_external_id: str
    left_source_type: str
    right_source_type: str
    total_score: str
    eligible: bool
    currency_compatible: bool
    is_amount_exact: bool
    is_within_discrepancy_tolerance: bool
    is_partial_amount: bool
    amount_difference_paise: int
    date_difference_days: int
    reference_matched: bool
    reference_conflict: bool
    disqualifiers: list[str]
    reasons: list[str]
    components: list[ScoreComponentSchema]


class DiscrepancyDetailSchema(BaseModel):
    """Structured explanation of monetary, date, or currency discrepancies."""

    kind: str
    description: str
    expected_amount_paise: int | None = None
    actual_amount_paise: int | None = None
    difference_paise: int | None = None
    currency_expected: str | None = None
    currency_actual: str | None = None
    date_offset_days: int | None = None


class ReconciliationMatchSchema(BaseModel):
    """Structured reconciliation outcome linking related records with explanations."""

    match_id: str
    status: str
    invoice_ids: list[str]
    payment_ids: list[str]
    bank_transaction_ids: list[str]
    invoice_amount_paise: int | None = None
    payment_amount_paise: int | None = None
    bank_amount_paise: int | None = None
    remaining_amount_paise: int | None = None
    currency: str | None = None
    confidence_score: str | None = None
    explanations: list[str]
    candidate_details: list[CandidateMatchSchema]
    discrepancies: list[DiscrepancyDetailSchema]
    duplicate_group_id: str | None = None


class ReconciliationSummarySchema(BaseModel):
    """Aggregate counts across all reconciliation outcome statuses."""

    total_invoices: int
    total_payments: int
    total_bank_transactions: int
    total_records: int
    matched_count: int
    unmatched_count: int
    discrepancy_count: int
    status_counts: dict[str, int]


class ReconciliationResponse(BaseModel):
    """Response returned after reconciling an ingested ReconciliationRun."""

    run_id: uuid.UUID
    status: str
    completed_at: datetime | None = None
    cached: bool = False
    summary: ReconciliationSummarySchema
    duplicate_detection: DuplicateSummarySchema
    matches: list[ReconciliationMatchSchema]

    @classmethod
    def from_result_dict(
        cls,
        *,
        run_id: uuid.UUID,
        run_status: str,
        completed_at: datetime | None,
        payload: dict[str, Any],
        cached: bool = False,
    ) -> ReconciliationResponse:
        """Build a validated ReconciliationResponse from a serialized result dictionary."""
        return cls(
            run_id=run_id,
            status=run_status,
            completed_at=completed_at,
            cached=cached,
            summary=ReconciliationSummarySchema(**payload["summary"]),
            duplicate_detection=DuplicateSummarySchema(**payload["duplicate_detection"]),
            matches=[ReconciliationMatchSchema(**m) for m in payload["matches"]],
        )


class RunListItemSchema(BaseModel):
    """Lightweight run metadata for listing and selecting reconciliation runs."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    completed_at: datetime | None = None
    status: str
    invoice_count: int | None = None
    payment_count: int | None = None
    bank_transaction_count: int | None = None
    total_records: int | None = None
    matched_count: int | None = None
    unmatched_count: int | None = None
    discrepancy_count: int | None = None
    notes: str | None = None


class ReconciliationResultsResponse(BaseModel):
    """Paginated and filterable persisted reconciliation results for a run."""

    run_id: uuid.UUID
    status: str
    completed_at: datetime | None = None
    summary: ReconciliationSummarySchema
    duplicate_detection: DuplicateSummarySchema
    total_matches: int
    limit: int
    offset: int
    matches: list[ReconciliationMatchSchema]
