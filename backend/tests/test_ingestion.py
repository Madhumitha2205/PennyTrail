"""Unit and persistence tests for CSV ingestion, validation, API endpoints, and PostgreSQL."""

from __future__ import annotations

import asyncio
import io
import json
import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app.api.ingestion import get_ingestion_run, ingest_financial_csvs
from app.core.config import DatabaseConfigError, get_settings
from app.db.init_db import create_tables
from app.db.session import create_db_engine
from app.main import app
from app.models import Base, FinancialRecord, ReconciliationRun, RunStatus, SourceType
from app.services.ingestion import (
    CsvSourceInput,
    IngestionValidationError,
    UnsupportedFileError,
    ingest_csv_sources,
    parse_and_normalize_csv,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DATA_DIR = REPO_ROOT / "sample_data"


@pytest.fixture()
def sqlite_session() -> Session:
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _csv_input(
    source_type: SourceType,
    csv_text: str,
    *,
    filename: str | None = None,
    content_type: str | None = "text/csv",
) -> CsvSourceInput:
    return CsvSourceInput(
        source_type=source_type,
        filename=filename or f"{source_type.value}s.csv",
        content=csv_text.encode("utf-8"),
        content_type=content_type,
    )


@pytest.mark.parametrize(
    ("filename", "content_type"),
    [
        ("invoices.json", "application/json"),
        ("invoices.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("invoices.txt", "text/plain"),
        ("invoices.csv", "application/json"),
    ],
)
def test_rejects_unsupported_file_types(filename: str, content_type: str) -> None:
    source = _csv_input(
        SourceType.INVOICE,
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n",
        filename=filename,
        content_type=content_type,
    )
    with pytest.raises(UnsupportedFileError, match="Unsupported"):
        parse_and_normalize_csv(source)


def test_rejects_empty_and_invalid_encoding_files() -> None:
    empty = _csv_input(SourceType.INVOICE, "   \n")
    with pytest.raises(IngestionValidationError, match="empty"):
        parse_and_normalize_csv(empty)

    bad_utf8 = CsvSourceInput(
        source_type=SourceType.INVOICE,
        filename="bad.csv",
        content=b"\xff\xfe\x00\x00",
        content_type="text/csv",
    )
    with pytest.raises(IngestionValidationError, match="UTF-8"):
        parse_and_normalize_csv(bad_utf8)


def test_rejects_missing_required_columns() -> None:
    # Missing transaction_date and amount column
    csv_text = (
        "external_record_id,counterparty_name,reference_number,currency\n"
        "INV-1,Kaveri Office Supplies Pvt Ltd,INV-1,INR\n"
    )
    with pytest.raises(IngestionValidationError) as exc_info:
        parse_and_normalize_csv(_csv_input(SourceType.INVOICE, csv_text))

    msg = str(exc_info.value)
    assert "transaction_date" in msg
    assert "amount_minor_units" in msg


def test_rejects_header_only_csv_and_duplicate_headers() -> None:
    header_only = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
    )
    with pytest.raises(IngestionValidationError, match="no data rows"):
        parse_and_normalize_csv(_csv_input(SourceType.INVOICE, header_only))

    dup_headers = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency,currency\n"
        "INV-1,Acme,INV-1,2026-01-01,1000,INR,INR\n"
    )
    with pytest.raises(IngestionValidationError, match="Duplicate CSV column"):
        parse_and_normalize_csv(_csv_input(SourceType.INVOICE, dup_headers))


@pytest.mark.parametrize(
    ("csv_text", "expected_fragment"),
    [
        (
            "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            ",Kaveri Ltd,INV-1,2026-01-10,50000,INR\n",
            "external_record_id",
        ),
        (
            "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            "INV-1,,INV-1,2026-01-10,50000,INR\n",
            "counterparty_name",
        ),
        (
            "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            "INV-1,Kaveri Ltd,INV-1,2026-02-30,50000,INR\n",
            "transaction_date",
        ),
        (
            "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            "INV-1,Kaveri Ltd,INV-1,2026-01-10,125.50,INR\n",
            "amount_minor_units",
        ),
        (
            "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            "INV-1,Kaveri Ltd,INV-1,2026-01-10,-500,INR\n",
            "amount_minor_units",
        ),
        (
            "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            "INV-1,Kaveri Ltd,INV-1,2026-01-10,50000,IN\n",
            "currency",
        ),
        (
            "external_record_id,source_type,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
            "INV-1,payment,Kaveri Ltd,INV-1,2026-01-10,50000,INR\n",
            "source_type",
        ),
    ],
)
def test_rejects_invalid_row_values_with_clear_errors(
    csv_text: str,
    expected_fragment: str,
) -> None:
    with pytest.raises(IngestionValidationError) as exc_info:
        parse_and_normalize_csv(_csv_input(SourceType.INVOICE, csv_text))

    assert "row 2" in str(exc_info.value)
    assert expected_fragment in str(exc_info.value)


