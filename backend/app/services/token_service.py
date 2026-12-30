from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import generate_signed_kitchen_qr_token, generate_signed_qr_token
from app.core.time_utils import today_college
from app.models.college import Canteen
from app.models.order import Order, OrderStatusHistory
from app.models.payment import DailyTokenCounter, OrderQRCode, OrderTokenSequence, PickupToken
from app.models.promotion import LoyaltyAccount, LoyaltyTransaction
from app.services import sequence_service
from app.services.audit_service import record_audit_log

QR_VALIDITY_MINUTES = 30
MIN_POST_READY_PICKUP_MINUTES = 15


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def extract_raw_cbqr_token(qr_row: Optional[OrderQRCode]) -> Optional[str]:
    """Return the signed CBQR.<raw>.<hmac> token without URL wrapper, or None."""
    if not qr_row:
        return None
    for candidate in (qr_row.verification_path or "", qr_row.qr_payload_encoded or ""):
        if "#token=" in candidate:
            tok = candidate.split("#token=", 1)[1].split("&", 1)[0].strip()
            if tok:
                return tok
        if candidate.strip().startswith("CBQR."):
            return candidate.strip()
    return None


def compute_effective_qr_expiry(order: Order, qr_row: Optional[OrderQRCode]) -> Optional[datetime]:
    """
    Compute authoritative server-side QR expiration timestamp.
    Starts at 30 minutes from server-recorded payment confirmation (`valid_until` / `prep_deadline_at`),
    and incorporates any authorized kitchen-delay or staff counter extension (`extended_until`).
    """
    if not qr_row:
        return None
    paid_anchor = _as_utc(order.confirmed_at) or _as_utc(qr_row.issued_at) or _as_utc(qr_row.created_at)
    default_window = (paid_anchor + timedelta(minutes=QR_VALIDITY_MINUTES)) if paid_anchor else None
    base_exp = (
        _as_utc(qr_row.expires_at)
        or _as_utc(qr_row.valid_until)
        or _as_utc(order.prep_deadline_at)
        or default_window
    )
    ext_exp = _as_utc(qr_row.extended_until)
    if ext_exp and (base_exp is None or ext_exp > base_exp):
        return ext_exp
    return base_exp


def is_pickup_qr_expired(
    order: Order,
    qr_row: Optional[OrderQRCode],
    *,
    now: Optional[datetime] = None,
) -> bool:
    """
    Evaluate whether a customer Pickup QR has passed its validity window.
    Kitchen delays NEVER invalidate a customer's QR while the order is still in kitchen
    preparation (`PLACED`, `ACCEPTED`, `PREPARING`). Once `READY`, the QR is valid until
    `compute_effective_qr_expiry(order, qr_row)` (which includes automatic kitchen-delay
    grace or staff-authorized extensions).
    """
    if not qr_row:
        return False
    if order.status in ("PLACED", "ACCEPTED", "PREPARING", "PAYMENT_CONFIRMED"):
        return False
    if order.status in ("COMPLETED", "CANCELLED", "REJECTED"):
        return False
    cur = _as_utc(now) or datetime.now(timezone.utc)
    eff_exp = compute_effective_qr_expiry(order, qr_row)
    if eff_exp is None:
        return False
    return eff_exp <= cur


def record_kitchen_delay_qr_extension(
    db: Session,
    order: Order,
    *,
    additional_minutes: int,
    reason: str,
    actor_user_id: Optional[UUID] = None,
) -> Optional[OrderQRCode]:
    """Automatically extend pickup QR validity with an audited reason when kitchen reports a delay."""
    qr_row = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id).with_for_update())
    if not qr_row:
        return None
    now = datetime.now(timezone.utc)
    cur_eff = compute_effective_qr_expiry(order, qr_row) or (now + timedelta(minutes=QR_VALIDITY_MINUTES))
    est_pickup = _as_utc(order.estimated_pickup_at)
    candidate_1 = max(cur_eff, now) + timedelta(minutes=max(1, int(additional_minutes)))
    candidate_2 = (est_pickup + timedelta(minutes=MIN_POST_READY_PICKUP_MINUTES)) if est_pickup else candidate_1
    new_until = max(candidate_1, candidate_2)
    qr_row.extended_until = new_until
    if qr_row.expires_at is not None:
        qr_row.expires_at = new_until
    qr_row.extension_reason = f"Kitchen delay (+{additional_minutes}m): {reason}"[:255]
    qr_row.extended_by_user_id = actor_user_id
    qr_row.extension_count = int(qr_row.extension_count or 0) + 1
    return qr_row


