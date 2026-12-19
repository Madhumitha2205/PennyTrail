"""FastAPI endpoints for ingesting invoice, payment, and bank transaction CSV files."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.reconciliation import ReconciliationRun, SourceType
from app.schemas.ingestion import (
    DuplicateGroupSummarySchema,
    DuplicateSummarySchema,
    IngestionResponse,
    RunSummaryResponse,
)
from app.services.ingestion import (
    CsvSourceInput,
    IngestionError,
    IngestionValidationError,
    UnsupportedFileError,
    ingest_csv_sources,
)

router = APIRouter(tags=["ingestion"])


async def _read_upload(source_type: SourceType, upload: UploadFile) -> CsvSourceInput:
    """Read an uploaded FastAPI file into a CsvSourceInput payload."""
    content = await upload.read()
    return CsvSourceInput(
        source_type=source_type,
        filename=upload.filename or f"{source_type.value}.csv",
        content=content,
        content_type=upload.content_type,
    )


@router.post(
    "/ingest",
    response_model=IngestionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest invoice, payment, and/or bank transaction CSV files",
)
async def ingest_financial_csvs(
    invoices_file: Annotated[UploadFile | None, File()] = None,
    payments_file: Annotated[UploadFile | None, File()] = None,
    bank_transactions_file: Annotated[UploadFile | None, File()] = None,
    notes: Annotated[str | None, Form()] = None,
    db: Session = Depends(get_db),
) -> IngestionResponse:
    """Validate, normalize, detect duplicates in, and persist uploaded CSV datasets."""
    upload_pairs: list[tuple[SourceType, UploadFile | None]] = [
        (SourceType.INVOICE, invoices_file),
        (SourceType.PAYMENT, payments_file),
        (SourceType.BANK_TRANSACTION, bank_transactions_file),
    ]
    sources: list[CsvSourceInput] = []
    for source_type, upload in upload_pairs:
        if upload is not None:
            sources.append(await _read_upload(source_type, upload))

    if not sources:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "Provide at least one CSV file (invoices_file, payments_file, or bank_transactions_file)."
            },
        )

    try:
        result = ingest_csv_sources(db, sources, notes=notes)
    except UnsupportedFileError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail={"message": str(exc)},
        ) from exc
    except IngestionValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": str(exc),
                "errors": [issue.format_message() for issue in exc.issues],
            },
        ) from exc
    except IngestionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": str(exc)},
        ) from exc

    dup_meta = result.duplicate_detection.to_metadata_dict()
    return IngestionResponse(
        run_id=result.run_id,
        status=result.status,
        invoice_count=result.invoice_count,
        payment_count=result.payment_count,
        bank_transaction_count=result.bank_transaction_count,
        total_records=result.total_records,
        source_files=result.source_files,
        duplicate_detection=DuplicateSummarySchema(
            duplicate_group_count=dup_meta["duplicate_group_count"],
            flagged_record_count=dup_meta["flagged_record_count"],
            repeat_occurrence_count=dup_meta["repeat_occurrence_count"],
            groups=[DuplicateGroupSummarySchema(**group) for group in dup_meta["groups"]],
        ),
    )


@router.get(
    "/runs/{run_id}",
    response_model=RunSummaryResponse,
    summary="Fetch ingested reconciliation run summary",
)
def get_ingestion_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> RunSummaryResponse:
    """Retrieve metadata and record counts for an existing reconciliation run."""
    run = db.get(ReconciliationRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"message": f"Reconciliation run '{run_id}' was not found."},
        )
    return RunSummaryResponse.model_validate(run)