def test_ingests_messy_csvs_with_major_amounts_mixed_dates_and_duplicates(
    sqlite_session: Session,
) -> None:
    invoices_csv = (
        "\ufeffexternal_record_id,counterparty_name,reference_number,transaction_date,due_date,amount,currency,description\n"
        'INV-1,KAVERI OFFICE SUPPLIES PRIVATE LIMITED,INV/2026/0001,19/01/2026,18-Feb-2026,"₹1,250.50",inr,Office paper\n'
    )
    payments_csv = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount,currency\n"
        "PAY-1,Kaveri Off. Supplies P Ltd,INV-2026-0001,19-01-2026,1250.50,INR\n"
        "PAY-1-DUP,Kaveri Office Supplies Pvt Ltd,INV20260001,2026-01-19,1250.50,INR\n"
    )
    bank_csv = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "BNK-ORPHAN,,UNREF-88412,20260302,175000,INR\n"
    )

    result = ingest_csv_sources(
        sqlite_session,
        [
            _csv_input(SourceType.INVOICE, invoices_csv),
            _csv_input(SourceType.PAYMENT, payments_csv),
            _csv_input(SourceType.BANK_TRANSACTION, bank_csv),
        ],
        notes="Messy CSV test",
    )

    assert result.status == RunStatus.INGESTED.value
    assert result.invoice_count == 1
    assert result.payment_count == 2
    assert result.bank_transaction_count == 1
    assert result.total_records == 4
    assert result.duplicate_detection.duplicate_group_count == 1
    assert result.duplicate_detection.flagged_record_count == 2

    persisted_records = sqlite_session.scalars(
        select(FinancialRecord).where(FinancialRecord.reconciliation_run_id == result.run_id)
    ).all()
    assert len(persisted_records) == 4

    inv = next(r for r in persisted_records if r.external_record_id == "INV-1")
    assert inv.counterparty_name == "kaveri office supplies pvt ltd"
    assert inv.reference_number == "INV20260001"
    assert inv.transaction_date == date(2026, 1, 19)
    assert inv.amount_minor_units == 125050
    assert isinstance(inv.amount_minor_units, int)
    assert inv.currency == "INR"
    assert inv.raw_data["raw_row"]["amount"] == "₹1,250.50"
    assert inv.raw_data["normalized"]["due_date"] == "2026-02-18"
    assert inv.raw_data["duplicate"]["is_duplicate"] is False

    dup_payments = [r for r in persisted_records if r.source_type == SourceType.PAYMENT.value]
    assert len(dup_payments) == 2
    assert all(p.raw_data["duplicate"]["is_duplicate"] is True for p in dup_payments)
    assert {p.raw_data["duplicate"]["occurrence_number"] for p in dup_payments} == {1, 2}

    orphan = next(r for r in persisted_records if r.external_record_id == "BNK-ORPHAN")
    assert orphan.counterparty_name is None
    assert orphan.amount_minor_units == 175000


def test_ingest_full_sample_data_preserves_all_records_and_paise_amounts(
    sqlite_session: Session,
) -> None:
    sources = [
        CsvSourceInput.from_path(SourceType.INVOICE, SAMPLE_DATA_DIR / "invoices.csv"),
        CsvSourceInput.from_path(SourceType.PAYMENT, SAMPLE_DATA_DIR / "payments.csv"),
        CsvSourceInput.from_path(
            SourceType.BANK_TRANSACTION, SAMPLE_DATA_DIR / "bank_transactions.csv"
        ),
    ]

    result = ingest_csv_sources(sqlite_session, sources, notes="Sample data batch")

    assert result.invoice_count == 100
    assert result.payment_count == 100
    assert result.bank_transaction_count == 99
    assert result.total_records == 299
    assert result.duplicate_detection.duplicate_group_count == 5
    assert result.duplicate_detection.flagged_record_count == 10
    assert result.duplicate_detection.repeat_occurrence_count == 5

    run = sqlite_session.get(ReconciliationRun, result.run_id)
    assert run is not None
    assert run.status == RunStatus.INGESTED.value
    assert len(run.records) == 299

    expected_invoices = json.loads((SAMPLE_DATA_DIR / "invoices.json").read_text(encoding="utf-8"))
    db_invoices = {
        rec.external_record_id: rec
        for rec in run.records
        if rec.source_type == SourceType.INVOICE.value
    }
    for exp in expected_invoices:
        assert db_invoices[exp["external_record_id"]].amount_minor_units == exp["amount_minor_units"]


