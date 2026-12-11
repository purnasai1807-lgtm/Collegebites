import pytest
from sqlalchemy import create_engine, inspect, text

from app.core.schema_sync import ensure_production_schema, verify_production_schema


def test_serverless_schema_check_requires_a_migrated_database(tmp_path):
    eng = create_engine(f"sqlite:///{(tmp_path / 'unmigrated.db').as_posix()}")

    with pytest.raises(RuntimeError, match="not migrated"):
        verify_production_schema(eng)

    assert inspect(eng).get_table_names() == []


def test_serverless_schema_check_rejects_stale_revision_without_mutating_database(tmp_path):
    eng = create_engine(f"sqlite:///{(tmp_path / 'stale.db').as_posix()}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('old_revision')"))

    with pytest.raises(RuntimeError, match="revision mismatch"):
        verify_production_schema(eng)

    with eng.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "old_revision"


def test_schema_sync_upgrades_unmigrated_receipts_and_printing_idempotently(tmp_path):
    db_file = tmp_path / "legacy_pre_c3d4.db"
    eng = create_engine(f"sqlite:///{db_file.as_posix()}")

    # Seed minimal legacy schema missing printer_devices, receipt_print_jobs new cols, and receipts.user_id
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE users (id CHAR(32) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE canteens (id CHAR(32) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE counters (id CHAR(32) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE payments (id CHAR(32) PRIMARY KEY)"))
        conn.execute(text("CREATE TABLE orders (id CHAR(32) PRIMARY KEY, customer_id CHAR(32))"))
        conn.execute(
            text(
                """
                CREATE TABLE receipts (
                    id CHAR(32) PRIMARY KEY,
                    order_id CHAR(32) NOT NULL,
                    receipt_number VARCHAR(48) NOT NULL,
                    pickup_token_code VARCHAR(16) NOT NULL,
                    reprint_count INTEGER NOT NULL DEFAULT 0,
                    receipt_snapshot TEXT NOT NULL,
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE receipt_print_jobs (
                    id CHAR(32) PRIMARY KEY,
                    receipt_id CHAR(32) NOT NULL,
                    order_id CHAR(32) NOT NULL,
                    job_type VARCHAR(32) NOT NULL DEFAULT 'customer_receipt',
                    print_format VARCHAR(16) NOT NULL DEFAULT '80mm',
                    status VARCHAR(32) NOT NULL DEFAULT 'queued',
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        )
        conn.execute(text("INSERT INTO users (id) VALUES ('11111111111111111111111111111111')"))
        conn.execute(
            text(
                "INSERT INTO orders (id, customer_id) VALUES ('22222222222222222222222222222222', '11111111111111111111111111111111')"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO receipts (id, order_id, receipt_number, pickup_token_code, receipt_snapshot)
                VALUES ('33333333333333333333333333333333', '22222222222222222222222222222222', 'REC-1', 'A001', '{}')
                """
            )
        )

    assert ensure_production_schema(eng) is True
    # Second run is a clean no-op
    assert ensure_production_schema(eng) is False

    insp = inspect(eng)
    assert insp.has_table("printer_devices")
    receipt_cols = {c["name"] for c in insp.get_columns("receipts")}
    assert "user_id" in receipt_cols

    job_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
    for expected in ("canteen_id", "payment_id", "printer_device_id", "idempotency_key", "claimed_by_agent"):
        assert expected in job_cols

    with eng.connect() as conn:
        uid = conn.execute(text("SELECT user_id FROM receipts WHERE receipt_number = 'REC-1'")).scalar_one()
        assert uid == "11111111111111111111111111111111"
