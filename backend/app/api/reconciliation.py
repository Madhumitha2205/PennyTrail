"""FastAPI endpoint for running explainable reconciliation on an ingested run."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import ValidationError
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.reconciliation import FinancialRecord, ReconciliationRun, RunStatus, SourceType
from app.schemas.ingestion import DuplicateSummarySchema
from app.schemas.reconciliation import (
    ReconciliationMatchSchema,
    ReconciliationResponse,
    ReconciliationResultsResponse,
    ReconciliationSummarySchema,
    RunListItemSchema,
)
from app.services.reconciliation_engine import ReconciliationStatus, reconcile_records

router = APIRouter(tags=["reconciliation"])


@router.post(
    "/runs/{run_id}/reconcile",
    response_model=ReconciliationResponse,
    status_code=status.HTTP_200_OK,
    summary="Reconcile financial records for an ingested run",
)
def reconcile_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> ReconciliationResponse:
    """Run explainable 3-way reconciliation for all records belonging to ``run_id``."""
    run = db.get(ReconciliationRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": f"Reconciliation run '{run_id}' was not found."},
        )

    if run.status == RunStatus.RUNNING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": f"Reconciliation run '{run_id}' is currently in progress."},
        )

    if (
        run.status == RunStatus.COMPLETED.value
        and isinstance(run.run_metadata, dict)
        and isinstance(run.run_metadata.get("reconciliation"), dict)
    ):
        return ReconciliationResponse.from_result_dict(
            run_id=run.id,
            run_status=run.status,
            completed_at=run.completed_at,
            payload=run.run_metadata["reconciliation"],
            cached=True,
        )

    records = db.scalars(
        select(FinancialRecord).where(FinancialRecord.reconciliation_run_id == run_id)
    ).all()

    if not records:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": f"Reconciliation run '{run_id}' has no financial records to reconcile."},
        )

    invoices = [rec for rec in records if rec.source_type == SourceType.INVOICE.value]
    payments = [rec for rec in records if rec.source_type == SourceType.PAYMENT.value]
    bank_transactions = [
        rec for rec in records if rec.source_type == SourceType.BANK_TRANSACTION.value
    ]

    try:
        result = reconcile_records(invoices, payments, bank_transactions)
        result_dict = result.to_dict()

        updated_meta = dict(run.run_metadata or {})
        updated_meta["reconciliation"] = result_dict

        run.run_metadata = updated_meta
        run.status = RunStatus.COMPLETED.value
        run.completed_at = datetime.now(timezone.utc)
        run.matched_count = result.summary.matched_count
        run.unmatched_count = result.summary.unmatched_count
        run.discrepancy_count = result.summary.discrepancy_count

        db.commit()
        db.refresh(run)
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"message": f"Reconciliation failed for run '{run_id}': {exc}"},
        ) from exc

    return ReconciliationResponse.from_result_dict(
        run_id=run.id,
        run_status=run.status,
        completed_at=run.completed_at,
        payload=result_dict,
        cached=False,
    )


def _match_matches_search(match: ReconciliationMatchSchema, query: str) -> bool:
    """Return True when the search query matches any record or group identifier on a match."""
    needle = query.lower()
    candidates = [
        match.match_id,
        match.duplicate_group_id or "",
        *match.invoice_ids,
        *match.payment_ids,
        *match.bank_transaction_ids,
    ]
    return any(needle in value.lower() for value in candidates if value)


@router.get(
    "/runs",
    response_model=list[RunListItemSchema],
    status_code=status.HTTP_200_OK,
    summary="List recent reconciliation runs",
)
def list_reconciliation_runs(
    limit: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[RunListItemSchema]:
    """Return recent reconciliation runs ordered newest first without large metadata payloads."""
    runs = db.scalars(
        select(ReconciliationRun)
        .order_by(desc(ReconciliationRun.created_at))
        .limit(limit)
    ).all()
    return [RunListItemSchema.model_validate(run) for run in runs]


@router.get(
    "/runs/{run_id}/results",
    response_model=ReconciliationResultsResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve persisted reconciliation results for a run",
)
def get_reconciliation_results(
    run_id: uuid.UUID,
    match_status: ReconciliationStatus | None = Query(
        default=None,
        alias="status",
        description="Filter matches by reconciliation outcome status.",
    ),
    search: str | None = Query(
        default=None,
        max_length=200,
        description="Filter matches by invoice, payment, bank transaction, or match identifier.",
    ),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> ReconciliationResultsResponse:
    """Retrieve persisted reconciliation summary and matches for ``run_id`` without rerunning."""
    run = db.get(ReconciliationRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": f"Reconciliation run '{run_id}' was not found."},
        )

    if run.status != RunStatus.COMPLETED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": (
                    f"Reconciliation results are not available for run '{run_id}' "
                    f"(current status: '{run.status}'). Run reconciliation first."
                )
            },
        )

    metadata = run.run_metadata
    if not isinstance(metadata, dict) or "reconciliation" not in metadata:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": (
                    f"Reconciliation results have not been persisted for run '{run_id}'. "
                    "Run reconciliation first."
                )
            },
        )

    payload = metadata.get("reconciliation")
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"message": f"Stored reconciliation results for run '{run_id}' are malformed."},
        )

    raw_summary = payload.get("summary")
    raw_duplicate_detection = payload.get("duplicate_detection")
    raw_matches = payload.get("matches")
    if (
        not isinstance(raw_summary, dict)
        or not isinstance(raw_duplicate_detection, dict)
        or not isinstance(raw_matches, list)
    ):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"message": f"Stored reconciliation results for run '{run_id}' are malformed."},
        )

    try:
        summary = ReconciliationSummarySchema(**raw_summary)
        duplicate_detection = DuplicateSummarySchema(**raw_duplicate_detection)
        parsed_matches = [ReconciliationMatchSchema(**item) for item in raw_matches]
    except (TypeError, ValueError, ValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"message": f"Stored reconciliation results for run '{run_id}' are malformed."},
        ) from exc

    filtered_matches = parsed_matches
    if match_status is not None:
        filtered_matches = [m for m in filtered_matches if m.status == match_status.value]

    normalized_search = search.strip() if search else ""
    if normalized_search:
        filtered_matches = [m for m in filtered_matches if _match_matches_search(m, normalized_search)]

    total_matches = len(filtered_matches)
    paginated_matches = filtered_matches[offset : offset + limit]

    return ReconciliationResultsResponse(
        run_id=run.id,
        status=run.status,
        completed_at=run.completed_at,
        summary=summary,
        duplicate_detection=duplicate_detection,
        total_matches=total_matches,
        limit=limit,
        offset=offset,
        matches=paginated_matches,
    )