def sync_qr_validity_on_order_ready(
    db: Session,
    order: Order,
    *,
    actor_user_id: Optional[UUID] = None,
    now: Optional[datetime] = None,
) -> Optional[OrderQRCode]:
    """
    Stamp authoritative `expires_at` on `OrderQRCode` when the order becomes READY.
    If kitchen preparation exceeded target (`order.is_delayed` / `delayed_minutes > 0`) or
    consumed more than 15 minutes of the 30-minute window, automatically grant and audit
    a kitchen-delay pickup extension so a legitimate customer is never silently rejected.
    """
    qr_row = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id).with_for_update())
    if not qr_row:
        return None
    ready_ts = _as_utc(now) or _as_utc(order.ready_at) or datetime.now(timezone.utc)
    paid_anchor = _as_utc(order.confirmed_at) or _as_utc(qr_row.issued_at) or _as_utc(order.created_at) or ready_ts
    base_valid = _as_utc(qr_row.valid_until) or _as_utc(order.prep_deadline_at) or (
        paid_anchor + timedelta(minutes=QR_VALIDITY_MINUTES)
    )
    if qr_row.issued_at is None:
        qr_row.issued_at = paid_anchor
    if qr_row.valid_until is None:
        qr_row.valid_until = base_valid

    remaining_on_base = (base_valid - ready_ts).total_seconds()
    kitchen_took_long = (
        bool(order.is_delayed)
        or int(order.delayed_minutes or 0) > 0
        or remaining_on_base < (MIN_POST_READY_PICKUP_MINUTES * 60)
    )
    if kitchen_took_long:
        grace_until = max(
            base_valid,
            _as_utc(qr_row.extended_until) or ready_ts,
            ready_ts + timedelta(minutes=QR_VALIDITY_MINUTES),
        )
        prev_ext = _as_utc(qr_row.extended_until)
        if prev_ext is None or grace_until > prev_ext:
            qr_row.extended_until = grace_until
            reason_txt = (
                f"Kitchen delay ({order.delay_reason})"
                if order.delay_reason
                else "Kitchen preparation delay — pickup QR validity auto-extended 30m from READY"
            )
            qr_row.extension_reason = reason_txt[:255]
            qr_row.extended_by_user_id = actor_user_id
            qr_row.extension_count = int(qr_row.extension_count or 0) + 1
            db.add(
                OrderStatusHistory(
                    order_id=order.id,
                    from_status="READY",
                    to_status="READY",
                    changed_by_user_id=actor_user_id,
                    reason=qr_row.extension_reason,
                    metadata_json={
                        "event": "qr_kitchen_delay_extended",
                        "extended_until": grace_until.isoformat(),
                    },
                )
            )
            record_audit_log(
                db,
                action="order_qr.kitchen_delay_extended",
                entity_type="order",
                entity_id=order.order_number,
                actor_user_id=actor_user_id,
                details={
                    "extended_until": grace_until.isoformat(),
                    "reason": qr_row.extension_reason,
                    "was_delayed": bool(order.is_delayed),
                    "delayed_minutes": int(order.delayed_minutes or 0),
                },
            )
        qr_row.expires_at = _as_utc(qr_row.extended_until) or grace_until
    else:
        ext_exp = _as_utc(qr_row.extended_until)
        qr_row.expires_at = ext_exp if (ext_exp and ext_exp > base_valid) else base_valid
    return qr_row


