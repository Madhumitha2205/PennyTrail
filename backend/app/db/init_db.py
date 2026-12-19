"""Database initialization and verification helpers."""

from __future__ import annotations

import sys
from pathlib import Path

# Allow running directly as `python app/db/init_db.py` from `backend/`.
BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import Engine, inspect, text

from app.core.config import DatabaseConfigError, get_settings, mask_database_url
from app.db.base import Base
from app.db.session import create_db_engine
from app.models import FinancialRecord, ReconciliationRun  # noqa: F401


def create_tables(engine: Engine) -> list[str]:
    """Create all declared database tables if they do not exist."""
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    return sorted(inspector.get_table_names())


def verify_tables_queryable(engine: Engine) -> dict[str, int]:
    """Run lightweight read queries against expected tables to verify connectivity."""
    with engine.connect() as connection:
        run_count = connection.execute(text("SELECT COUNT(*) FROM reconciliation_runs")).scalar_one()
        record_count = connection.execute(text("SELECT COUNT(*) FROM financial_records")).scalar_one()
    return {
        "reconciliation_runs": int(run_count),
        "financial_records": int(record_count),
    }


def main() -> int:
    """Create schema tables in the configured database and verify queryability."""
    try:
        settings = get_settings()
        url = settings.require_database_url()
    except DatabaseConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    print(f"Connecting to database target: {mask_database_url(url)}")
    engine = create_db_engine(url)
    try:
        tables = create_tables(engine)
        counts = verify_tables_queryable(engine)
        print(f"Verified tables: {tables}")
        print(f"Row counts: {counts}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
