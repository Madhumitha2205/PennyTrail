"""CSV ingestion, validation, normalization, and database persistence for PennyTrail."""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Sequence

from sqlalchemy.orm import Session

from app.models.reconciliation import FinancialRecord, ReconciliationRun, RunStatus, SourceType
from app.services.duplicate_detection import DuplicateDetectionResult, DuplicateFlag, detect_duplicates
from app.services.normalization import (
    normalize_amount_to_paise,
    normalize_counterparty_name,
    normalize_currency,
    normalize_date,
    normalize_reference,
)

SUPPORTED_CSV_CONTENT_TYPES: frozenset[str] = frozenset(
    {
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    }
)


class IngestionError(ValueError):
    """Base error raised when financial data ingestion fails."""


class UnsupportedFileError(IngestionError):
    """Raised when an uploaded or supplied file format is not supported."""


@dataclass(frozen=True)
class ValidationIssue:
    """Structured description of a single CSV validation error."""

    source_type: str
    filename: str
    row_number: int | None
    field: str | None
    message: str

    def format_message(self) -> str:
        """Render a concise human-readable error line."""
        location = f"{self.filename}"
        if self.row_number is not None:
            location += f" (row {self.row_number})"
        if self.field:
            location += f" [{self.field}]"
        return f"{location}: {self.message}"


class IngestionValidationError(IngestionError):
    """Raised when CSV headers or row values fail validation."""

    def __init__(self, issues: Sequence[ValidationIssue], summary: str | None = None) -> None:
        self.issues = list(issues)
        details = "; ".join(issue.format_message() for issue in self.issues[:10])
        if len(self.issues) > 10:
            details += f"; ... and {len(self.issues) - 10} more error(s)"
        prefix = summary or "CSV validation failed"
        super().__init__(f"{prefix}: {details}" if details else prefix)


@dataclass(frozen=True)
class SourceSchema:
    """Validation rules for a specific financial source_type CSV."""

    required_columns: frozenset[str]
    required_row_fields: frozenset[str]
    optional_date_columns: tuple[str, ...] = ()
    optional_reference_columns: tuple[str, ...] = ()


SOURCE_SCHEMAS: dict[SourceType, SourceSchema] = {
    SourceType.INVOICE: SourceSchema(
        required_columns=frozenset(
            {
                "external_record_id",
                "counterparty_name",
                "reference_number",
                "transaction_date",
                "currency",
            }
        ),
        required_row_fields=frozenset(
            {
                "external_record_id",
                "counterparty_name",
                "reference_number",
                "transaction_date",
                "currency",
            }
        ),
        optional_date_columns=("due_date",),
    ),
    SourceType.PAYMENT: SourceSchema(
        required_columns=frozenset(
            {
                "external_record_id",
                "transaction_date",
                "currency",
            }
        ),
        required_row_fields=frozenset(
            {
                "external_record_id",
                "transaction_date",
                "currency",
            }
        ),
        optional_reference_columns=("linked_invoice_ref",),
    ),
    SourceType.BANK_TRANSACTION: SourceSchema(
        required_columns=frozenset(
            {
                "external_record_id",
                "transaction_date",
                "currency",
            }
        ),
        required_row_fields=frozenset(
            {
                "external_record_id",
                "transaction_date",
                "currency",
            }
        ),
        optional_date_columns=("value_date",),
    ),
}


@dataclass(frozen=True)
class CsvSourceInput:
    """Input CSV payload for a specific financial source_type."""

    source_type: SourceType
    filename: str
    content: bytes
    content_type: str | None = None

    @classmethod
    def from_path(cls, source_type: SourceType, path: str | Path) -> CsvSourceInput:
        """Load a CSV source input from a local filesystem path."""
        file_path = Path(path)
        if not file_path.is_file():
            raise IngestionError(f"Input file not found for {source_type.value}: '{file_path}'.")
        return cls(
            source_type=source_type,
            filename=file_path.name,
            content=file_path.read_bytes(),
        )


