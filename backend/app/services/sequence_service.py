"""Atomic daily auto-resetting sequential numbering for Order Numbers and Receipt Numbers (Asia/Kolkata)."""

from __future__ import annotations

import threading
import uuid
from datetime import date, datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app.core.time_utils import today_college
from app.models.order import Order
from app.models.payment import Receipt

BUSINESS_TIMEZONE = "Asia/Kolkata"
_BUSINESS_TZ = ZoneInfo(BUSINESS_TIMEZONE)
_SQLITE_SEQ_LOCK = threading.RLock()
# Tracks ONLY uncommitted in-flight SQLite reservations per engine/sequence_type/business_date so
# simultaneous SQLite threads never claim the same sequence before commit, while persisted DB rows
# remain the sole source of truth across restarts.
_SQLITE_UNCOMMITTED: dict[tuple[int, str, date], dict[int, int]] = {}


def get_business_date(at: Optional[datetime] = None) -> date:
    """Return the calendar business date in Asia/Kolkata (IST)."""
    if at is None:
        return today_college(BUSINESS_TIMEZONE)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(_BUSINESS_TZ).date()


def format_order_number(business_date: date, sequence: int) -> str:
    """Format an order identifier as CB-YYYYMMDD-NNNNN (zero-padded 5+ digits)."""
    return f"CB-{business_date.strftime('%Y%m%d')}-{sequence:05d}"


def format_receipt_number(business_date: date, sequence: int) -> str:
    """Format a receipt identifier as REC-YYYYMMDD-NNNNNN (zero-padded 6+ digits)."""
    return f"REC-{business_date.strftime('%Y%m%d')}-{sequence:06d}"


def format_daily_token_id(business_date: date, token_number: int) -> str:
    """Format a paid pickup token identifier as CB-YYYYMMDD-NNNN (0001..9999, expanding seamlessly to 10000+)."""
    if token_number < 1:
        raise ValueError("token_number must be >= 1")
    return f"CB-{business_date.strftime('%Y%m%d')}-{token_number:04d}"


def format_short_token(token_value: Optional[str]) -> str:
    """Return short display token without CB-YYYYMMDD- prefix (e.g. 'CB-20261230-0001' -> '0001', '10000' -> '10000')."""
    raw = (token_value or "").strip()
    if not raw:
        return ""
    if raw.upper().startswith("CB-") and raw.count("-") >= 2:
        parts = raw.split("-")
        if len(parts) == 3 and len(parts[1]) == 8 and parts[1].isdigit() and parts[2].isdigit():
            return f"{int(parts[2]):04d}"
    if raw.isdigit():
        return f"{int(raw):04d}"
    return raw


def _extract_trailing_int(identifier: Optional[str]) -> int:
    if not identifier or "-" not in identifier:
        return 0
    try:
        return int(identifier.rsplit("-", 1)[-1])
    except ValueError:
        return 0


def _baseline_order_seq(db: Session, business_date: date) -> int:
    max_col_seq = (
        db.scalar(
            select(func.coalesce(func.max(Order.daily_order_sequence), 0)).where(Order.business_date == business_date)
        )
        or 0
    )
    prefix = f"CB-{business_date.strftime('%Y%m%d')}-"
    max_str = db.scalar(select(func.max(Order.order_number)).where(Order.order_number.like(f"{prefix}%")))
    return max(int(max_col_seq), _extract_trailing_int(max_str))


def _baseline_receipt_seq(db: Session, business_date: date) -> int:
    max_col_seq = (
        db.scalar(
            select(func.coalesce(func.max(Receipt.daily_receipt_sequence), 0)).where(
                Receipt.business_date == business_date
            )
        )
        or 0
    )
    prefix = f"REC-{business_date.strftime('%Y%m%d')}-"
    max_str = db.scalar(select(func.max(Receipt.receipt_number)).where(Receipt.receipt_number.like(f"{prefix}%")))
    return max(int(max_col_seq), _extract_trailing_int(max_str))


def _baseline_for_type(db: Session, sequence_type: str, business_date: date) -> int:
    if sequence_type == "order":
        return _baseline_order_seq(db, business_date)
    if sequence_type == "receipt":
        return _baseline_receipt_seq(db, business_date)
    raise ValueError(f"Unsupported daily sequence_type: {sequence_type}")


def _release_sqlite_claim(session: Session, key: tuple[int, str, date]) -> None:
    sid = id(session)
    with _SQLITE_SEQ_LOCK:
        claims = _SQLITE_UNCOMMITTED.get(key)
        if not claims:
            return
        claims.pop(sid, None)
        if not claims:
            _SQLITE_UNCOMMITTED.pop(key, None)


