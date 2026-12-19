"""API integration tests for FastAPI reconciliation endpoint and run persistence."""

from __future__ import annotations

import asyncio
import io
import uuid
from pathlib import Path

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app.api.ingestion import get_ingestion_run, ingest_financial_csvs
from app.api.reconciliation import reconcile_run
from app.core.config import DatabaseConfigError, get_settings
from app.db.init_db import create_tables
from app.db.session import create_db_engine
from app.main import app, health_check
from app.models import Base, ReconciliationRun, RunStatus, SourceType
from app.services.ingestion import CsvSourceInput, ingest_csv_sources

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


def _upload(filename: str, content: bytes) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": "text/csv"}),
    )


def test_reconciliation_route_registered_and_health_ok() -> None:
    openapi_paths = set(app.openapi()["paths"].keys())
    assert "/health" in openapi_paths
    assert "/ingest" in openapi_paths
    assert "/runs/{run_id}" in openapi_paths
    assert "/runs/{run_id}/reconcile" in openapi_paths
    assert health_check() == {"status": "ok"}


def test_reconcile_run_end_to_end_with_sample_data_and_idempotency(sqlite_session: Session) -> None:
    ingest_resp = asyncio.run(
        ingest_financial_csvs(
            invoices_file=_upload("invoices.csv", (SAMPLE_DATA_DIR / "invoices.csv").read_bytes()),
            payments_file=_upload("payments.csv", (SAMPLE_DATA_DIR / "payments.csv").read_bytes()),
            bank_transactions_file=_upload(
                "bank_transactions.csv", (SAMPLE_DATA_DIR / "bank_transactions.csv").read_bytes()
            ),
            notes="Day 4 API integration test",
            db=sqlite_session,
        )
    )

    first_rec = reconcile_run(ingest_resp.run_id, db=sqlite_session)
    assert first_rec.run_id == ingest_resp.run_id
    assert first_rec.status == RunStatus.COMPLETED.value
    assert first_rec.completed_at is not None
    assert first_rec.cached is False
    assert first_rec.summary.total_records == 299
    assert first_rec.summary.matched_count > 60
    assert first_rec.duplicate_detection.duplicate_group_count == 5
    assert len(first_rec.matches) > 0

    # Verify explainability fields are serialized cleanly
    exact_match = next(m for m in first_rec.matches if m.status == "matched_exact")
    assert len(exact_match.explanations) >= 1
    assert len(exact_match.candidate_details) >= 1
    assert len(exact_match.candidate_details[0].components) >= 1

    # Repeating reconciliation is idempotent and does not double-count
    second_rec = reconcile_run(ingest_resp.run_id, db=sqlite_session)
    assert second_rec.cached is True
    assert second_rec.summary == first_rec.summary
    assert len(second_rec.matches) == len(first_rec.matches)

    # Run summary endpoint preserves prior metadata and includes reconciliation summary
    summary = get_ingestion_run(ingest_resp.run_id, db=sqlite_session)
    assert summary.status == RunStatus.COMPLETED.value
    assert summary.matched_count == first_rec.summary.matched_count
    assert summary.unmatched_count == first_rec.summary.unmatched_count
    assert summary.discrepancy_count == first_rec.summary.discrepancy_count
    assert "source_files" in (summary.run_metadata or {})
    assert "reconciliation" in (summary.run_metadata or {})


def test_reconcile_nonexistent_and_invalid_state_runs(sqlite_session: Session) -> None:
    with pytest.raises(HTTPException) as not_found:
        reconcile_run(uuid.uuid4(), db=sqlite_session)
    assert not_found.value.status_code == 404

    empty_run = ReconciliationRun(status=RunStatus.PENDING.value)
    sqlite_session.add(empty_run)
    sqlite_session.commit()
    with pytest.raises(HTTPException) as empty_exc:
        reconcile_run(empty_run.id, db=sqlite_session)
    assert empty_exc.value.status_code == 400

    running_run = ReconciliationRun(status=RunStatus.RUNNING.value)
    sqlite_session.add(running_run)
    sqlite_session.commit()
    with pytest.raises(HTTPException) as conflict_exc:
        reconcile_run(running_run.id, db=sqlite_session)
    assert conflict_exc.value.status_code == 409


def test_reconcile_isolates_runs_and_handles_missing_source_types(sqlite_session: Session) -> None:
    inv_csv = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "INV-ISO-1,Kaveri Office Supplies Pvt Ltd,INV-ISO-1,2026-02-10,50000,INR\n"
    ).encode("utf-8")
    pay_csv = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "PAY-ISO-1,Kaveri Office Supplies Pvt Ltd,INV-ISO-1,2026-02-10,50000,INR\n"
    ).encode("utf-8")

    run_a = ingest_csv_sources(
        sqlite_session,
        [CsvSourceInput(source_type=SourceType.INVOICE, filename="inv.csv", content=inv_csv)],
    )
    run_b = ingest_csv_sources(
        sqlite_session,
        [CsvSourceInput(source_type=SourceType.PAYMENT, filename="pay.csv", content=pay_csv)],
    )

    res_a = reconcile_run(run_a.run_id, db=sqlite_session)
    assert res_a.summary.total_invoices == 1
    assert res_a.summary.total_payments == 0
    assert res_a.summary.matched_count == 0
    assert res_a.summary.unmatched_count == 1
    assert res_a.matches[0].status == "unmatched_invoice"

    res_b = reconcile_run(run_b.run_id, db=sqlite_session)
    assert res_b.summary.total_invoices == 0
    assert res_b.summary.total_payments == 1
    assert res_b.matches[0].status == "unmatched_payment"


def test_reconcile_exception_rolls_back_and_preserves_ingested_state(
    sqlite_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inv_csv = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "INV-ERR-1,Kaveri Office Supplies Pvt Ltd,INV-ERR-1,2026-02-10,50000,INR\n"
    ).encode("utf-8")
    run_res = ingest_csv_sources(
        sqlite_session,
        [CsvSourceInput(source_type=SourceType.INVOICE, filename="inv.csv", content=inv_csv)],
    )

    def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated engine failure")

    monkeypatch.setattr("app.api.reconciliation.reconcile_records", _boom)

    with pytest.raises(HTTPException) as err_exc:
        reconcile_run(run_res.run_id, db=sqlite_session)
    assert err_exc.value.status_code == 500

    persisted_run = sqlite_session.get(ReconciliationRun, run_res.run_id)
    assert persisted_run is not None
    assert persisted_run.status == RunStatus.INGESTED.value
    assert persisted_run.completed_at is None
    assert persisted_run.matched_count is None
    assert "reconciliation" not in (persisted_run.run_metadata or {})


def test_reconcile_postgres_roundtrip_when_configured() -> None:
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
            ingested = ingest_csv_sources(session, sources, notes="Day 4 PG reconcile test")
            created_run_id = ingested.run_id

            rec_resp = reconcile_run(created_run_id, db=session)
            assert rec_resp.status == RunStatus.COMPLETED.value
            assert rec_resp.summary.total_records == 299

        with Session(engine) as verify_session:
            run = verify_session.get(ReconciliationRun, created_run_id)
            assert run is not None
            assert run.status == RunStatus.COMPLETED.value
            assert run.matched_count == rec_resp.summary.matched_count
            assert "reconciliation" in (run.run_metadata or {})
    finally:
        if created_run_id is not None:
            with Session(engine) as cleanup_session:
                run = cleanup_session.get(ReconciliationRun, created_run_id)
                if run is not None:
                    cleanup_session.delete(run)
                    cleanup_session.commit()
        engine.dispose()
