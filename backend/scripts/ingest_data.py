"""CLI script to ingest invoice, payment, and bank transaction CSVs into PostgreSQL."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running directly as `python scripts/ingest_data.py` from `backend/`.
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.orm import Session

from app.core.config import DatabaseConfigError, get_settings, mask_database_url
from app.db.init_db import create_tables
from app.db.session import create_db_engine
from app.models.reconciliation import SourceType
from app.services.ingestion import CsvSourceInput, IngestionError, ingest_csv_sources

DEFAULT_SAMPLE_DIR = REPO_ROOT / "sample_data"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingest PennyTrail CSV files into the configured PostgreSQL database.",
    )
    parser.add_argument(
        "--invoices",
        type=Path,
        default=DEFAULT_SAMPLE_DIR / "invoices.csv",
        help="Path to invoices CSV file (default: sample_data/invoices.csv).",
    )
    parser.add_argument(
        "--payments",
        type=Path,
        default=DEFAULT_SAMPLE_DIR / "payments.csv",
        help="Path to payments CSV file (default: sample_data/payments.csv).",
    )
    parser.add_argument(
        "--bank-transactions",
        type=Path,
        default=DEFAULT_SAMPLE_DIR / "bank_transactions.csv",
        help="Path to bank transactions CSV file (default: sample_data/bank_transactions.csv).",
    )
    parser.add_argument(
        "--notes",
        type=str,
        default="CLI CSV ingestion",
        help="Optional operator notes stored on the ReconciliationRun.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    try:
        settings = get_settings()
        url = settings.require_database_url()
    except DatabaseConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    try:
        sources = [
            CsvSourceInput.from_path(SourceType.INVOICE, args.invoices),
            CsvSourceInput.from_path(SourceType.PAYMENT, args.payments),
            CsvSourceInput.from_path(SourceType.BANK_TRANSACTION, args.bank_transactions),
        ]
    except IngestionError as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 1

    print(f"Connecting to database target: {mask_database_url(url)}")
    engine = create_db_engine(url)
    try:
        create_tables(engine)
        with Session(engine) as session:
            result = ingest_csv_sources(session, sources, notes=args.notes)
    except IngestionError as exc:
        print(f"Ingestion validation error: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(f"Ingested run {result.run_id} (status={result.status}):")
    print(f"  - Invoices:          {result.invoice_count}")
    print(f"  - Payments:          {result.payment_count}")
    print(f"  - Bank transactions: {result.bank_transaction_count}")
    print(f"  - Total persisted:   {result.total_records}")
    print(
        f"  - Duplicate groups:  {result.duplicate_detection.duplicate_group_count} "
        f"({result.duplicate_detection.flagged_record_count} flagged records, "
        f"{result.duplicate_detection.repeat_occurrence_count} repeat occurrences)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