def _next_daily_sequence(db: Session, sequence_type: str, business_date: date) -> int:
    """Atomically increment and return the persisted daily counter for (sequence_type, business_date)."""
    dialect = db.bind.dialect.name if db.bind else "sqlite"
    baseline = _baseline_for_type(db, sequence_type, business_date)
    now_utc = datetime.now(timezone.utc)

    if dialect == "postgresql":
        seq_val = db.execute(
            text(
                """
                INSERT INTO daily_sequence_counters (
                    id, sequence_type, business_date, last_sequence, created_at, updated_at
                )
                VALUES (:id, :sequence_type, :business_date, :init_seq, :now, :now)
                ON CONFLICT (sequence_type, business_date)
                DO UPDATE SET
                    last_sequence = GREATEST(daily_sequence_counters.last_sequence, :baseline) + 1,
                    updated_at = :now
                RETURNING last_sequence
                """
            ),
            {
                "id": uuid.uuid4(),
                "sequence_type": sequence_type,
                "business_date": business_date,
                "init_seq": baseline + 1,
                "baseline": baseline,
                "now": now_utc,
            },
        ).scalar_one()
        return int(seq_val)

    # SQLite / generic SQL: persist strictly in daily_sequence_counters via atomic ON CONFLICT upsert,
    # while coordinating concurrent uncommitted sessions within the same process.
    bind_key = id(db.get_bind())
    claim_key = (bind_key, sequence_type, business_date)
    with _SQLITE_SEQ_LOCK:
        existing_db_seq = (
            db.execute(
                text(
                    "SELECT last_sequence FROM daily_sequence_counters "
                    "WHERE sequence_type = :sequence_type AND business_date = :business_date"
                ),
                {"sequence_type": sequence_type, "business_date": business_date},
            ).scalar()
            or 0
        )
        claims = _SQLITE_UNCOMMITTED.setdefault(claim_key, {})
        in_flight_max = max(claims.values(), default=0)
        next_val = max(int(existing_db_seq), baseline, in_flight_max) + 1
        claims[id(db)] = next_val

        # Register cleanup hooks once per (session, claim_key)
        hooked: set[tuple[int, str, date]] = db.info.setdefault("_daily_seq_hooks", set())
        if claim_key not in hooked:
            hooked.add(claim_key)
            event.listen(db, "after_commit", lambda s, _k=claim_key: _release_sqlite_claim(s, _k))
            event.listen(db, "after_rollback", lambda s, _k=claim_key: _release_sqlite_claim(s, _k))

        db.execute(
            text(
                """
                INSERT INTO daily_sequence_counters (
                    id, sequence_type, business_date, last_sequence, created_at, updated_at
                )
                VALUES (:id, :sequence_type, :business_date, :next_val, :now, :now)
                ON CONFLICT (sequence_type, business_date)
                DO UPDATE SET
                    last_sequence = MAX(daily_sequence_counters.last_sequence, :next_val),
                    updated_at = :now
                """
            ),
            {
                "id": uuid.uuid4().hex,
                "sequence_type": sequence_type,
                "business_date": business_date,
                "next_val": next_val,
                "now": now_utc,
            },
        )
        return int(next_val)


def allocate_daily_order_number(
    db: Session,
    *,
    business_date: Optional[date] = None,
) -> tuple[date, int, str]:
    """Allocate a unique daily IST Order Number: (business_date, daily_order_sequence, 'CB-YYYYMMDD-NNNNN')."""
    bdate = business_date or get_business_date()
    for _ in range(50):
        seq = _next_daily_sequence(db, "order", bdate)
        candidate = format_order_number(bdate, seq)
        existing_id = db.scalar(
            select(Order.id).where(
                (Order.order_number == candidate)
                | ((Order.business_date == bdate) & (Order.daily_order_sequence == seq))
            )
        )
        if not existing_id:
            return bdate, seq, candidate
    raise RuntimeError(f"Unable to allocate unique daily order number for {bdate.isoformat()}")


def allocate_daily_receipt_number(
    db: Session,
    *,
    business_date: Optional[date] = None,
) -> tuple[date, int, str]:
    """Allocate an independent daily IST Receipt Number: (business_date, daily_receipt_sequence, 'REC-YYYYMMDD-NNNNNN')."""
    bdate = business_date or get_business_date()
    for _ in range(50):
        seq = _next_daily_sequence(db, "receipt", bdate)
        candidate = format_receipt_number(bdate, seq)
        existing_id = db.scalar(
            select(Receipt.id).where(
                (Receipt.receipt_number == candidate)
                | ((Receipt.business_date == bdate) & (Receipt.daily_receipt_sequence == seq))
            )
        )
        if not existing_id:
            return bdate, seq, candidate
    raise RuntimeError(f"Unable to allocate unique daily receipt number for {bdate.isoformat()}")