@dataclass(frozen=True)
class NormalizedRecordDraft:
    """Validated and normalized record ready for duplicate detection and DB persistence."""

    source_type: str
    external_record_id: str
    counterparty_name: str | None
    reference_number: str | None
    transaction_date: date
    amount_minor_units: int
    currency: str
    description: str | None
    raw_row: dict[str, str]
    source_file: str
    row_number: int
    normalized_extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IngestionResult:
    """Summary returned after validating, normalizing, deduplicating, and persisting a batch."""

    run_id: uuid.UUID
    status: str
    invoice_count: int
    payment_count: int
    bank_transaction_count: int
    total_records: int
    duplicate_detection: DuplicateDetectionResult
    source_files: dict[str, str]


def _validate_supported_file(source: CsvSourceInput) -> None:
    """Ensure the input file has a supported CSV extension and content type."""
    suffix = Path(source.filename).suffix.lower()
    if suffix != ".csv":
        raise UnsupportedFileError(
            f"Unsupported file type '{suffix or '(none)'}' for '{source.filename}'. "
            "Only .csv files are supported."
        )

    if source.content_type:
        mime = source.content_type.split(";", 1)[0].strip().lower()
        if mime and mime not in SUPPORTED_CSV_CONTENT_TYPES:
            raise UnsupportedFileError(
                f"Unsupported content type '{mime}' for '{source.filename}'. "
                "Expected text/csv."
            )


def _decode_csv_text(source: CsvSourceInput) -> str:
    """Decode UTF-8 CSV bytes and reject empty payloads."""
    if not source.content or not source.content.strip():
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=None,
                    field=None,
                    message="CSV file is empty.",
                )
            ],
            summary=f"Empty CSV file '{source.filename}'",
        )
    try:
        return source.content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=None,
                    field=None,
                    message="File is not valid UTF-8 encoded text.",
                )
            ],
            summary=f"Invalid file encoding in '{source.filename}'",
        ) from exc


def _validate_headers(
    raw_fieldnames: Sequence[str] | None,
    source: CsvSourceInput,
    schema: SourceSchema,
) -> list[str]:
    """Validate CSV headers for required columns, blanks, and duplicates."""
    if not raw_fieldnames:
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=1,
                    field=None,
                    message="Missing CSV header row.",
                )
            ],
            summary=f"Missing header in '{source.filename}'",
        )

    headers = [col.strip() for col in raw_fieldnames]
    if any(not col for col in headers):
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=1,
                    field=None,
                    message="CSV header contains an empty column name.",
                )
            ],
            summary=f"Invalid header in '{source.filename}'",
        )

    if len(headers) != len(set(headers)):
        seen: set[str] = set()
        dups: list[str] = []
        for col in headers:
            if col in seen and col not in dups:
                dups.append(col)
            seen.add(col)
        dups.sort()
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=1,
                    field=", ".join(dups),
                    message=f"Duplicate CSV column header(s): {', '.join(dups)}.",
                )
            ],
            summary=f"Duplicate header columns in '{source.filename}'",
        )

    header_set = set(headers)
    missing = sorted(schema.required_columns - header_set)
    has_amount_col = "amount_minor_units" in header_set or "amount" in header_set
    if not has_amount_col:
        missing.append("amount_minor_units (or amount)")

    if missing:
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=1,
                    field=", ".join(missing),
                    message=f"Missing required column(s): {', '.join(missing)}.",
                )
            ],
            summary=f"Missing required columns in '{source.filename}'",
        )

    return headers


def _parse_row_amount(row: dict[str, str], headers_set: set[str]) -> int:
    """Extract and normalize row amount to integer paise without floating-point arithmetic."""
    raw_minor = row.get("amount_minor_units", "").strip() if "amount_minor_units" in headers_set else ""
    raw_major = row.get("amount", "").strip() if "amount" in headers_set else ""

    if raw_minor:
        return normalize_amount_to_paise(raw_minor, unit="minor", field_name="amount_minor_units")
    if raw_major:
        return normalize_amount_to_paise(raw_major, unit="major", field_name="amount")

    missing_field = "amount_minor_units" if "amount_minor_units" in headers_set else "amount"
    raise ValueError(f"Missing required amount value for '{missing_field}'.")


