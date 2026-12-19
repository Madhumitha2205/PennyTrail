"""Tests for SQLAlchemy 2.x models, constraints, indexes, and PostgreSQL DDL compilation."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from app.db.init_db import create_tables, verify_tables_queryable
from app.models import Base, FinancialRecord, ReconciliationRun, RunStatus, SourceType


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


def test_schema_metadata_and_postgresql_ddl() -> None:
    assert set(Base.metadata.tables.keys()) == {"reconciliation_runs", "financial_records"}

    runs_table = Base.metadata.tables["reconciliation_runs"]
    records_table = Base.metadata.tables["financial_records"]

    fk_targets = {fk.column.table.name for fk in records_table.foreign_keys}
    assert fk_targets == {"reconciliation_runs"}

    record_indexes = {idx.name for idx in records_table.indexes}
    assert {
        "ix_financial_records_run_id",
        "ix_financial_records_run_source",
        "ix_financial_records_run_date",
        "ix_financial_records_external_id",
        "ix_financial_records_reference_number",
        "ix_financial_records_counterparty_name",
    }.issubset(record_indexes)

    runs_ddl = str(CreateTable(runs_table).compile(dialect=postgresql.dialect()))
    records_ddl = str(CreateTable(records_table).compile(dialect=postgresql.dialect()))
    assert "UUID" in runs_ddl
    assert "JSONB" in runs_ddl
    assert "BIGINT" in records_ddl
    assert "JSONB" in records_ddl
    assert "ON DELETE CASCADE" in records_ddl


def test_create_run_and_records_with_integer_minor_units(sqlite_session: Session) -> None:
    run = ReconciliationRun(
        status=RunStatus.INGESTED.value,
        invoice_count=1,
        payment_count=1,
        bank_transaction_count=0,
        total_records=2,
        run_metadata={"seed": 42, "source": "synthetic"},
        notes="Day 2 verification run",
    )
    inv = FinancialRecord(
        reconciliation_run=run,
        source_type=SourceType.INVOICE.value,
        external_record_id="INV-2026-0001",
        counterparty_name="Kaveri Office Supplies Pvt Ltd",
        reference_number="INV-2026-0001",
        transaction_date=date(2026, 1, 19),
        amount_minor_units=805675,
        currency="INR",
        description="Office supplies",
        raw_data={"tax_rate_bps": 500, "department": "Operations"},
    )
    pay = FinancialRecord(
        reconciliation_run=run,
        source_type=SourceType.PAYMENT.value,
        external_record_id="PAY-2026-0001",
        counterparty_name=None,
        reference_number=None,
        transaction_date=date(2026, 1, 20),
        amount_minor_units=805675,
        currency="INR",
        description=None,
        raw_data={"payment_method": "NEFT"},
    )
    sqlite_session.add(run)
    sqlite_session.commit()

    persisted_run = sqlite_session.get(ReconciliationRun, run.id)
    assert persisted_run is not None
    assert persisted_run.created_at is not None
    assert persisted_run.run_metadata == {"seed": 42, "source": "synthetic"}
    assert len(persisted_run.records) == 2
    assert isinstance(inv.amount_minor_units, int)
    assert pay.counterparty_name is None
    assert pay.raw_data == {"payment_method": "NEFT"}


def test_allows_duplicate_external_record_ids_within_run(sqlite_session: Session) -> None:
    run = ReconciliationRun(status=RunStatus.PENDING.value)
    r1 = FinancialRecord(
        reconciliation_run=run,
        source_type=SourceType.PAYMENT.value,
        external_record_id="PAY-DUP-1",
        transaction_date=date(2026, 2, 1),
        amount_minor_units=10000,
        currency="INR",
    )
    r2 = FinancialRecord(
        reconciliation_run=run,
        source_type=SourceType.PAYMENT.value,
        external_record_id="PAY-DUP-1",
        transaction_date=date(2026, 2, 1),
        amount_minor_units=10000,
        currency="INR",
    )
    sqlite_session.add_all([run, r1, r2])
    sqlite_session.commit()

    assert len(run.records) == 2


def test_cascade_delete_removes_child_records(sqlite_session: Session) -> None:
    run = ReconciliationRun(status=RunStatus.PENDING.value)
    record = FinancialRecord(
        reconciliation_run=run,
        source_type=SourceType.INVOICE.value,
        external_record_id="INV-1",
        transaction_date=date(2026, 1, 5),
        amount_minor_units=50000,
        currency="INR",
    )
    sqlite_session.add_all([run, record])
    sqlite_session.commit()

    sqlite_session.delete(run)
    sqlite_session.commit()

    assert sqlite_session.query(FinancialRecord).count() == 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"source_type": "credit_memo"},
        {"amount_minor_units": 0},
        {"amount_minor_units": -500},
        {"currency": "inr"},
        {"currency": "IN"},
        {"external_record_id": "   "},
    ],
)
def test_financial_record_check_constraints(
    sqlite_session: Session,
    kwargs: dict[str, object],
) -> None:
    run = ReconciliationRun(status=RunStatus.PENDING.value)
    sqlite_session.add(run)
    sqlite_session.flush()

    defaults: dict[str, object] = {
        "reconciliation_run_id": run.id,
        "source_type": SourceType.INVOICE.value,
        "external_record_id": "INV-CONSTRAINT-1",
        "transaction_date": date(2026, 1, 10),
        "amount_minor_units": 25000,
        "currency": "INR",
    }
    defaults.update(kwargs)
    sqlite_session.add(FinancialRecord(**defaults))

    with pytest.raises(IntegrityError):
        sqlite_session.commit()
    sqlite_session.rollback()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "archived"},
        {"invoice_count": -1},
        {"matched_count": -3},
    ],
)
def test_reconciliation_run_check_constraints(
    sqlite_session: Session,
    kwargs: dict[str, object],
) -> None:
    defaults: dict[str, object] = {"status": RunStatus.PENDING.value}
    defaults.update(kwargs)
    sqlite_session.add(ReconciliationRun(**defaults))

    with pytest.raises(IntegrityError):
        sqlite_session.commit()
    sqlite_session.rollback()


def test_inspector_sees_both_tables(sqlite_session: Session) -> None:
    inspector = inspect(sqlite_session.get_bind())
    assert set(inspector.get_table_names()) == {"reconciliation_runs", "financial_records"}


def test_init_db_create_tables_and_verify_queryable() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    try:
        tables = create_tables(engine)
        counts = verify_tables_queryable(engine)
        assert tables == ["financial_records", "reconciliation_runs"]
        assert counts == {"reconciliation_runs": 0, "financial_records": 0}
    finally:
        engine.dispose()
