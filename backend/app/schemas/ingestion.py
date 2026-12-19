"""Pydantic schemas for CSV financial data ingestion responses."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DuplicateGroupSummarySchema(BaseModel):
    """Summary of one detected duplicate group."""

    group_id: str
    source_type: str
    reason: str
    record_count: int
    external_record_ids: list[str]
    reference_number: str | None
    counterparty_name: str | None
    transaction_date: str
    amount_minor_units: int
    currency: str


class DuplicateSummarySchema(BaseModel):
    """Batch-level duplicate detection summary."""

    duplicate_group_count: int
    flagged_record_count: int
    repeat_occurrence_count: int
    groups: list[DuplicateGroupSummarySchema]


class IngestionResponse(BaseModel):
    """Response returned after ingesting one or more financial CSV files."""

    run_id: uuid.UUID
    status: str
    invoice_count: int
    payment_count: int
    bank_transaction_count: int
    total_records: int
    source_files: dict[str, str]
    duplicate_detection: DuplicateSummarySchema


class RunSummaryResponse(BaseModel):
    """Persisted metadata and counts for an ingested reconciliation run."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    completed_at: datetime | None = None
    status: str
    invoice_count: int | None
    payment_count: int | None
    bank_transaction_count: int | None
    total_records: int | None
    matched_count: int | None = None
    unmatched_count: int | None = None
    discrepancy_count: int | None = None
    notes: str | None
    run_metadata: dict | None