def parse_and_normalize_csv(source: CsvSourceInput) -> list[NormalizedRecordDraft]:
    """Validate and normalize all rows from a single CSV source into draft records."""
    _validate_supported_file(source)
    text = _decode_csv_text(source)
    schema = SOURCE_SCHEMAS[source.source_type]

    stream = io.StringIO(text, newline="")
    reader = csv.DictReader(stream)
    headers = _validate_headers(reader.fieldnames, source, schema)
    reader.fieldnames = headers
    headers_set = set(headers)

    drafts: list[NormalizedRecordDraft] = []
    issues: list[ValidationIssue] = []

    for row_number, row in enumerate(reader, start=2):
        if None in row or any(value is None for value in row.values()):
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field=None,
                    message="Row column count does not match CSV header.",
                )
            )
            continue

        raw_row = {key: value for key, value in row.items()}

        if "source_type" in headers_set:
            row_source_type = row["source_type"].strip().lower()
            if row_source_type and row_source_type != source.source_type.value:
                issues.append(
                    ValidationIssue(
                        source_type=source.source_type.value,
                        filename=source.filename,
                        row_number=row_number,
                        field="source_type",
                        message=(
                            f"Expected source_type '{source.source_type.value}', "
                            f"got '{row['source_type'].strip()}'."
                        ),
                    )
                )
                continue

        external_id = row.get("external_record_id", "").strip()
        if not external_id:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="external_record_id",
                    message="Missing required value for 'external_record_id'.",
                )
            )
            continue
        if len(external_id) > 128:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="external_record_id",
                    message="external_record_id exceeds 128 characters.",
                )
            )
            continue

        try:
            txn_date = normalize_date(row.get("transaction_date", ""), field_name="transaction_date")
        except ValueError as exc:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="transaction_date",
                    message=str(exc),
                )
            )
            continue

        try:
            amount_paise = _parse_row_amount(row, headers_set)
        except ValueError as exc:
            field_name = "amount_minor_units" if "amount_minor_units" in headers_set else "amount"
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field=field_name,
                    message=str(exc),
                )
            )
            continue

        try:
            currency = normalize_currency(row.get("currency", ""), field_name="currency")
        except ValueError as exc:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="currency",
                    message=str(exc),
                )
            )
            continue

        raw_cp = row.get("counterparty_name", "")
        if "counterparty_name" in schema.required_row_fields and not raw_cp.strip():
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="counterparty_name",
                    message="Missing required value for 'counterparty_name'.",
                )
            )
            continue
        counterparty_name = normalize_counterparty_name(raw_cp)
        if counterparty_name is not None and len(counterparty_name) > 255:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="counterparty_name",
                    message="counterparty_name exceeds 255 characters after normalization.",
                )
            )
            continue

        raw_ref = row.get("reference_number", "")
        if "reference_number" in schema.required_row_fields and not raw_ref.strip():
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="reference_number",
                    message="Missing required value for 'reference_number'.",
                )
            )
            continue
        reference_number = normalize_reference(raw_ref)
        if "reference_number" in schema.required_row_fields and reference_number is None:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="reference_number",
                    message="reference_number must contain alphanumeric characters.",
                )
            )
            continue
        if reference_number is not None and len(reference_number) > 128:
            issues.append(
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=row_number,
                    field="reference_number",
                    message="reference_number exceeds 128 characters.",
                )
            )
            continue

        normalized_extras: dict[str, Any] = {}
        extra_failed = False
        for date_col in schema.optional_date_columns:
            raw_opt_date = row.get(date_col, "").strip()
            if raw_opt_date:
                try:
                    normalized_extras[date_col] = normalize_date(raw_opt_date, field_name=date_col).isoformat()
                except ValueError as exc:
                    issues.append(
                        ValidationIssue(
                            source_type=source.source_type.value,
                            filename=source.filename,
                            row_number=row_number,
                            field=date_col,
                            message=str(exc),
                        )
                    )
                    extra_failed = True
                    break
        if extra_failed:
            continue

        for ref_col in schema.optional_reference_columns:
            raw_opt_ref = row.get(ref_col, "").strip()
            if raw_opt_ref:
                normalized_extras[ref_col] = normalize_reference(raw_opt_ref)

        description_raw = row.get("description", "").strip()
        description = description_raw or None

        drafts.append(
            NormalizedRecordDraft(
                source_type=source.source_type.value,
                external_record_id=external_id,
                counterparty_name=counterparty_name,
                reference_number=reference_number,
                transaction_date=txn_date,
                amount_minor_units=amount_paise,
                currency=currency,
                description=description,
                raw_row=raw_row,
                source_file=source.filename,
                row_number=row_number,
                normalized_extras=normalized_extras,
            )
        )

    if issues:
        raise IngestionValidationError(issues, summary=f"Validation failed for '{source.filename}'")

    if not drafts:
        raise IngestionValidationError(
            [
                ValidationIssue(
                    source_type=source.source_type.value,
                    filename=source.filename,
                    row_number=None,
                    field=None,
                    message="CSV file contains a header but no data rows.",
                )
            ],
            summary=f"No data rows in '{source.filename}'",
        )

    return drafts


