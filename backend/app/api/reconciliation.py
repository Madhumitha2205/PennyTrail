"""FastAPI endpoint for running explainable reconciliation on an ingested run."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.reconciliation import FinancialRecord, ReconciliationRun, RunStatus, SourceType
from app.schemas.reconciliation import ReconciliationResponse
from app.services.reconciliation_engine import reconcile_records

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