def _baseline_daily_token(db: Session, business_date: date) -> int:
    from app.models.payment import PickupToken

    max_ord_seq = (
        db.scalar(
            select(func.coalesce(func.max(Order.daily_token_number), 0)).where(
                Order.token_business_date == business_date
            )
        )
        or 0
    )
    max_pt_seq = (
        db.scalar(
            select(func.coalesce(func.max(PickupToken.sequence_number), 0)).where(
                PickupToken.service_date == business_date
            )
        )
        or 0
    )
    prefix = f"CB-{business_date.strftime('%Y%m%d')}-"
    # Order by string length DESC before lex DESC so '10000' always sorts above '9999' (safe to infinity).
    max_ord_tok = db.scalar(
        select(Order.token_id)
        .where(Order.token_id.like(f"{prefix}%"))
        .order_by(func.length(Order.token_id).desc(), Order.token_id.desc())
        .limit(1)
    )
    max_pt_tok = db.scalar(
        select(PickupToken.token_code)
        .where(PickupToken.token_code.like(f"{prefix}%"))
        .order_by(func.length(PickupToken.token_code).desc(), PickupToken.token_code.desc())
        .limit(1)
    )
    return max(
        int(max_ord_seq),
        int(max_pt_seq),
        _extract_trailing_int(max_ord_tok),
        _extract_trailing_int(max_pt_tok),
    )


def _next_daily_token_number(db: Session, business_date: date) -> int:
    """Atomically increment and return daily_token_counters.last_token_number for business_date (IST)."""
    dialect = db.bind.dialect.name if db.bind else "sqlite"
    baseline = _baseline_daily_token(db, business_date)
    now_utc = datetime.now(timezone.utc)

    if dialect == "postgresql":
        seq_val = db.execute(
            text(
                """
                INSERT INTO daily_token_counters (business_date, last_token_number, created_at, updated_at)
                VALUES (:business_date, :init_seq, :now, :now)
                ON CONFLICT (business_date)
                DO UPDATE SET
                    last_token_number = GREATEST(daily_token_counters.last_token_number, :baseline) + 1,
                    updated_at = :now
                RETURNING last_token_number
                """
            ),
            {
                "business_date": business_date,
                "init_seq": baseline + 1,
                "baseline": baseline,
                "now": now_utc,
            },
        ).scalar_one()
        return int(seq_val)

    bind_key = id(db.get_bind())
    claim_key = (bind_key, "daily_token", business_date)
    with _SQLITE_SEQ_LOCK:
        existing_db_seq = (
            db.execute(
                text(
                    "SELECT last_token_number FROM daily_token_counters "
                    "WHERE business_date = :business_date"
                ),
                {"business_date": business_date},
            ).scalar()
            or 0
        )
        claims = _SQLITE_UNCOMMITTED.setdefault(claim_key, {})
        in_flight_max = max(claims.values(), default=0)
        next_val = max(int(existing_db_seq), baseline, in_flight_max) + 1
        claims[id(db)] = next_val

        hooked: set[tuple[int, str, date]] = db.info.setdefault("_daily_seq_hooks", set())
        if claim_key not in hooked:
            hooked.add(claim_key)
            event.listen(db, "after_commit", lambda s, _k=claim_key: _release_sqlite_claim(s, _k))
            event.listen(db, "after_rollback", lambda s, _k=claim_key: _release_sqlite_claim(s, _k))

        db.execute(
            text(
                """
                INSERT INTO daily_token_counters (business_date, last_token_number, created_at, updated_at)
                VALUES (:business_date, :next_val, :now, :now)
                ON CONFLICT (business_date)
                DO UPDATE SET
                    last_token_number = MAX(daily_token_counters.last_token_number, :next_val),
                    updated_at = :now
                """
            ),
            {
                "business_date": business_date,
                "next_val": next_val,
                "now": now_utc,
            },
        )
        return int(next_val)


def allocate_daily_token(
    db: Session,
    *,
    paid_at: Optional[datetime] = None,
    business_date: Optional[date] = None,
) -> tuple[date, int, str]:
    """Allocate a unique daily IST pickup token: (business_date, daily_token_number, 'CB-YYYYMMDD-NNNN') from 0001 to infinity, resetting every 24h at midnight IST."""
    from app.models.payment import PickupToken

    bdate = business_date or get_business_date(paid_at)
    for _ in range(50):
        seq = _next_daily_token_number(db, bdate)
        candidate = format_daily_token_id(bdate, seq)
        ord_hit = db.scalar(
            select(Order.id).where(
                (Order.token_id == candidate)
                | ((Order.token_business_date == bdate) & (Order.daily_token_number == seq))
            )
        )
        pt_hit = db.scalar(
            select(PickupToken.id).where(
                (PickupToken.service_date == bdate) & (PickupToken.token_code == candidate)
            )
        )
        if not ord_hit and not pt_hit:
            return bdate, seq, candidate
    raise RuntimeError(f"Unable to allocate unique daily pickup token for {bdate.isoformat()}")