def generate_token_and_qr_for_confirmed_order(db: Session, order: Order) -> tuple[PickupToken, OrderQRCode]:
    """
    Atomically generate a unique daily IST pickup token (CB-YYYYMMDD-NNNN, 0001..∞, resetting every 24h at midnight IST) and signed QR authorization
    ONLY after backend payment verification has succeeded.
    Prevents duplicate tokens on retries or duplicate webhook deliveries.
    """
    if order.payment_status != "CONFIRMED":
        raise HTTPException(
            status_code=409,
            detail="Pickup token can only be generated after backend payment verification",
        )

    existing_token = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
    existing_qr = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
    paid_anchor = _as_utc(order.paid_at) or _as_utc(order.confirmed_at) or datetime.now(timezone.utc)
    if order.paid_at is None:
        order.paid_at = paid_anchor
    base_valid_until = _as_utc(order.prep_deadline_at) or (paid_anchor + timedelta(minutes=QR_VALIDITY_MINUTES))
    if existing_token:
        if not order.token_id:
            order.token_id = existing_token.token_code
        if order.daily_token_number is None:
            order.daily_token_number = existing_token.sequence_number
        if order.token_business_date is None:
            order.token_business_date = existing_token.service_date
    if existing_token and existing_qr:
        changed_existing = False
        if not existing_qr.kitchen_qr_token_hash:
            k_raw, k_hash = generate_signed_kitchen_qr_token()
            existing_qr.kitchen_qr_token_hash = k_hash
            existing_qr.kitchen_qr_payload_encoded = k_raw
            changed_existing = True
        if existing_qr.issued_at is None:
            existing_qr.issued_at = paid_anchor
            changed_existing = True
        if existing_qr.valid_until is None:
            existing_qr.valid_until = base_valid_until
            changed_existing = True
        if changed_existing:
            db.flush()
        return existing_token, existing_qr

    from sqlalchemy.exc import IntegrityError

    pickup_token = existing_token
    if not pickup_token:
        for attempt in range(6):
            token_bdate, seq_num, token_code = sequence_service.allocate_daily_token(
                db, paid_at=paid_anchor
            )
            try:
                with db.begin_nested():
                    candidate = PickupToken(
                        order_id=order.id,
                        canteen_id=order.canteen_id,
                        counter_id=order.counter_id,
                        service_date=token_bdate,
                        token_code=token_code,
                        sequence_number=seq_num,
                        status="ACTIVE",
                    )
                    db.add(candidate)
                    order.token_business_date = token_bdate
                    order.daily_token_number = seq_num
                    order.token_id = token_code
                    db.flush()
                    pickup_token = candidate
                    break
            except IntegrityError:
                already = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
                if already:
                    pickup_token = already
                    order.token_business_date = already.service_date
                    order.daily_token_number = already.sequence_number
                    order.token_id = already.token_code
                    break
                if attempt == 5:
                    raise
    assert pickup_token is not None

    if not existing_qr:
        raw_qr_token, token_hash = generate_signed_qr_token()
        kitchen_qr_raw, kitchen_qr_hash = generate_signed_kitchen_qr_token()
        verification_path = f"/pickup/verify#token={raw_qr_token}"
        frontend_base = settings.public_frontend_url.rstrip("/")
        qr_url = f"{frontend_base}{verification_path}"
        try:
            with db.begin_nested():
                qr_row = OrderQRCode(
                    order_id=order.id,
                    pickup_token_id=pickup_token.id,
                    token_hash=token_hash,
                    verification_path=verification_path,
                    qr_payload_encoded=qr_url,
                    kitchen_qr_token_hash=kitchen_qr_hash,
                    kitchen_qr_payload_encoded=kitchen_qr_raw,
                    issued_at=paid_anchor,
                    valid_until=base_valid_until,
                    expires_at=None,
                )
                db.add(qr_row)
                db.flush()
        except IntegrityError:
            qr_row = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
            if not qr_row:
                raise
    else:
        qr_row = existing_qr
        if not qr_row.kitchen_qr_token_hash:
            k_raw, k_hash = generate_signed_kitchen_qr_token()
            qr_row.kitchen_qr_token_hash = k_hash
            qr_row.kitchen_qr_payload_encoded = k_raw
        if qr_row.issued_at is None:
            qr_row.issued_at = paid_anchor
        if qr_row.valid_until is None:
            qr_row.valid_until = base_valid_until
        db.flush()

    # Award loyalty points once if registered customer
    if order.customer_id and order.total_amount >= Decimal("20.00"):
        already_earned = db.scalar(
            select(LoyaltyTransaction.id).where(
                LoyaltyTransaction.order_id == order.id, LoyaltyTransaction.transaction_type == "earn"
            )
        )
        if not already_earned:
            acct = db.scalar(
                select(LoyaltyAccount).where(LoyaltyAccount.user_id == order.customer_id).with_for_update()
            )
            if acct:
                pts = int(order.total_amount // Decimal("20"))
                if pts > 0:
                    acct.points_balance += pts
                    acct.lifetime_points += pts
                    if acct.lifetime_points >= 1000:
                        acct.tier_level = "PLATINUM"
                    elif acct.lifetime_points >= 500:
                        acct.tier_level = "GOLD"
                    elif acct.lifetime_points >= 200:
                        acct.tier_level = "SILVER"
                    db.add(
                        LoyaltyTransaction(
                            loyalty_account_id=acct.id,
                            order_id=order.id,
                            points_delta=pts,
                            transaction_type="earn",
                            description=f"Earned from order {order.order_number}",
                        )
                    )

    return pickup_token, qr_row


def get_daily_token_summary(
    db: Session,
    *,
    business_date: Optional[date] = None,
    canteen_id: Optional[UUID] = None,
    status_filter: Optional[str] = None,
    search_q: Optional[str] = None,
    limit: int = 200,
) -> dict:
    """Return daily IST token counters, status breakdown, and token rows for Staff/Admin dashboards."""
    bdate = business_date or sequence_service.get_business_date()
    counter_row = db.get(DailyTokenCounter, bdate)
    counter_last = int(counter_row.last_token_number) if counter_row else 0

    base_stmt = (
        select(PickupToken, Order)
        .join(Order, Order.id == PickupToken.order_id)
        .where(
            or_(
                Order.token_business_date == bdate,
                PickupToken.service_date == bdate,
            )
        )
    )
    if canteen_id is not None:
        base_stmt = base_stmt.where(Order.canteen_id == canteen_id)

    all_rows = db.execute(
        base_stmt.order_by(PickupToken.sequence_number.desc(), PickupToken.created_at.desc())
    ).all()

    received_count = 0
    preparing_count = 0
    ready_count = 0
    collected_count = 0
    cancelled_or_refunded_count = 0
    highest_seq = counter_last
    current_token_id: Optional[str] = None
    filtered_tokens: list[dict] = []
    q_norm = (search_q or "").strip().lower()
    st_norm = (status_filter or "").strip().upper()

    for tok, ord_row in all_rows:
        seq_val = int(ord_row.daily_token_number or tok.sequence_number or 0)
        tok_id = ord_row.token_id or tok.token_code
        if seq_val >= highest_seq:
            highest_seq = seq_val
            if current_token_id is None:
                current_token_id = tok_id

        st = (ord_row.status or "").upper()
        if st in ("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED"):
            received_count += 1
        elif st == "PREPARING":
            preparing_count += 1
        elif st == "READY":
            ready_count += 1
        elif st == "COMPLETED":
            collected_count += 1
        elif st in ("CANCELLED", "REJECTED", "REFUNDED"):
            cancelled_or_refunded_count += 1

        if st_norm:
            if st_norm == "RECEIVED" and st not in ("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED"):
                continue
            if st_norm == "COLLECTED" and st != "COMPLETED":
                continue
            if st_norm not in ("RECEIVED", "COLLECTED") and st != st_norm:
                continue

        if q_norm:
            haystack = " ".join(
                filter(
                    None,
                    [
                        tok_id.lower(),
                        (ord_row.order_number or "").lower(),
                        str(ord_row.id).lower(),
                        (ord_row.guest_name or "").lower(),
                    ],
                )
            )
            if q_norm not in haystack:
                continue

        if len(filtered_tokens) < max(1, min(500, limit)):
            filtered_tokens.append(
                {
                    "order_id": str(ord_row.id),
                    "order_number": ord_row.order_number,
                    "token_id": tok_id,
                    "daily_token_number": seq_val,
                    "business_date": bdate.isoformat(),
                    "token_status": tok.status,
                    "order_status": ord_row.status,
                    "payment_status": "PAID" if ord_row.payment_status == "CONFIRMED" else ord_row.payment_status,
                    "total_amount": f"{Decimal(str(ord_row.total_amount)):.2f}",
                    "paid_at": (ord_row.paid_at or ord_row.confirmed_at).isoformat()
                    if (ord_row.paid_at or ord_row.confirmed_at)
                    else None,
                    "created_at": ord_row.created_at.isoformat() if ord_row.created_at else None,
                    "canteen_id": str(ord_row.canteen_id),
                    "counter_id": str(ord_row.counter_id) if ord_row.counter_id else None,
                }
            )

    if current_token_id is None and counter_last > 0:
        current_token_id = sequence_service.format_daily_token_id(bdate, counter_last)

    total_paid_orders = len(all_rows)
    return {
        "business_date": bdate.isoformat(),
        "timezone": sequence_service.BUSINESS_TIMEZONE,
        "total_generated_tokens": max(counter_last, total_paid_orders),
        "highest_token_number": highest_seq,
        "current_token_id": current_token_id,
        "total_paid_orders": total_paid_orders,
        "received_count": received_count,
        "preparing_count": preparing_count,
        "ready_count": ready_count,
        "collected_count": collected_count,
        "cancelled_or_refunded_count": cancelled_or_refunded_count,
        "tokens": filtered_tokens,
    }


def get_daily_token_history(
    db: Session,
    *,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    canteen_id: Optional[UUID] = None,
    limit: int = 90,
) -> dict:
    """Return read-only date-wise daily token statistics for administrators."""
    today_bdate = sequence_service.get_business_date()
    s_date = start_date or (today_bdate - timedelta(days=30))
    e_date = end_date or today_bdate

    counter_rows = db.scalars(
        select(DailyTokenCounter)
        .where(
            DailyTokenCounter.business_date >= s_date,
            DailyTokenCounter.business_date <= e_date,
        )
        .order_by(DailyTokenCounter.business_date.desc())
    ).all()
    counters_by_date = {r.business_date: int(r.last_token_number) for r in counter_rows}

    tok_stmt = (
        select(PickupToken.service_date, Order.token_business_date, Order.daily_token_number, PickupToken.sequence_number, Order.status, Order.total_amount)
        .join(Order, Order.id == PickupToken.order_id)
        .where(
            or_(
                (Order.token_business_date >= s_date) & (Order.token_business_date <= e_date),
                (PickupToken.service_date >= s_date) & (PickupToken.service_date <= e_date),
            )
        )
    )
    if canteen_id is not None:
        tok_stmt = tok_stmt.where(Order.canteen_id == canteen_id)

    agg: dict[date, dict] = {}
    for bdate, last_num in counters_by_date.items():
        agg[bdate] = {
            "business_date": bdate.isoformat(),
            "last_token_number": last_num,
            "highest_token_id": sequence_service.format_daily_token_id(bdate, last_num) if last_num > 0 else None,
            "total_paid_orders": 0,
            "collected_orders": 0,
            "cancelled_or_refunded_orders": 0,
            "total_revenue": Decimal("0.00"),
        }

    for svc_date, ord_bdate, ord_seq, pt_seq, st_raw, amt in db.execute(tok_stmt).all():
        bdate = ord_bdate or svc_date
        if not bdate:
            continue
        bucket = agg.setdefault(
            bdate,
            {
                "business_date": bdate.isoformat(),
                "last_token_number": 0,
                "highest_token_id": None,
                "total_paid_orders": 0,
                "collected_orders": 0,
                "cancelled_or_refunded_orders": 0,
                "total_revenue": Decimal("0.00"),
            },
        )
        seq_val = int(ord_seq or pt_seq or 0)
        if seq_val > bucket["last_token_number"]:
            bucket["last_token_number"] = seq_val
            bucket["highest_token_id"] = sequence_service.format_daily_token_id(bdate, seq_val)
        bucket["total_paid_orders"] += 1
        st = (st_raw or "").upper()
        if st == "COMPLETED":
            bucket["collected_orders"] += 1
        elif st in ("CANCELLED", "REJECTED", "REFUNDED"):
            bucket["cancelled_or_refunded_orders"] += 1
        else:
            bucket["total_revenue"] += Decimal(str(amt or 0))
        if st == "COMPLETED":
            bucket["total_revenue"] += Decimal(str(amt or 0))

    items = []
    for bdate in sorted(agg.keys(), reverse=True)[: max(1, min(365, limit))]:
        row = agg[bdate]
        items.append({**row, "total_revenue": f"{row['total_revenue']:.2f}"})

    return {
        "timezone": sequence_service.BUSINESS_TIMEZONE,
        "start_date": s_date.isoformat(),
        "end_date": e_date.isoformat(),
        "days": items,
    }