def test_api_routes_and_ingestion_endpoint(sqlite_session: Session) -> None:
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/ingest" in openapi_paths
    assert "/runs/{run_id}" in openapi_paths

    inv_upload = UploadFile(
        file=io.BytesIO((SAMPLE_DATA_DIR / "invoices.csv").read_bytes()),
        filename="invoices.csv",
        headers=Headers({"content-type": "text/csv"}),
    )
    pay_upload = UploadFile(
        file=io.BytesIO((SAMPLE_DATA_DIR / "payments.csv").read_bytes()),
        filename="payments.csv",
        headers=Headers({"content-type": "text/csv"}),
    )
    bnk_upload = UploadFile(
        file=io.BytesIO((SAMPLE_DATA_DIR / "bank_transactions.csv").read_bytes()),
        filename="bank_transactions.csv",
        headers=Headers({"content-type": "text/csv"}),
    )

    response = asyncio.run(
        ingest_financial_csvs(
            invoices_file=inv_upload,
            payments_file=pay_upload,
            bank_transactions_file=bnk_upload,
            notes="API upload test",
            db=sqlite_session,
        )
    )
    assert response.total_records == 299
    assert response.duplicate_detection.duplicate_group_count == 5

    fetched = get_ingestion_run(response.run_id, db=sqlite_session)
    assert fetched.id == response.run_id
    assert fetched.total_records == 299

    # Error handling checks
    with pytest.raises(HTTPException) as no_files_exc:
        asyncio.run(ingest_financial_csvs(db=sqlite_session))
    assert no_files_exc.value.status_code == 400

    bad_ext = UploadFile(
        file=io.BytesIO(b"{}"),
        filename="invoices.json",
        headers=Headers({"content-type": "application/json"}),
    )
    with pytest.raises(HTTPException) as unsupported_exc:
        asyncio.run(ingest_financial_csvs(invoices_file=bad_ext, db=sqlite_session))
    assert unsupported_exc.value.status_code == 415

    bad_csv = UploadFile(
        file=io.BytesIO(b"external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\nINV-1,Acme,INV-1,bad-date,100,INR\n"),
        filename="invoices.csv",
        headers=Headers({"content-type": "text/csv"}),
    )
    with pytest.raises(HTTPException) as validation_exc:
        asyncio.run(ingest_financial_csvs(invoices_file=bad_csv, db=sqlite_session))
    assert validation_exc.value.status_code == 422

    with pytest.raises(HTTPException) as not_found_exc:
        get_ingestion_run(uuid.uuid4(), db=sqlite_session)
    assert not_found_exc.value.status_code == 404


def test_postgres_persistence_when_configured() -> None:
    """Verify end-to-end ingestion persistence against PostgreSQL when configured."""
    try:
        url = get_settings().require_database_url()
    except DatabaseConfigError:
        pytest.skip("PostgreSQL database is not configured in environment.")

    engine = create_db_engine(url)
    created_run_id: uuid.UUID | None = None
    try:
        create_tables(engine)
        sources = [
            CsvSourceInput.from_path(SourceType.INVOICE, SAMPLE_DATA_DIR / "invoices.csv"),
            CsvSourceInput.from_path(SourceType.PAYMENT, SAMPLE_DATA_DIR / "payments.csv"),
            CsvSourceInput.from_path(
                SourceType.BANK_TRANSACTION, SAMPLE_DATA_DIR / "bank_transactions.csv"
            ),
        ]
        with Session(engine) as session:
            result = ingest_csv_sources(session, sources, notes="PostgreSQL integration test")
            created_run_id = result.run_id
            assert result.total_records == 299
            assert result.duplicate_detection.duplicate_group_count == 5

        # Verify persisted data is readable in a fresh session
        with Session(engine) as verify_session:
            persisted_run = verify_session.get(ReconciliationRun, created_run_id)
            assert persisted_run is not None
            assert persisted_run.total_records == 299
            assert persisted_run.run_metadata["duplicate_detection"]["duplicate_group_count"] == 5
            count = verify_session.scalars(
                select(FinancialRecord.id).where(
                    FinancialRecord.reconciliation_run_id == created_run_id
                )
            ).all()
            assert len(count) == 299
    finally:
        if created_run_id is not None:
            with Session(engine) as cleanup_session:
                run = cleanup_session.get(ReconciliationRun, created_run_id)
                if run is not None:
                    cleanup_session.delete(run)
                    cleanup_session.commit()
        engine.dispose()
