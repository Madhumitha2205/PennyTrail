"""Business logic services for PennyTrail financial data ingestion and normalization."""

from app.services.duplicate_detection import (
    DuplicateDetectionResult,
    DuplicateFlag,
    DuplicateGroupSummary,
    detect_duplicates,
)
from app.services.ingestion import (
    CsvSourceInput,
    IngestionError,
    IngestionResult,
    IngestionValidationError,
    NormalizedRecordDraft,
    UnsupportedFileError,
    ValidationIssue,
    ingest_csv_sources,
    parse_and_normalize_csv,
)
from app.services.normalization import (
    normalize_amount_to_paise,
    normalize_counterparty_name,
    normalize_currency,
    normalize_date,
    normalize_major_amount_to_paise,
    normalize_minor_units_to_paise,
    normalize_reference,
)
from app.services.reconciliation_engine import (
    DiscrepancyDetail,
    ReconciliationMatch,
    ReconciliationResult,
    ReconciliationStatus,
    ReconciliationSummary,
    reconcile_records,
)
from app.services.reconciliation_scoring import (
    CandidateMatch,
    ReconcilableRecord,
    ReconciliationConfig,
    ScoreComponent,
    generate_candidates,
    score_pair,
)

__all__ = [
    "CandidateMatch",
    "CsvSourceInput",
    "DiscrepancyDetail",
    "DuplicateDetectionResult",
    "DuplicateFlag",
    "DuplicateGroupSummary",
    "IngestionError",
    "IngestionResult",
    "IngestionValidationError",
    "NormalizedRecordDraft",
    "ReconcilableRecord",
    "ReconciliationConfig",
    "ReconciliationMatch",
    "ReconciliationResult",
    "ReconciliationStatus",
    "ReconciliationSummary",
    "ScoreComponent",
    "UnsupportedFileError",
    "ValidationIssue",
    "detect_duplicates",
    "generate_candidates",
    "ingest_csv_sources",
    "normalize_amount_to_paise",
    "normalize_counterparty_name",
    "normalize_currency",
    "normalize_date",
    "normalize_major_amount_to_paise",
    "normalize_minor_units_to_paise",
    "normalize_reference",
    "parse_and_normalize_csv",
    "reconcile_records",
    "score_pair",
]
