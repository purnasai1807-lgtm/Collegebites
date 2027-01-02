"""Schema compatibility checks and idempotent development/runtime synchronization."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Iterable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger("collegebites.schema_sync")

_REQUIRED_PRINT_JOB_COLS = (
    "canteen_id",
    "payment_id",
    "printer_device_id",
    "idempotency_key",
    "max_retries",
    "payload_checksum",
    "total_bytes",
    "total_segments",
    "last_printed_byte_offset",
    "last_printed_segment_index",
    "resume_mode",
    "paused_reason",
    "paused_at",
    "started_at",
    "completed_at",
    "next_retry_at",
    "claimed_by_agent",
    "delivery_stage",
    "completion_confirmed",
    "confirmation_source",
    "failure_code",
    "reconciled_by_user_id",
    "reconciled_at",
    "reconciliation_notes",
)


_REQUIRED_ORDER_COLS = (
    "prep_deadline_at",
    "is_delayed",
    "delayed_at",
    "warning_10_sent_at",
    "warning_5_sent_at",
    "delay_notified_at",
)

_REQUIRED_QR_COLS = (
    "kitchen_qr_token_hash",
    "kitchen_qr_payload_encoded",
    "kitchen_qr_used_at",
    "kitchen_qr_scanned_by_user_id",
    "issued_at",
    "valid_until",
    "extended_until",
    "extension_reason",
    "extended_by_user_id",
    "extension_count",
)


def _schema_needs_sync(insp) -> bool:
    # Skip empty/uninitialized databases (those belong to `alembic upgrade head` or `Base.metadata.create_all`)
    if not insp.has_table("receipts") or not insp.has_table("receipt_print_jobs"):
        return False
    if not insp.has_table("printer_devices") or not insp.has_table("print_attempts"):
        return True
    if not insp.has_table("daily_sequence_counters") or not insp.has_table("daily_token_counters"):
        return True
    for cqr_tbl in (
        "custom_qr_payments",
        "custom_qr_payment_attempts",
        "custom_qr_transactions",
        "custom_qr_webhook_events",
        "custom_qr_refunds",
        "custom_qr_settlements",
        "custom_qr_reconciliations",
        "custom_qr_payment_audit_logs",
    ):
        if not insp.has_table(cqr_tbl):
            return True
    p_cols = {c["name"] for c in insp.get_columns("printer_devices")}
    if "last_successful_print_at" not in p_cols or "hardware_flags" not in p_cols:
        return True
    receipt_cols = {c["name"] for c in insp.get_columns("receipts")}
    if "user_id" not in receipt_cols or "business_date" not in receipt_cols or "daily_receipt_sequence" not in receipt_cols:
        return True
    job_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
    if any(col not in job_cols for col in _REQUIRED_PRINT_JOB_COLS):
        return True
    if insp.has_table("orders"):
        order_col_info = insp.get_columns("orders")
        order_cols = {c["name"] for c in order_col_info}
        if any(col not in order_cols for col in _REQUIRED_ORDER_COLS):
            return True
        if "business_date" not in order_cols or "daily_order_sequence" not in order_cols:
            return True
        if any(
            col not in order_cols
            for col in ("token_business_date", "daily_token_number", "token_id", "paid_at")
        ):
            return True
        if any(c["name"] == "counter_id" and c.get("nullable") is False for c in order_col_info):
            return True
        if "payment_status" in order_cols and "confirmed_at" in order_cols:
            order_idx = {i["name"] for i in insp.get_indexes("orders")}
            if "ix_orders_payment_confirmed_at" not in order_idx:
                return True
    if insp.has_table("payments"):
        pay_cols = {c["name"] for c in insp.get_columns("payments")}
        if "status" in pay_cols and "confirmed_at" in pay_cols:
            pay_idx = {i["name"] for i in insp.get_indexes("payments")}
            if "ix_payments_status_confirmed_at" not in pay_idx:
                return True
    if insp.has_table("order_items"):
        oi_cols = {c["name"] for c in insp.get_columns("order_items")}
        if "order_id" in oi_cols and "food_item_id" in oi_cols:
            oi_idx = {i["name"] for i in insp.get_indexes("order_items")}
            if "ix_order_items_order_food" not in oi_idx:
                return True
    if insp.has_table("order_qr_codes"):
        qr_cols = {c["name"] for c in insp.get_columns("order_qr_codes")}
        if any(col not in qr_cols for col in _REQUIRED_QR_COLS):
            return True
    if not insp.has_table("local_transaction_journal"):
        return True
    if insp.has_table("operational_incidents"):
        inc_cols = {c["name"] for c in insp.get_columns("operational_incidents")}
        if "acknowledged_at" not in inc_cols or "acknowledged_by_user_id" not in inc_cols:
            return True
    if insp.has_table("reviews"):
        rev_col_info = insp.get_columns("reviews")
        rev_cols = {c["name"] for c in rev_col_info}
        if any(col not in rev_cols for col in ("category", "sentiment", "sentiment_score", "is_anonymous")):
            return True
        if any(c["name"] == "food_item_id" and c.get("nullable") is False for c in rev_col_info):
            return True
    if insp.has_table("stock_movements"):
        sm_idx = {i["name"] for i in insp.get_indexes("stock_movements")}
        if "uq_stock_movement_order_deduct" not in sm_idx:
            return True
    if insp.has_table("notifications"):
        nf_idx = {i["name"] for i in insp.get_indexes("notifications")}
        if "uq_notifications_dedup_key" not in nf_idx:
            return True
    if insp.has_table("users"):
        user_cols = {c["name"] for c in insp.get_columns("users")}
        if any(
            col not in user_cols
            for col in (
                "must_change_password",
                "password_changed_at",
                "mfa_enabled",
                "mfa_required",
                "mfa_secret_encrypted",
                "mfa_pending_secret_encrypted",
                "mfa_recovery_codes_hashes",
                "mfa_verified_at",
            )
        ):
            return True
    if not insp.has_table("automation_events"):
        return True
    for wallet_tbl in ("wallets", "wallet_transactions", "wallet_topups", "pending_refunds"):
        if not insp.has_table(wallet_tbl):
            return True
    if insp.has_table("food_items"):
        fi_cols = {c["name"] for c in insp.get_columns("food_items")}
        if "available_portions" not in fi_cols or "reserved_quantity" not in fi_cols:
            return True
    for sr_tbl in (
        "stock_reservations",
        "reservation_items",
        "refund_transactions",
        "order_payment_events",
        "inventory_transactions",
        "email_otp_codes",
    ):
        if not insp.has_table(sr_tbl):
            return True
    if insp.has_table("orders"):
        o_cols = {c["name"] for c in insp.get_columns("orders")}
        if any(col not in o_cols for col in ("failure_reason", "portion_deducted", "wallet_amount_applied", "wallet_debit_reference")):
            return True
    if insp.has_table("wallet_transactions"):
        wt_cols = {c["name"] for c in insp.get_columns("wallet_transactions")}
        if any(col not in wt_cols for col in ("balance_before", "status")):
            return True
    if insp.has_table("refund_transactions"):
        rt_cols = {c["name"] for c in insp.get_columns("refund_transactions")}
        if any(col not in rt_cols for col in ("refund_method", "user_id", "wallet_transaction_id", "is_partial")):
            return True
    if insp.has_table("wallet_topups"):
        wtup_cols = {c["name"] for c in insp.get_columns("wallet_topups")}
        if "provider_refund_id" not in wtup_cols:
            return True
    return False


def _try_alembic_upgrade(target_engine: Engine) -> bool:
    backend_root = Path(__file__).resolve().parents[2]
    ini_path = backend_root / "alembic.ini"
    migrations_dir = backend_root / "migrations"
    if not ini_path.exists() or not migrations_dir.exists():
        return False
    try:
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(ini_path))
        cfg.set_main_option("script_location", str(migrations_dir))
        cfg.set_main_option("sqlalchemy.url", target_engine.url.render_as_string(hide_password=False))
        command.upgrade(cfg, "head")
        return True
    except Exception as exc:
        logger.warning("Alembic auto-upgrade fell back to idempotent DDL check: %s", exc)
        return False


def verify_production_schema(target_engine: Engine) -> None:
    """Verify a serverless database is migrated without mutating it during cold start."""
    backend_root = Path(__file__).resolve().parents[2]
    ini_path = backend_root / "alembic.ini"
    migrations_dir = backend_root / "migrations"
    if not ini_path.exists() or not migrations_dir.exists():
        raise RuntimeError("Alembic configuration is missing; production schema cannot be verified.")

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    cfg = Config(str(ini_path))
    cfg.set_main_option("script_location", str(migrations_dir))
    expected_head = ScriptDirectory.from_config(cfg).get_current_head()
    if not expected_head:
        raise RuntimeError("No Alembic migration head is configured for production.")

    inspector = inspect(target_engine)
    if not inspector.has_table("alembic_version"):
        raise RuntimeError("Production database is not migrated; run `alembic upgrade head` before deployment.")
    if _schema_needs_sync(inspector):
        raise RuntimeError("Production database is missing required schema structures; run `alembic upgrade head`.")

    with target_engine.connect() as connection:
        database_revisions = set(
            connection.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
        )
    if database_revisions != {expected_head}:
        raise RuntimeError(
            "Production database revision mismatch: "
            f"expected {expected_head}, found {', '.join(sorted(database_revisions)) or 'no revision'}; "
            "run `alembic upgrade head` before deployment."
        )


def _ensure_indexes(conn: Connection, statements: Iterable[str]) -> None:
    for sql in statements:
        conn.execute(text(sql))


def _apply_idempotent_ddl(target_engine: Engine) -> None:
    from app.models.campus_ops import AutomationEvent
    from app.models.custom_qr import (
        CustomQRPayment,
        CustomQRPaymentAttempt,
        CustomQRPaymentAuditLog,
        CustomQRReconciliation,
        CustomQRRefund,
        CustomQRSettlement,
        CustomQRTransaction,
        CustomQRWebhookEvent,
    )
    from app.models.order import DailySequenceCounter
    from app.models.payment import DailyTokenCounter, PrintAttempt, PrinterDevice
    from app.models.system import LocalTransactionJournal
    from app.models.wallet import PendingRefund, Wallet, WalletTopup, WalletTransaction

    dialect = target_engine.dialect.name
    uuid_type = "UUID" if dialect == "postgresql" else "CHAR(32)"
    ts_type = "TIMESTAMPTZ" if dialect == "postgresql" else "DATETIME"
    json_type = "JSON"

    PrinterDevice.__table__.create(bind=target_engine, checkfirst=True)
    PrintAttempt.__table__.create(bind=target_engine, checkfirst=True)
    AutomationEvent.__table__.create(bind=target_engine, checkfirst=True)
    LocalTransactionJournal.__table__.create(bind=target_engine, checkfirst=True)
    DailySequenceCounter.__table__.create(bind=target_engine, checkfirst=True)
    DailyTokenCounter.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRPayment.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRPaymentAttempt.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRTransaction.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRWebhookEvent.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRRefund.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRSettlement.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRReconciliation.__table__.create(bind=target_engine, checkfirst=True)
    CustomQRPaymentAuditLog.__table__.create(bind=target_engine, checkfirst=True)
    Wallet.__table__.create(bind=target_engine, checkfirst=True)
    WalletTransaction.__table__.create(bind=target_engine, checkfirst=True)
    WalletTopup.__table__.create(bind=target_engine, checkfirst=True)
    PendingRefund.__table__.create(bind=target_engine, checkfirst=True)

    from app.models.stock_reservation import (
        InventoryTransaction,
        OrderPaymentEvent,
        RefundTransaction,
        ReservationItem,
        StockReservation,
    )

    StockReservation.__table__.create(bind=target_engine, checkfirst=True)
    ReservationItem.__table__.create(bind=target_engine, checkfirst=True)
    RefundTransaction.__table__.create(bind=target_engine, checkfirst=True)
    OrderPaymentEvent.__table__.create(bind=target_engine, checkfirst=True)
    InventoryTransaction.__table__.create(bind=target_engine, checkfirst=True)

    from app.models.auth import EmailOtpCode

    EmailOtpCode.__table__.create(bind=target_engine, checkfirst=True)

    with target_engine.begin() as conn:
        if dialect == "postgresql":
            # Transaction-scoped lock safe with PgBouncer transaction pooling
            conn.execute(text("SELECT pg_advisory_xact_lock(78451239)"))

        insp = inspect(conn)

        # 1. Sync receipt_print_jobs columns (migration c3d4e5f6a7b8)
        job_cols = {c["name"] for c in insp.get_columns("receipt_print_jobs")}
        job_col_defs: list[tuple[str, str]] = [
            ("canteen_id", f"{uuid_type} REFERENCES canteens(id) ON DELETE CASCADE"),
            ("payment_id", f"{uuid_type} REFERENCES payments(id) ON DELETE SET NULL"),
            ("printer_device_id", f"{uuid_type} REFERENCES printer_devices(id) ON DELETE SET NULL"),
            ("idempotency_key", "VARCHAR(120)"),
            ("max_retries", "INTEGER NOT NULL DEFAULT 10"),
            ("payload_checksum", "VARCHAR(64)"),
            ("total_bytes", "INTEGER NOT NULL DEFAULT 0"),
            ("total_segments", "INTEGER NOT NULL DEFAULT 0"),
            ("last_printed_byte_offset", "INTEGER NOT NULL DEFAULT 0"),
            ("last_printed_segment_index", "INTEGER NOT NULL DEFAULT 0"),
            ("resume_mode", "VARCHAR(32) NOT NULL DEFAULT 'exact_offset'"),
            ("paused_reason", "VARCHAR(255)"),
            ("paused_at", ts_type),
            ("started_at", ts_type),
            ("completed_at", ts_type),
            ("next_retry_at", ts_type),
            ("claimed_by_agent", "VARCHAR(120)"),
            ("delivery_stage", "VARCHAR(32) NOT NULL DEFAULT 'queued'"),
            ("completion_confirmed", f"BOOLEAN NOT NULL DEFAULT {'FALSE' if dialect == 'postgresql' else '0'}"),
            ("confirmation_source", "VARCHAR(48)"),
            ("failure_code", "VARCHAR(48)"),
            ("reconciled_by_user_id", f"{uuid_type} REFERENCES users(id) ON DELETE SET NULL"),
            ("reconciled_at", ts_type),
            ("reconciliation_notes", "VARCHAR(255)"),
        ]
        for col_name, col_def in job_col_defs:
            if col_name not in job_cols:
                if dialect == "postgresql":
                    conn.execute(text(f"ALTER TABLE receipt_print_jobs ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                else:
                    conn.execute(text(f"ALTER TABLE receipt_print_jobs ADD COLUMN {col_name} {col_def}"))

        p_cols = {c["name"] for c in insp.get_columns("printer_devices")}
        for col_name, col_def in (
            ("last_successful_print_at", ts_type),
            ("hardware_flags", json_type),
        ):
            if col_name not in p_cols:
                if dialect == "postgresql":
                    conn.execute(text(f"ALTER TABLE printer_devices ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                else:
                    conn.execute(text(f"ALTER TABLE printer_devices ADD COLUMN {col_name} {col_def}"))

        _ensure_indexes(
            conn,
            [
                "CREATE INDEX IF NOT EXISTS ix_receipt_print_jobs_canteen_id ON receipt_print_jobs (canteen_id)",
                "CREATE INDEX IF NOT EXISTS ix_receipt_print_jobs_payment_id ON receipt_print_jobs (payment_id)",
                "CREATE INDEX IF NOT EXISTS ix_receipt_print_jobs_printer_device_id ON receipt_print_jobs (printer_device_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_receipt_print_jobs_idempotency_key ON receipt_print_jobs (idempotency_key)",
                "CREATE INDEX IF NOT EXISTS ix_print_jobs_status_created ON receipt_print_jobs (status, created_at)",
                "CREATE INDEX IF NOT EXISTS ix_print_jobs_canteen_status_created ON receipt_print_jobs (canteen_id, status, created_at)",
            ],
        )

        # 2. Sync receipts.user_id + backfill (migration 1f9a2b3c4d5e)
        receipt_cols = {c["name"] for c in insp.get_columns("receipts")}
        if "user_id" not in receipt_cols:
            if dialect == "postgresql":
                conn.execute(
                    text("ALTER TABLE receipts ADD COLUMN IF NOT EXISTS user_id UUID REFERENCES users(id) ON DELETE SET NULL")
                )
            else:
                conn.execute(
                    text("ALTER TABLE receipts ADD COLUMN user_id CHAR(32) REFERENCES users(id) ON DELETE SET NULL")
                )

        _ensure_indexes(
            conn,
            [
                "CREATE INDEX IF NOT EXISTS ix_receipts_user_id ON receipts (user_id)",
                "CREATE INDEX IF NOT EXISTS ix_receipts_user_created ON receipts (user_id, created_at)",
            ],
        )
        rec_cols_now = {c["name"] for c in insp.get_columns("receipts")}
        for col_name, col_def in (("business_date", "DATE"), ("daily_receipt_sequence", "INTEGER")):
            if col_name not in rec_cols_now:
                if dialect == "postgresql":
                    conn.execute(text(f"ALTER TABLE receipts ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                else:
                    conn.execute(text(f"ALTER TABLE receipts ADD COLUMN {col_name} {col_def}"))
        _ensure_indexes(
            conn,
            [
                "CREATE INDEX IF NOT EXISTS ix_receipts_business_date ON receipts (business_date)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_receipts_business_date_seq ON receipts (business_date, daily_receipt_sequence)",
            ],
        )
        conn.execute(
            text(
                """
                UPDATE receipts
                SET user_id = (
                    SELECT orders.customer_id
                    FROM orders
                    WHERE orders.id = receipts.order_id
                )
                WHERE user_id IS NULL
                """
            )
        )

        # 3. Sync orders SLA / countdown / delay columns (migration 2a3b4c5d6e7f)
        if insp.has_table("orders"):
            order_cols = {c["name"] for c in insp.get_columns("orders")}
            if dialect == "postgresql" and "counter_id" in order_cols:
                conn.execute(text("ALTER TABLE orders ALTER COLUMN counter_id DROP NOT NULL"))
            bool_false = "FALSE" if dialect == "postgresql" else "0"
            order_col_defs: list[tuple[str, str]] = [
                ("prep_deadline_at", ts_type),
                ("is_delayed", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
                ("delayed_at", ts_type),
                ("warning_10_sent_at", ts_type),
                ("warning_5_sent_at", ts_type),
                ("delay_notified_at", ts_type),
                ("business_date", "DATE"),
                ("daily_order_sequence", "INTEGER"),
                ("token_business_date", "DATE"),
                ("daily_token_number", "INTEGER"),
                ("token_id", "VARCHAR(32)"),
                ("paid_at", ts_type),
            ]
            for col_name, col_def in order_col_defs:
                if col_name not in order_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE orders ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE orders ADD COLUMN {col_name} {col_def}"))
            _ensure_indexes(
                conn,
                [
                    "CREATE INDEX IF NOT EXISTS ix_orders_business_date ON orders (business_date)",
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_orders_business_date_seq ON orders (business_date, daily_order_sequence)",
                    "CREATE INDEX IF NOT EXISTS ix_orders_token_business_date ON orders (token_business_date)",
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_orders_token_id ON orders (token_id)",
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_orders_token_date_number ON orders (token_business_date, daily_token_number)",
                ],
            )
            if dialect == "postgresql":
                conn.execute(text("ALTER TABLE pickup_tokens ALTER COLUMN token_code TYPE VARCHAR(32)"))
                conn.execute(text("ALTER TABLE receipts ALTER COLUMN pickup_token_code TYPE VARCHAR(32)"))
            if "status" in order_cols:
                _ensure_indexes(
                    conn,
                    [
                        "CREATE INDEX IF NOT EXISTS ix_orders_active_deadline ON orders (status, prep_deadline_at, is_delayed)",
                    ],
                )
            if dialect == "postgresql":
                conn.execute(
                    text(
                        """
                        UPDATE orders
                        SET prep_deadline_at = COALESCE(confirmed_at, created_at) + INTERVAL '30 minutes'
                        WHERE payment_status = 'CONFIRMED' AND prep_deadline_at IS NULL
                        """
                    )
                )

        # 4. Sync order_qr_codes separate Kitchen QR + validity/extension columns (migrations 2a3b4c5d6e7f & 6e7f8a9b0c1d)
        if insp.has_table("order_qr_codes"):
            qr_cols = {c["name"] for c in insp.get_columns("order_qr_codes")}
            qr_col_defs: list[tuple[str, str]] = [
                ("kitchen_qr_token_hash", "VARCHAR(128)"),
                ("kitchen_qr_payload_encoded", "VARCHAR(512)"),
                ("kitchen_qr_used_at", ts_type),
                ("kitchen_qr_scanned_by_user_id", f"{uuid_type} REFERENCES users(id) ON DELETE SET NULL"),
                ("issued_at", ts_type),
                ("valid_until", ts_type),
                ("extended_until", ts_type),
                ("extension_reason", "VARCHAR(255)"),
                ("extended_by_user_id", f"{uuid_type} REFERENCES users(id) ON DELETE SET NULL"),
                ("extension_count", "INTEGER NOT NULL DEFAULT 0"),
            ]
            for col_name, col_def in qr_col_defs:
                if col_name not in qr_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE order_qr_codes ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE order_qr_codes ADD COLUMN {col_name} {col_def}"))
            _ensure_indexes(
                conn,
                [
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_order_qr_codes_kitchen_qr_token_hash ON order_qr_codes (kitchen_qr_token_hash)",
                ],
            )
            if dialect == "postgresql":
                conn.execute(
                    text(
                        """
                        UPDATE order_qr_codes AS q
                        SET
                            issued_at = COALESCE(q.issued_at, o.confirmed_at, q.created_at),
                            valid_until = COALESCE(
                                q.valid_until,
                                o.prep_deadline_at,
                                COALESCE(o.confirmed_at, q.created_at) + INTERVAL '30 minutes'
                            )
                        FROM orders AS o
                        WHERE o.id = q.order_id
                          AND (q.issued_at IS NULL OR q.valid_until IS NULL)
                        """
                    )
                )

        # 5. Sync College Owner role, permission & analytics indexes (migration 3b4c5d6e7f8a)
        if insp.has_table("orders"):
            ord_cols_now = {c["name"] for c in insp.get_columns("orders")}
            if "payment_status" in ord_cols_now and "confirmed_at" in ord_cols_now:
                _ensure_indexes(conn, ["CREATE INDEX IF NOT EXISTS ix_orders_payment_confirmed_at ON orders (payment_status, confirmed_at)"])
        if insp.has_table("payments"):
            pay_cols_now = {c["name"] for c in insp.get_columns("payments")}
            if "status" in pay_cols_now and "confirmed_at" in pay_cols_now:
                _ensure_indexes(conn, ["CREATE INDEX IF NOT EXISTS ix_payments_status_confirmed_at ON payments (status, confirmed_at)"])
        if insp.has_table("order_items"):
            oi_cols_now = {c["name"] for c in insp.get_columns("order_items")}
            if "order_id" in oi_cols_now and "food_item_id" in oi_cols_now:
                _ensure_indexes(conn, ["CREATE INDEX IF NOT EXISTS ix_order_items_order_food ON order_items (order_id, food_item_id)"])
        if insp.has_table("roles") and insp.has_table("permissions") and insp.has_table("role_permissions"):
            from datetime import datetime, timezone
            import uuid

            now = datetime.now(timezone.utc)
            is_sqlite = dialect == "sqlite"

            def _new_id():
                u = uuid.uuid4()
                return u.hex if is_sqlite else u

            role_id = conn.execute(text("SELECT id FROM roles WHERE name = 'COLLEGE_OWNER'")).scalar()
            if not role_id:
                role_id = _new_id()
                conn.execute(
                    text(
                        """
                        INSERT INTO roles (id, name, display_name, description, is_system, created_at, updated_at)
                        VALUES (:id, 'COLLEGE_OWNER', 'College Owner', 'Read-only executive cafeteria analytics role', :is_sys, :now, :now)
                        """
                    ),
                    {"id": role_id, "is_sys": 1 if is_sqlite else True, "now": now},
                )
            perm_id = conn.execute(text("SELECT id FROM permissions WHERE code = 'owner_analytics:view'")).scalar()
            if not perm_id:
                perm_id = _new_id()
                conn.execute(
                    text(
                        """
                        INSERT INTO permissions (id, code, resource, action, description, created_at, updated_at)
                        VALUES (:id, 'owner_analytics:view', 'owner_analytics', 'view', 'Read-only College Owner analytics access', :now, :now)
                        """
                    ),
                    {"id": perm_id, "now": now},
                )
            link_exists = conn.execute(
                text("SELECT 1 FROM role_permissions WHERE role_id = :rid AND permission_id = :pid"),
                {"rid": role_id, "pid": perm_id},
            ).scalar()
            if not link_exists:
                conn.execute(
                    text(
                        """
                        INSERT INTO role_permissions (id, role_id, permission_id, created_at, updated_at)
                        VALUES (:id, :rid, :pid, :now, :now)
                        """
                    ),
                    {"id": _new_id(), "rid": role_id, "pid": perm_id, "now": now},
                )

        # 6. Sync Master Ecosystem schema upgrades (migration 4c5d6e7f8a9b)
        bool_false = "FALSE" if dialect == "postgresql" else "0"
        if insp.has_table("operational_incidents"):
            inc_cols = {c["name"] for c in insp.get_columns("operational_incidents")}
            for col_name, col_def in (
                ("acknowledged_at", ts_type),
                ("acknowledged_by_user_id", f"{uuid_type} REFERENCES users(id) ON DELETE SET NULL"),
            ):
                if col_name not in inc_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE operational_incidents ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE operational_incidents ADD COLUMN {col_name} {col_def}"))

        if insp.has_table("reviews"):
            rev_col_info = insp.get_columns("reviews")
            rev_cols = {c["name"] for c in rev_col_info}
            if dialect == "postgresql" and any(c["name"] == "food_item_id" and c.get("nullable") is False for c in rev_col_info):
                conn.execute(text("ALTER TABLE reviews ALTER COLUMN food_item_id DROP NOT NULL"))
            for col_name, col_def in (
                ("category", "VARCHAR(32) NOT NULL DEFAULT 'food_quality'"),
                ("sentiment", "VARCHAR(16)"),
                ("sentiment_score", "DOUBLE PRECISION" if dialect == "postgresql" else "REAL"),
                ("is_anonymous", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ):
                if col_name not in rev_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE reviews ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE reviews ADD COLUMN {col_name} {col_def}"))

        if insp.has_table("stock_movements"):
            _ensure_indexes(
                conn,
                [
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_stock_movement_order_deduct ON stock_movements (inventory_item_id, reference_type, reference_id) WHERE reference_type = 'order' AND movement_type = 'order_deduct'",
                ],
            )

        if insp.has_table("notifications"):
            notif_cols = {c["name"] for c in insp.get_columns("notifications")}
            if "dedup_key" in notif_cols:
                dups = conn.execute(
                    text(
                        """
                        SELECT dedup_key FROM notifications
                        WHERE dedup_key IS NOT NULL
                        GROUP BY dedup_key HAVING COUNT(*) > 1
                        """
                    )
                ).fetchall()
                for (dkey,) in dups:
                    rows = conn.execute(
                        text("SELECT id FROM notifications WHERE dedup_key = :dk ORDER BY created_at DESC"),
                        {"dk": dkey},
                    ).fetchall()
                    for (dup_id,) in rows[1:]:
                        conn.execute(text("UPDATE notifications SET dedup_key = NULL WHERE id = :nid"), {"nid": dup_id})
                _ensure_indexes(
                    conn,
                    [
                        "CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedup_key ON notifications (dedup_key) WHERE dedup_key IS NOT NULL",
                    ],
                )


        # 7. Sync first-login password security columns on users (migration c3f4a5b6d7e8)
        if insp.has_table("users"):
            u_cols = {c["name"] for c in insp.get_columns("users")}
            bool_false = "FALSE" if dialect == "postgresql" else "0"
            for col_name, col_def in (
                ("must_change_password", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
                ("password_changed_at", ts_type),
                ("mfa_enabled", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
                ("mfa_required", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
                ("mfa_secret_encrypted", "TEXT"),
                ("mfa_pending_secret_encrypted", "TEXT"),
                ("mfa_recovery_codes_hashes", json_type),
                ("mfa_verified_at", ts_type),
            ):
                if col_name not in u_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE users ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}"))

        # 8. Sync portion stock and wallet/refund columns (migration a7b8c9d0e1f2)
        if insp.has_table("food_items"):
            fi_cols = {c["name"] for c in insp.get_columns("food_items")}
            if "available_portions" not in fi_cols:
                if dialect == "postgresql":
                    conn.execute(text("ALTER TABLE food_items ADD COLUMN IF NOT EXISTS available_portions INTEGER"))
                    conn.execute(
                        text(
                            """
                            DO $$
                            BEGIN
                                IF NOT EXISTS (
                                    SELECT 1 FROM pg_constraint WHERE conname = 'ck_food_items_available_portions_non_negative'
                                ) THEN
                                    ALTER TABLE food_items
                                    ADD CONSTRAINT ck_food_items_available_portions_non_negative
                                    CHECK (available_portions IS NULL OR available_portions >= 0);
                                END IF;
                            END $$;
                            """
                        )
                    )
                else:
                    conn.execute(text("ALTER TABLE food_items ADD COLUMN available_portions INTEGER"))
            if "reserved_quantity" not in fi_cols:
                if dialect == "postgresql":
                    conn.execute(
                        text("ALTER TABLE food_items ADD COLUMN IF NOT EXISTS reserved_quantity INTEGER NOT NULL DEFAULT 0")
                    )
                    conn.execute(
                        text(
                            """
                            DO $$
                            BEGIN
                                IF NOT EXISTS (
                                    SELECT 1 FROM pg_constraint WHERE conname = 'ck_food_items_reserved_nonneg'
                                ) THEN
                                    ALTER TABLE food_items
                                    ADD CONSTRAINT ck_food_items_reserved_nonneg
                                    CHECK (reserved_quantity >= 0);
                                END IF;
                                IF NOT EXISTS (
                                    SELECT 1 FROM pg_constraint WHERE conname = 'ck_food_items_reserved_le_portions'
                                ) THEN
                                    ALTER TABLE food_items
                                    ADD CONSTRAINT ck_food_items_reserved_le_portions
                                    CHECK (available_portions IS NULL OR reserved_quantity <= available_portions);
                                END IF;
                            END $$;
                            """
                        )
                    )
                else:
                    conn.execute(text("ALTER TABLE food_items ADD COLUMN reserved_quantity INTEGER NOT NULL DEFAULT 0"))
        if insp.has_table("orders"):
            o_cols = {c["name"] for c in insp.get_columns("orders")}
            bool_false = "FALSE" if dialect == "postgresql" else "0"
            for col_name, col_def in (
                ("failure_reason", "VARCHAR(255)"),
                ("portion_deducted", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
                ("wallet_amount_applied", "NUMERIC(12, 2) NOT NULL DEFAULT 0.00"),
                ("wallet_debit_reference", "VARCHAR(140)"),
            ):
                if col_name not in o_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE orders ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE orders ADD COLUMN {col_name} {col_def}"))
        if insp.has_table("wallet_transactions"):
            wt_cols = {c["name"] for c in insp.get_columns("wallet_transactions")}
            for col_name, col_def in (
                ("balance_before", "NUMERIC(12, 2)"),
                ("status", "VARCHAR(24) NOT NULL DEFAULT 'COMPLETED'"),
            ):
                if col_name not in wt_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE wallet_transactions ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE wallet_transactions ADD COLUMN {col_name} {col_def}"))
        if insp.has_table("refund_transactions"):
            rt_cols = {c["name"] for c in insp.get_columns("refund_transactions")}
            bool_false = "FALSE" if dialect == "postgresql" else "0"
            for col_name, col_def in (
                ("user_id", f"{uuid_type} REFERENCES users(id) ON DELETE SET NULL"),
                ("refund_method", "VARCHAR(32) NOT NULL DEFAULT 'razorpay'"),
                ("wallet_transaction_id", f"{uuid_type} REFERENCES wallet_transactions(id) ON DELETE SET NULL"),
                ("is_partial", f"BOOLEAN NOT NULL DEFAULT {bool_false}"),
            ):
                if col_name not in rt_cols:
                    if dialect == "postgresql":
                        conn.execute(text(f"ALTER TABLE refund_transactions ADD COLUMN IF NOT EXISTS {col_name} {col_def}"))
                    else:
                        conn.execute(text(f"ALTER TABLE refund_transactions ADD COLUMN {col_name} {col_def}"))
            if dialect == "postgresql":
                conn.execute(text("ALTER TABLE refund_transactions DROP CONSTRAINT IF EXISTS uq_refund_order_provider_payment"))
                conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_refund_tx_wallet_transaction_id ON refund_transactions (wallet_transaction_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_refund_tx_order_payment ON refund_transactions (order_id, original_provider_payment_id)"))
            else:
                conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_refund_tx_wallet_transaction_id ON refund_transactions (wallet_transaction_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_refund_tx_order_payment ON refund_transactions (order_id, original_provider_payment_id)"))
        if insp.has_table("wallet_topups"):
            wtup_cols = {c["name"] for c in insp.get_columns("wallet_topups")}
            if "provider_refund_id" not in wtup_cols:
                if dialect == "postgresql":
                    conn.execute(text("ALTER TABLE wallet_topups ADD COLUMN IF NOT EXISTS provider_refund_id VARCHAR(120)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_wallet_topups_provider_refund_id ON wallet_topups (provider_refund_id)"))
                else:
                    conn.execute(text("ALTER TABLE wallet_topups ADD COLUMN provider_refund_id VARCHAR(120)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_wallet_topups_provider_refund_id ON wallet_topups (provider_refund_id)"))


def ensure_default_college_owner_if_missing(target_engine: Engine) -> bool:
    """
    Idempotently create the initial College Owner account (`owner@collegebites.edu`)
    on deployments that already have the standard seeded campus admin account
    (`admin@collegebites.edu`) and zero existing COLLEGE_OWNER users.
    Never overwrites passwords or re-creates once any COLLEGE_OWNER account exists.
    """
    from datetime import datetime, timezone
    import uuid
    from app.core.security import hash_password

    insp = inspect(target_engine)
    if not (insp.has_table("users") and insp.has_table("roles") and insp.has_table("user_roles")):
        return False

    dialect = target_engine.dialect.name
    is_sqlite = dialect == "sqlite"

    def _new_id():
        u = uuid.uuid4()
        return u.hex if is_sqlite else u

    with target_engine.begin() as conn:
        if dialect == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(78451240)"))

        role_id = conn.execute(text("SELECT id FROM roles WHERE name = 'COLLEGE_OWNER'")).scalar()
        if not role_id:
            return False

        existing_owner_cnt = conn.execute(
            text("SELECT COUNT(*) FROM user_roles WHERE role_id = :rid"),
            {"rid": role_id},
        ).scalar() or 0
        if int(existing_owner_cnt) > 0:
            return False

        # Only provision alongside standard campus seeded accounts
        has_campus_admin = conn.execute(
            text("SELECT 1 FROM users WHERE email IN ('admin@collegebites.edu', 'superadmin@collegebites.edu') LIMIT 1")
        ).scalar()
        if not has_campus_admin:
            return False

        existing_email = conn.execute(
            text("SELECT id FROM users WHERE email = 'owner@collegebites.edu' LIMIT 1")
        ).scalar()
        now = datetime.now(timezone.utc)
        if existing_email:
            owner_user_id = existing_email
        else:
            owner_user_id = _new_id()
            phone_taken = conn.execute(
                text("SELECT 1 FROM users WHERE phone = '+919000000009' LIMIT 1")
            ).scalar()
            conn.execute(
                text(
                    """
                    INSERT INTO users (
                        id, email, phone, full_name, password_hash, user_kind,
                        is_active, is_verified, failed_login_attempts, created_at, updated_at
                    )
                    VALUES (
                        :id, 'owner@collegebites.edu', :phone, 'College Owner', :pw_hash, 'owner',
                        :is_true, :is_true, 0, :now, :now
                    )
                    """
                ),
                {
                    "id": owner_user_id,
                    "phone": None if phone_taken else "+919000000009",
                    "pw_hash": hash_password("Owner@12345"),
                    "is_true": 1 if is_sqlite else True,
                    "now": now,
                },
            )

        conn.execute(
            text(
                """
                INSERT INTO user_roles (id, user_id, role_id, canteen_id, created_at, updated_at)
                VALUES (:id, :uid, :rid, NULL, :now, :now)
                """
            ),
            {"id": _new_id(), "uid": owner_user_id, "rid": role_id, "now": now},
        )
        logger.info("Provisioned initial COLLEGE_OWNER account (owner@collegebites.edu).")
        return True


def ensure_production_schema(target_engine: Engine) -> bool:
    """
    Verify and synchronize missing migration tables/columns once per process.
    Returns True if schema updates were applied, False if already up to date.
    """
    insp = inspect(target_engine)
    updated = False
    if _schema_needs_sync(insp):
        has_alembic = insp.has_table("alembic_version")
        if has_alembic and not os.environ.get("PYTEST_CURRENT_TEST"):
            _try_alembic_upgrade(target_engine)
            insp_after = inspect(target_engine)
            if not _schema_needs_sync(insp_after):
                logger.info("Database schema synchronized via Alembic upgrade head.")
                updated = True

        if not updated:
            _apply_idempotent_ddl(target_engine)
            logger.info("Database schema synchronized via idempotent DDL guard.")
            updated = True

    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            ensure_default_college_owner_if_missing(target_engine)
        except Exception as exc:
            logger.warning("Initial College Owner check skipped: %s", exc)

    return updated
