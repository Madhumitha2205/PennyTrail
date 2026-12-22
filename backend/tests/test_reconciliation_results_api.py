"""API tests for GET /runs, GET /runs/{run_id}/results, validation, and data integrity."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.reconciliation import (
    get_reconciliation_results,
    list_reconciliation_runs,
    reconcile_run,
)
from app.main import app
from app.models import Base, ReconciliationRun, RunStatus, SourceType
from app.services.ingestion import CsvSourceInput, ingest_csv_sources
from app.services.reconciliation_engine import ReconciliationStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_DATA_DIR = REPO_ROOT / "sample_data"


@pytest.fixture()
def sqlite_session() -> Session:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


async def _send_asgi_options(path: str, origin: str) -> tuple[int, dict[str, str]]:
    """Invoke the FastAPI ASGI app directly for an HTTP OPTIONS preflight check."""
    status_code = 500
    response_headers: dict[str, str] = {}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "OPTIONS",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [
            (b"origin", origin.encode("ascii")),
            (b"access-control-request-method", b"GET"),
        ],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8000),
    }

    async def _receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message: dict[str, object]) -> None:
        nonlocal status_code, response_headers
        if message["type"] == "http.response.start":
            status_code = int(message["status"])  # type: ignore[arg-type]
            response_headers = {
                k.decode("latin1").lower(): v.decode("latin1")
                for k, v in message.get("headers", [])  # type: ignore[union-attr]
            }

    await app(scope, _receive, _send)
    return status_code, response_headers


def test_results_routes_registered_and_cors_configured() -> None:
    paths = set(app.openapi()["paths"].keys())
    assert "/runs" in paths
    assert "/runs/{run_id}/results" in paths

    status_code, headers = asyncio.run(_send_asgi_options("/runs", "http://localhost:5173"))
    assert status_code == 200
    assert headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_get_results_success_without_rerunning_reconciliation(
    sqlite_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ingested = ingest_csv_sources(
        sqlite_session,
        [
            CsvSourceInput.from_path(SourceType.INVOICE, SAMPLE_DATA_DIR / "invoices.csv"),
            CsvSourceInput.from_path(SourceType.PAYMENT, SAMPLE_DATA_DIR / "payments.csv"),
            CsvSourceInput.from_path(
                SourceType.BANK_TRANSACTION, SAMPLE_DATA_DIR / "bank_transactions.csv"
            ),
        ],
        notes="Day 5 results test",
    )
    reconcile_run(ingested.run_id, db=sqlite_session)

    def _should_not_rerun(*_args, **_kwargs):
        raise AssertionError("reconcile_records must not be called by GET /runs/{run_id}/results")

    monkeypatch.setattr("app.api.reconciliation.reconcile_records", _should_not_rerun)

    resp = get_reconciliation_results(
        ingested.run_id,
        match_status=None,
        search=None,
        limit=50,
        offset=0,
        db=sqlite_session,
    )
    assert resp.run_id == ingested.run_id
    assert resp.status == RunStatus.COMPLETED.value
    assert resp.completed_at is not None
    assert resp.summary.total_records == 299
    assert resp.summary.total_invoices == 100
    assert resp.summary.total_payments == 100
    assert resp.summary.total_bank_transactions == 99
    assert resp.duplicate_detection.duplicate_group_count == 5
    assert resp.total_matches > 0
    assert resp.limit == 50
    assert resp.offset == 0
    assert len(resp.matches) == min(50, resp.total_matches)

    runs = list_reconciliation_runs(limit=25, db=sqlite_session)
    assert len(runs) == 1
    assert runs[0].id == ingested.run_id
    assert runs[0].notes == "Day 5 results test"


def test_get_results_unknown_run_returns_404(sqlite_session: Session) -> None:
    missing_id = uuid.uuid4()
    with pytest.raises(HTTPException) as exc:
        get_reconciliation_results(
            missing_id,
            match_status=None,
            search=None,
            limit=50,
            offset=0,
            db=sqlite_session,
        )
    assert exc.value.status_code == 404
    assert "not found" in exc.value.detail["message"].lower()


def test_get_results_unreconciled_run_returns_409(sqlite_session: Session) -> None:
    inv_csv = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "INV-UNREC-1,Kaveri Office Supplies Pvt Ltd,INV-UNREC-1,2026-02-10,50000,INR\n"
    ).encode("utf-8")
    ingested = ingest_csv_sources(
        sqlite_session,
        [CsvSourceInput(source_type=SourceType.INVOICE, filename="inv.csv", content=inv_csv)],
    )

    with pytest.raises(HTTPException) as exc:
        get_reconciliation_results(
            ingested.run_id,
            match_status=None,
            search=None,
            limit=50,
            offset=0,
            db=sqlite_session,
        )
    assert exc.value.status_code == 409
    assert "not available" in exc.value.detail["message"].lower()


def test_get_results_filtering_search_and_pagination(sqlite_session: Session) -> None:
    ingested = ingest_csv_sources(
        sqlite_session,
        [
            CsvSourceInput.from_path(SourceType.INVOICE, SAMPLE_DATA_DIR / "invoices.csv"),
            CsvSourceInput.from_path(SourceType.PAYMENT, SAMPLE_DATA_DIR / "payments.csv"),
            CsvSourceInput.from_path(
                SourceType.BANK_TRANSACTION, SAMPLE_DATA_DIR / "bank_transactions.csv"
            ),
        ],
    )
    reconciled = reconcile_run(ingested.run_id, db=sqlite_session)
    exact_total = reconciled.summary.status_counts.get("matched_exact", 0)
    assert exact_total > 10

    p1 = get_reconciliation_results(
        ingested.run_id,
        match_status=ReconciliationStatus.MATCHED_EXACT,
        search=None,
        limit=5,
        offset=0,
        db=sqlite_session,
    )
    assert p1.total_matches == exact_total
    assert len(p1.matches) == 5
    assert all(m.status == "matched_exact" for m in p1.matches)

    p2 = get_reconciliation_results(
        ingested.run_id,
        match_status=ReconciliationStatus.MATCHED_EXACT,
        search=None,
        limit=5,
        offset=5,
        db=sqlite_session,
    )
    assert p2.total_matches == exact_total
    assert len(p2.matches) == 5
    assert {m.match_id for m in p1.matches}.isdisjoint({m.match_id for m in p2.matches})

    target_inv = p1.matches[0].invoice_ids[0]
    search_res = get_reconciliation_results(
        ingested.run_id,
        match_status=None,
        search=target_inv.lower(),
        limit=50,
        offset=0,
        db=sqlite_session,
    )
    assert search_res.total_matches >= 1
    assert any(target_inv in m.invoice_ids for m in search_res.matches)


def test_get_results_query_schema_validation_rules() -> None:
    params = app.openapi()["paths"]["/runs/{run_id}/results"]["get"]["parameters"]
    by_name = {p["name"]: p["schema"] for p in params}
    assert by_name["limit"]["minimum"] == 1
    assert by_name["limit"]["maximum"] == 500
    assert by_name["offset"]["minimum"] == 0
    assert "status" in by_name


def test_get_results_empty_matches_and_run_isolation(sqlite_session: Session) -> None:
    inv_a = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "INV-A-1,Vendor A,INV-A-1,2026-02-10,10000,INR\n"
    ).encode("utf-8")
    inv_b = (
        "external_record_id,counterparty_name,reference_number,transaction_date,amount_minor_units,currency\n"
        "INV-B-1,Vendor B,INV-B-1,2026-02-11,20000,INR\n"
    ).encode("utf-8")

    run_a = ingest_csv_sources(
        sqlite_session,
        [CsvSourceInput(source_type=SourceType.INVOICE, filename="a.csv", content=inv_a)],
    )
    run_b = ingest_csv_sources(
        sqlite_session,
        [CsvSourceInput(source_type=SourceType.INVOICE, filename="b.csv", content=inv_b)],
    )
    reconcile_run(run_a.run_id, db=sqlite_session)
    reconcile_run(run_b.run_id, db=sqlite_session)

    resp_a = get_reconciliation_results(
        run_a.run_id,
        match_status=None,
        search=None,
        limit=50,
        offset=0,
        db=sqlite_session,
    )
    assert resp_a.total_matches == 1
    assert resp_a.matches[0].invoice_ids == ["INV-A-1"]

    empty_filter = get_reconciliation_results(
        run_a.run_id,
        match_status=ReconciliationStatus.MATCHED_EXACT,
        search=None,
        limit=50,
        offset=0,
        db=sqlite_session,
    )
    assert empty_filter.total_matches == 0
    assert empty_filter.matches == []

    empty_run = ReconciliationRun(
        status=RunStatus.COMPLETED.value,
        completed_at=datetime.now(timezone.utc),
        run_metadata={
            "reconciliation": {
                "summary": {
                    "total_invoices": 0,
                    "total_payments": 0,
                    "total_bank_transactions": 0,
                    "total_records": 0,
                    "matched_count": 0,
                    "unmatched_count": 0,
                    "discrepancy_count": 0,
                    "status_counts": {},
                },
                "duplicate_detection": {
                    "duplicate_group_count": 0,
                    "flagged_record_count": 0,
                    "repeat_occurrence_count": 0,
                    "groups": [],
                },
                "matches": [],
            }
        },
    )
    sqlite_session.add(empty_run)
    sqlite_session.commit()

    empty_resp = get_reconciliation_results(
        empty_run.id,
        match_status=None,
        search=None,
        limit=50,
        offset=0,
        db=sqlite_session,
    )
    assert empty_resp.total_matches == 0
    assert empty_resp.matches == []


def test_get_results_malformed_stored_data_returns_500(sqlite_session: Session) -> None:
    malformed_run = ReconciliationRun(
        status=RunStatus.COMPLETED.value,
        completed_at=datetime.now(timezone.utc),
        run_metadata={"reconciliation": {"summary": "invalid", "matches": "not-a-list"}},
    )
    sqlite_session.add(malformed_run)
    sqlite_session.commit()

    with pytest.raises(HTTPException) as exc:
        get_reconciliation_results(
            malformed_run.id,
            match_status=None,
            search=None,
            limit=50,
            offset=0,
            db=sqlite_session,
        )
    assert exc.value.status_code == 500
    assert "malformed" in exc.value.detail["message"].lower()