def _build_orm_record(
    run: ReconciliationRun,
    draft: NormalizedRecordDraft,
    duplicate_flag: DuplicateFlag,
) -> FinancialRecord:
    """Create a FinancialRecord ORM instance from a normalized draft and duplicate flag."""
    return FinancialRecord(
        reconciliation_run=run,
        source_type=draft.source_type,
        external_record_id=draft.external_record_id,
        counterparty_name=draft.counterparty_name,
        reference_number=draft.reference_number,
        transaction_date=draft.transaction_date,
        amount_minor_units=draft.amount_minor_units,
        currency=draft.currency,
        description=draft.description,
        raw_data={
            "raw_row": draft.raw_row,
            "source_file": draft.source_file,
            "row_number": draft.row_number,
            "normalized": {
                "counterparty_name": draft.counterparty_name,
                "reference_number": draft.reference_number,
                "transaction_date": draft.transaction_date.isoformat(),
                "amount_minor_units": draft.amount_minor_units,
                "currency": draft.currency,
                **draft.normalized_extras,
            },
            "duplicate": duplicate_flag.to_dict(),
        },
    )


def ingest_csv_sources(
    session: Session,
    sources: Sequence[CsvSourceInput],
    *,
    notes: str | None = None,
    commit: bool = True,
) -> IngestionResult:
    """Validate, normalize, detect duplicates, and persist CSV financial records to the database.

    All validated records—including detected duplicates—are preserved in ``financial_records``
    and attached to a newly created ``ReconciliationRun`` with status ``ingested``.
    """
    if not sources:
        raise IngestionError("At least one CSV source must be provided for ingestion.")

    all_drafts: list[NormalizedRecordDraft] = []
    source_files: dict[str, str] = {}
    counts: dict[str, int] = {
        SourceType.INVOICE.value: 0,
        SourceType.PAYMENT.value: 0,
        SourceType.BANK_TRANSACTION.value: 0,
    }

    for source in sources:
        drafts = parse_and_normalize_csv(source)
        all_drafts.extend(drafts)
        source_files[source.source_type.value] = source.filename
        counts[source.source_type.value] += len(drafts)

    duplicate_result = detect_duplicates(all_drafts)

    run = ReconciliationRun(
        status=RunStatus.INGESTED.value,
        invoice_count=counts[SourceType.INVOICE.value],
        payment_count=counts[SourceType.PAYMENT.value],
        bank_transaction_count=counts[SourceType.BANK_TRANSACTION.value],
        total_records=len(all_drafts),
        run_metadata={
            "source_files": source_files,
            "normalization": {
                "amount_unit": "minor_units_paise",
                "date_format": "ISO-8601",
            },
            "duplicate_detection": duplicate_result.to_metadata_dict(),
        },
        notes=notes,
    )

    records = [
        _build_orm_record(run, draft, flag)
        for draft, flag in zip(all_drafts, duplicate_result.flags_by_index, strict=True)
    ]

    try:
        session.add(run)
        session.add_all(records)
        if commit:
            session.commit()
            session.refresh(run)
        else:
            session.flush()
    except Exception:
        session.rollback()
        raise

    return IngestionResult(
        run_id=run.id,
        status=run.status,
        invoice_count=run.invoice_count or 0,
        payment_count=run.payment_count or 0,
        bank_transaction_count=run.bank_transaction_count or 0,
        total_records=run.total_records or 0,
        duplicate_detection=duplicate_result,
        source_files=source_files,
    )
