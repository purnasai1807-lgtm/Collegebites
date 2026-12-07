from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import generate_signed_kitchen_qr_token, generate_signed_qr_token
from app.core.time_utils import today_college
from app.models.college import Canteen
from app.models.order import Order, OrderStatusHistory
from app.models.payment import OrderQRCode, OrderTokenSequence, PickupToken
from app.models.promotion import LoyaltyAccount, LoyaltyTransaction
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
    Atomically generate a unique human-readable pickup token and signed QR authorization
    ONLY after backend payment verification has succeeded.
    Prevents duplicate tokens on retries or duplicate webhook deliveries.
    """
    existing_token = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
    existing_qr = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
    paid_anchor = _as_utc(order.confirmed_at) or datetime.now(timezone.utc)
    base_valid_until = _as_utc(order.prep_deadline_at) or (paid_anchor + timedelta(minutes=QR_VALIDITY_MINUTES))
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

    canteen = db.get(Canteen, order.canteen_id)
    prefix = (canteen.token_prefix if canteen and canteen.token_prefix else "A").upper()
    service_day = today_college()

    from sqlalchemy import func
    from sqlalchemy.exc import IntegrityError

    # Carry forward highest sequence used for this canteen+prefix across days so tokens
    # do not reset to A001/A002 on every calendar rollover or collide with uncollected active tickets.
    max_seq_ever = db.scalar(
        select(func.coalesce(func.max(OrderTokenSequence.last_sequence), 0)).where(
            OrderTokenSequence.canteen_id == order.canteen_id,
            OrderTokenSequence.prefix == prefix,
        )
    ) or 0
    max_tok_ever = db.scalar(
        select(func.coalesce(func.max(PickupToken.sequence_number), 0)).where(
            PickupToken.canteen_id == order.canteen_id,
            PickupToken.token_code.like(f"{prefix}%"),
        )
    ) or 0
    baseline_seq = max(int(max_seq_ever), int(max_tok_ever))

    if db.bind and db.bind.dialect.name == "postgresql":
        db.execute(
            pg_insert(OrderTokenSequence)
            .values(canteen_id=order.canteen_id, service_date=service_day, prefix=prefix, last_sequence=baseline_seq)
            .on_conflict_do_nothing(constraint="uq_token_seq_canteen_date_prefix")
        )

    seq_row = db.scalar(
        select(OrderTokenSequence)
        .where(
            OrderTokenSequence.canteen_id == order.canteen_id,
            OrderTokenSequence.service_date == service_day,
            OrderTokenSequence.prefix == prefix,
        )
        .with_for_update()
    )
    if not seq_row:
        try:
            with db.begin_nested():
                seq_row = OrderTokenSequence(
                    canteen_id=order.canteen_id,
                    service_date=service_day,
                    prefix=prefix,
                    last_sequence=baseline_seq,
                )
                db.add(seq_row)
                db.flush()
        except Exception:
            seq_row = db.scalar(
                select(OrderTokenSequence)
                .where(
                    OrderTokenSequence.canteen_id == order.canteen_id,
                    OrderTokenSequence.service_date == service_day,
                    OrderTokenSequence.prefix == prefix,
                )
                .with_for_update()
            )
            if not seq_row:
                raise

    if seq_row.last_sequence < baseline_seq:
        seq_row.last_sequence = baseline_seq

    pickup_token = existing_token
    if not pickup_token:
        for attempt in range(6):
            seq_row.last_sequence += 1
            seq_num = seq_row.last_sequence
            token_code = f"{prefix}{seq_num:03d}"

            while db.scalar(
                select(PickupToken.id).where(
                    PickupToken.canteen_id == order.canteen_id,
                    PickupToken.service_date == service_day,
                    PickupToken.token_code == token_code,
                )
            ) or db.scalar(
                select(PickupToken.id)
                .join(Order, Order.id == PickupToken.order_id)
                .where(
                    PickupToken.canteen_id == order.canteen_id,
                    PickupToken.token_code == token_code,
                    Order.status.in_(("PLACED", "ACCEPTED", "PREPARING", "READY")),
                )
            ):
                seq_row.last_sequence += 1
                seq_num = seq_row.last_sequence
                token_code = f"{prefix}{seq_num:03d}"

            try:
                with db.begin_nested():
                    candidate = PickupToken(
                        order_id=order.id,
                        canteen_id=order.canteen_id,
                        counter_id=order.counter_id,
                        service_date=service_day,
                        token_code=token_code,
                        sequence_number=seq_num,
                        status="ACTIVE",
                    )
                    db.add(candidate)
                    db.flush()
                    pickup_token = candidate
                    break
            except IntegrityError:
                already = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
                if already:
                    pickup_token = already
                    break
                max_seq = db.scalar(
                    select(func.coalesce(func.max(PickupToken.sequence_number), 0)).where(
                        PickupToken.canteen_id == order.canteen_id,
                        PickupToken.service_date == service_day,
                    )
                ) or 0
                seq_row.last_sequence = max(seq_row.last_sequence, int(max_seq))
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
