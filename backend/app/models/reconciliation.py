"""SQLAlchemy 2.x models for reconciliation runs and normalized financial records."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

JSON_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class RunStatus(str, Enum):
    """Lifecycle states of a reconciliation run."""

    PENDING = "pending"
    INGESTED = "ingested"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class SourceType(str, Enum):
    """Origin ledger or feed of a financial record."""

    INVOICE = "invoice"
    PAYMENT = "payment"
    BANK_TRANSACTION = "bank_transaction"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ReconciliationRun(Base):
    """Represents a single reconciliation batch/execution and its summary metrics."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'ingested', 'running', 'completed', 'failed')",
            name="valid_status",
        ),
        CheckConstraint(
            "(invoice_count IS NULL OR invoice_count >= 0) "
            "AND (payment_count IS NULL OR payment_count >= 0) "
            "AND (bank_transaction_count IS NULL OR bank_transaction_count >= 0) "
            "AND (total_records IS NULL OR total_records >= 0) "
            "AND (matched_count IS NULL OR matched_count >= 0) "
            "AND (unmatched_count IS NULL OR unmatched_count >= 0) "
            "AND (discrepancy_count IS NULL OR discrepancy_count >= 0)",
            name="non_negative_counts",
        ),
        Index("ix_reconciliation_runs_status", "status"),
        Index("ix_reconciliation_runs_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        doc="Unique internal identifier for the reconciliation run.",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
        doc="UTC timestamp when the run was created.",
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        doc="UTC timestamp when the run finished, if completed or failed.",
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=RunStatus.PENDING.value,
        doc="Current processing state of the reconciliation run.",
    )
    invoice_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional count of ingested invoice records in this run.",
    )
    payment_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional count of ingested payment records in this run.",
    )
    bank_transaction_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional count of ingested bank transaction records in this run.",
    )
    total_records: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional total number of financial records attached to this run.",
    )
    matched_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional count of matched records/clusters produced by reconciliation.",
    )
    unmatched_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional count of unmatched records remaining after reconciliation.",
    )
    discrepancy_count: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        doc="Optional count of records flagged with discrepancies or anomalies.",
    )
    run_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_VARIANT,
        nullable=True,
        doc="Optional structured metadata (e.g., input filenames, seed, tolerances).",
    )
    notes: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Optional operator or system notes about the reconciliation run.",
    )

    records: Mapped[list[FinancialRecord]] = relationship(
        back_populates="reconciliation_run",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"ReconciliationRun(id={self.id!s}, status={self.status!r}, "
            f"total_records={self.total_records!r})"
        )


class FinancialRecord(Base):
    """Normalized financial entry from invoices, payments, or bank statements."""

    __tablename__ = "financial_records"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('invoice', 'payment', 'bank_transaction')",
            name="valid_source_type",
        ),
        CheckConstraint(
            "amount_minor_units > 0",
            name="positive_amount_minor_units",
        ),
        CheckConstraint(
            "length(currency) = 3 AND currency = upper(currency)",
            name="iso_currency_code",
        ),
        CheckConstraint(
            "length(trim(external_record_id)) > 0",
            name="non_empty_external_record_id",
        ),
        Index("ix_financial_records_run_id", "reconciliation_run_id"),
        Index("ix_financial_records_run_source", "reconciliation_run_id", "source_type"),
        Index("ix_financial_records_run_date", "reconciliation_run_id", "transaction_date"),
        Index("ix_financial_records_external_id", "external_record_id"),
        Index("ix_financial_records_reference_number", "reference_number"),
        Index("ix_financial_records_counterparty_name", "counterparty_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        doc="Unique internal identifier for this financial record.",
    )
    reconciliation_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("reconciliation_runs.id", ondelete="CASCADE"),
        nullable=False,
        doc="Foreign key referencing the parent ReconciliationRun.",
    )
    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        doc="Source dataset type: 'invoice', 'payment', or 'bank_transaction'.",
    )
    external_record_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        doc="Identifier from the source system (non-unique to allow duplicate detection).",
    )
    counterparty_name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        doc="Vendor, customer, or payee name as reported by the source system.",
    )
    reference_number: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        doc="Invoice number, UTR, NEFT/IMPS reference, or payment reference.",
    )
    transaction_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        doc="Accounting or settlement date of the record.",
    )
    amount_minor_units: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        doc="Monetary amount in integer minor units (e.g., paise for INR).",
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        doc="Uppercase 3-letter ISO 4217 currency code (e.g., 'INR').",
    )
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        doc="Free-text memo, line-item summary, or bank narration.",
    )
    raw_data: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_VARIANT,
        nullable=True,
        doc="Original unnormalized input row preserved as JSON/JSONB for auditability.",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utc_now,
        server_default=func.now(),
        doc="UTC timestamp when the record was persisted.",
    )

    reconciliation_run: Mapped[ReconciliationRun] = relationship(
        back_populates="records",
    )

    def __repr__(self) -> str:
        return (
            f"FinancialRecord(id={self.id!s}, source_type={self.source_type!r}, "
            f"external_record_id={self.external_record_id!r}, "
            f"amount_minor_units={self.amount_minor_units})"
        )
