from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.integrations.razorpay_client import razorpay_gateway
from app.models.wallet import Wallet, WalletTopup, WalletTransaction
from app.services.audit_service import record_audit_log


def _q2(val: Decimal | int | str) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"))


def get_or_create_wallet(db: Session, user_id: UUID, *, for_update: bool = False) -> Wallet:
    """Fetch a user's wallet (optionally row-locked), creating it safely under concurrent requests."""
    stmt = select(Wallet).where(Wallet.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    wallet = db.scalar(stmt)
    if wallet:
        return wallet

    try:
        with db.begin_nested():
            wallet = Wallet(user_id=user_id, balance=Decimal("0.00"), currency="INR")
            db.add(wallet)
            db.flush()
    except IntegrityError:
        pass

    stmt = select(Wallet).where(Wallet.user_id == user_id)
    if for_update:
        stmt = stmt.with_for_update()
    wallet = db.scalar(stmt)
    if not wallet:
        raise HTTPException(status_code=500, detail="Unable to initialize wallet")
    return wallet


def credit_wallet(
    db: Session,
    *,
    user_id: UUID,
    amount: Decimal,
    entry_type: str,
    reference: str,
    order_id: Optional[UUID] = None,
    payment_id: Optional[UUID] = None,
    description: Optional[str] = None,
    metadata_json: Optional[dict[str, Any]] = None,
) -> tuple[Wallet, WalletTransaction, bool]:
    """
    Atomically credit a user's wallet inside the caller's transaction.
    Returns (wallet, transaction, created_new). Idempotent on `reference`.
    """
    amt = _q2(amount)
    if amt <= Decimal("0.00"):
        raise HTTPException(status_code=400, detail="Wallet credit amount must be positive")
    if entry_type not in ("topup", "refund"):
        raise HTTPException(status_code=400, detail=f"Invalid credit entry type: {entry_type}")

    clean_ref = reference.strip()
    if not clean_ref:
        raise HTTPException(status_code=400, detail="Unique ledger reference is required")

    wallet = get_or_create_wallet(db, user_id, for_update=True)

    existing_tx = db.scalar(select(WalletTransaction).where(WalletTransaction.reference == clean_ref))
    if existing_tx:
        return wallet, existing_tx, False

    # Atomic relative UPDATE prevents lost credits under concurrent top-ups/refunds
    upd = db.execute(
        update(Wallet)
        .where(Wallet.id == wallet.id)
        .values(balance=Wallet.balance + amt)
    )
    if int(upd.rowcount or 0) != 1:
        raise HTTPException(status_code=500, detail="Unable to credit wallet atomically")
    db.refresh(wallet)
    new_balance = _q2(wallet.balance)
    balance_before = _q2(new_balance - amt)
    tx = WalletTransaction(
        wallet_id=wallet.id,
        user_id=user_id,
        entry_type=entry_type,
        direction="credit",
        amount=amt,
        balance_before=balance_before,
        balance_after=new_balance,
        status="COMPLETED",
        reference=clean_ref,
        order_id=order_id,
        payment_id=payment_id,
        description=(description or f"Wallet {entry_type}")[:255],
        metadata_json=metadata_json or {},
    )
    db.add(tx)
    db.flush()
    return wallet, tx, True


def debit_wallet(
    db: Session,
    *,
    user_id: UUID,
    amount: Decimal,
    entry_type: str,
    reference: str,
    order_id: Optional[UUID] = None,
    payment_id: Optional[UUID] = None,
    description: Optional[str] = None,
    metadata_json: Optional[dict[str, Any]] = None,
) -> tuple[Wallet, WalletTransaction, bool]:
    """
    Atomically debit a user's wallet inside the caller's transaction.
    Guarantees the balance can never go negative, even under simultaneous requests.
    Returns (wallet, transaction, created_new). Idempotent on `reference`.
    """
    amt = _q2(amount)
    if amt <= Decimal("0.00"):
        raise HTTPException(status_code=400, detail="Wallet debit amount must be positive")
    if entry_type not in ("purchase", "refund"):
        raise HTTPException(status_code=400, detail="Wallet can only be debited for order purchases or source refunds")

    clean_ref = reference.strip()
    if not clean_ref:
        raise HTTPException(status_code=400, detail="Unique ledger reference is required")

    wallet = get_or_create_wallet(db, user_id, for_update=True)

    existing_tx = db.scalar(select(WalletTransaction).where(WalletTransaction.reference == clean_ref))
    if existing_tx:
        return wallet, existing_tx, False

    balance_before = _q2(wallet.balance)
    if balance_before < amt:
        raise HTTPException(
            status_code=400,
            detail=f"Insufficient wallet balance (available: ₹{balance_before:.2f}, required: ₹{amt:.2f})",
        )

    # Atomic conditional UPDATE prevents concurrent double-spend across both PostgreSQL and SQLite
    # (in addition to row-level SELECT ... FOR UPDATE locking on PostgreSQL).
    upd = db.execute(
        update(Wallet)
        .where(Wallet.id == wallet.id, Wallet.balance >= amt)
        .values(balance=Wallet.balance - amt)
    )
    if int(upd.rowcount or 0) != 1:
        db.refresh(wallet)
        raise HTTPException(
            status_code=400,
            detail=f"Insufficient wallet balance (available: ₹{wallet.balance:.2f}, required: ₹{amt:.2f})",
        )
    db.refresh(wallet)
    new_balance = _q2(wallet.balance)
    balance_before = _q2(new_balance + amt)
    tx = WalletTransaction(
        wallet_id=wallet.id,
        user_id=user_id,
        entry_type=entry_type,
        direction="debit",
        amount=amt,
        balance_before=balance_before,
        balance_after=new_balance,
        status="COMPLETED",
        reference=clean_ref,
        order_id=order_id,
        payment_id=payment_id,
        description=(description or "Order purchase")[:255],
        metadata_json=metadata_json or {},
    )
    db.add(tx)
    db.flush()
    return wallet, tx, True


def list_wallet_transactions(
    db: Session,
    *,
    user_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> list[WalletTransaction]:
    return list(
        db.scalars(
            select(WalletTransaction)
            .where(WalletTransaction.user_id == user_id)
            .order_by(WalletTransaction.created_at.desc(), WalletTransaction.id.desc())
            .offset(max(0, offset))
            .limit(max(1, min(200, limit)))
        ).all()
    )


def create_razorpay_topup(
    db: Session,
    *,
    user_id: UUID,
    amount: Decimal,
) -> WalletTopup:
    amt = _q2(amount)
    if amt < Decimal("1.00"):
        raise HTTPException(status_code=400, detail="Minimum wallet top-up amount is ₹1.00")
    if amt > Decimal("50000.00"):
        raise HTTPException(status_code=400, detail="Maximum single wallet top-up amount is ₹50,000.00")

    wallet = get_or_create_wallet(db, user_id, for_update=False)
    receipt_ref = f"WTOP-{str(user_id).replace('-', '')[:8]}-{int(datetime.now(timezone.utc).timestamp())}"
    rzp_order = razorpay_gateway.create_order(
        amount_inr=amt,
        receipt_ref=receipt_ref,
        notes={
            "purpose": "wallet_topup",
            "user_id": str(user_id),
            "wallet_id": str(wallet.id),
        },
    )
    topup = WalletTopup(
        wallet_id=wallet.id,
        user_id=user_id,
        amount=amt,
        currency="INR",
        provider="razorpay",
        razorpay_order_id=rzp_order["id"],
        status="PENDING",
    )
    db.add(topup)
    record_audit_log(
        db,
        action="wallet.topup_initiated",
        entity_type="wallet_topup",
        entity_id=topup.razorpay_order_id,
        actor_user_id=user_id,
        details={"amount": str(amt)},
    )
    db.commit()
    db.refresh(topup)
    return topup


def confirm_razorpay_topup_in_tx(
    db: Session,
    *,
    topup: WalletTopup,
    razorpay_payment_id: str,
    actor_user_id: Optional[UUID] = None,
    source: str = "verify",
) -> tuple[Wallet, WalletTopup, Optional[WalletTransaction], bool]:
    """
    Idempotently confirm a verified Razorpay top-up and credit the user's wallet.
    Must be called with `topup` already loaded FOR UPDATE.
    """
    clean_pay_id = razorpay_payment_id.strip()
    if not clean_pay_id:
        raise HTTPException(status_code=400, detail="Missing Razorpay payment ID")

    # Prevent reusing the same Razorpay payment ID across two top-ups
    dup = db.scalar(
        select(WalletTopup).where(
            WalletTopup.razorpay_payment_id == clean_pay_id,
            WalletTopup.id != topup.id,
        )
    )
    if dup:
        raise HTTPException(status_code=409, detail="Razorpay payment reference already used for another top-up")

    ref = f"topup:{clean_pay_id}"
    if topup.status == "CONFIRMED":
        wallet = get_or_create_wallet(db, topup.user_id, for_update=False)
        tx = db.scalar(select(WalletTransaction).where(WalletTransaction.reference == ref))
        return wallet, topup, tx, False

    now = datetime.now(timezone.utc)
    wallet, tx, created = credit_wallet(
        db,
        user_id=topup.user_id,
        amount=topup.amount,
        entry_type="topup",
        reference=ref,
        description=f"Wallet top-up via Razorpay ({clean_pay_id})",
        metadata_json={"source": source, "razorpay_order_id": topup.razorpay_order_id, "topup_id": str(topup.id)},
    )
    topup.status = "CONFIRMED"
    topup.razorpay_payment_id = clean_pay_id
    topup.confirmed_at = now
    topup.failure_reason = None

    record_audit_log(
        db,
        action="wallet.topup_confirmed",
        entity_type="wallet_topup",
        entity_id=topup.razorpay_order_id,
        actor_user_id=actor_user_id or topup.user_id,
        details={"amount": str(topup.amount), "razorpay_payment_id": clean_pay_id, "source": source},
    )
    return wallet, topup, tx, created


def verify_razorpay_topup(
    db: Session,
    *,
    topup_id: UUID,
    user_id: UUID,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> tuple[Wallet, WalletTopup]:
    topup = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_id).with_for_update())
    if not topup:
        raise HTTPException(status_code=404, detail="Wallet top-up record not found")
    if topup.user_id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized for this wallet top-up")
    if topup.razorpay_order_id != razorpay_order_id.strip():
        raise HTTPException(status_code=400, detail="Razorpay order ID does not match this top-up")

    if not razorpay_gateway.verify_payment_signature(
        razorpay_order_id=razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
        razorpay_signature=razorpay_signature,
    ):
        if topup.status == "PENDING":
            topup.status = "FAILED"
            topup.failure_reason = "Invalid Razorpay signature"
            db.commit()
        raise HTTPException(status_code=400, detail="Invalid Razorpay payment signature")

    if razorpay_gateway.use_live_api:
        gw_pay = razorpay_gateway.fetch_payment(razorpay_payment_id)
        if not gw_pay:
            raise HTTPException(status_code=502, detail="Unable to verify top-up payment with Razorpay gateway")
        if gw_pay.get("order_id") and gw_pay.get("order_id") != topup.razorpay_order_id:
            raise HTTPException(status_code=400, detail="Razorpay payment does not belong to this top-up order")
        expected_paise = int((topup.amount * 100).quantize(Decimal("1")))
        gw_status = str(gw_pay.get("status") or "").lower()
        if gw_status == "authorized":
            captured = razorpay_gateway.capture_payment(razorpay_payment_id, expected_paise, currency=topup.currency)
            if captured:
                gw_pay = captured
                gw_status = str(gw_pay.get("status") or "").lower()
        if gw_status != "captured":
            raise HTTPException(status_code=409, detail=f"Razorpay payment status is '{gw_status or 'pending'}', not captured yet")
        actual_paise = int(gw_pay.get("amount") or 0)
        if actual_paise != expected_paise or str(gw_pay.get("currency") or "").upper() != topup.currency.upper():
            raise HTTPException(status_code=400, detail="Gateway top-up amount or currency mismatch")

    wallet, topup, _tx, _created = confirm_razorpay_topup_in_tx(
        db,
        topup=topup,
        razorpay_payment_id=razorpay_payment_id,
        actor_user_id=user_id,
        source="gateway_verify",
    )
    db.commit()
    db.refresh(wallet)
    db.refresh(topup)
    return wallet, topup


def _has_wallet_purchase_since(db: Session, *, user_id: UUID, since_dt: Optional[datetime]) -> bool:
    """Return True if the user made any wallet purchase debit at or after `since_dt`."""
    stmt = select(WalletTransaction.id).where(
        WalletTransaction.user_id == user_id,
        WalletTransaction.entry_type == "purchase",
        WalletTransaction.direction == "debit",
    )
    if since_dt is not None:
        stmt = stmt.where(WalletTransaction.created_at >= since_dt)
    return db.scalar(stmt.limit(1)) is not None


def _next_attempt_seq(db: Session, *, prefix: str) -> int:
    existing = list(
        db.scalars(
            select(WalletTransaction.reference).where(WalletTransaction.reference.like(f"{prefix}%"))
        ).all()
    )
    return len(existing) + 1


def _backfill_topup_refund_id_from_audit(db: Session, topup: WalletTopup) -> Optional[str]:
    if topup.provider_refund_id:
        return topup.provider_refund_id
    from app.models.system import AuditLog

    row = db.scalar(
        select(AuditLog)
        .where(
            AuditLog.entity_type == "wallet_topup",
            AuditLog.entity_id == str(topup.id),
            AuditLog.action.in_(("wallet.topup_refund_refund_processing", "wallet.topup_refund_refunded")),
        )
        .order_by(AuditLog.created_at.desc())
        .limit(1)
    )
    if row and isinstance(row.details, dict) and row.details.get("provider_refund_id"):
        rid = str(row.details["provider_refund_id"]).strip()
        if rid:
            topup.provider_refund_id = rid
            return rid
    return None


def sync_wallet_topup_refund(db: Session, *, topup_id: UUID, user_id: UUID) -> dict[str, Any]:
    """Fetch the latest live Razorpay refund status for a REFUND_PROCESSING wallet top-up."""
    topup = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_id).with_for_update())
    if topup is None:
        raise HTTPException(status_code=404, detail="Wallet top-up record not found")
    if topup.user_id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized to check this wallet top-up")

    rid = _backfill_topup_refund_id_from_audit(db, topup)
    if topup.status != "REFUND_PROCESSING":
        db.commit()
        wallet = get_or_create_wallet(db, user_id, for_update=False)
        return {
            "topup_id": str(topup.id),
            "status": topup.status,
            "provider_refund_id": rid,
            "wallet_balance": f"{_q2(wallet.balance):.2f}",
            "message": f"Current refund status: {topup.status}",
        }

    gw_status = "pending"
    gw_raw: dict[str, Any] = {}
    try:
        if rid:
            fetched = razorpay_gateway.fetch_refund(topup.razorpay_payment_id or "", rid)
            gw_status = str(fetched.get("status") or "pending").lower()
            gw_raw = fetched.get("raw") or {}
        elif topup.razorpay_payment_id and razorpay_gateway.use_live_api:
            refunds = razorpay_gateway.fetch_payment_refunds(topup.razorpay_payment_id)
            if refunds:
                latest = refunds[-1]
                rid = str(latest.get("id") or "").strip() or rid
                if rid:
                    topup.provider_refund_id = rid
                gw_status = str(latest.get("status") or "pending").lower()
                gw_raw = latest
    except Exception as exc:
        db.commit()
        return {
            "topup_id": str(topup.id),
            "status": topup.status,
            "provider_refund_id": rid,
            "message": f"Refund accepted by Razorpay ({rid or 'pending'}); live status check deferred ({str(exc)[:120]}).",
        }

    if gw_status == "processed":
        topup.status = "REFUNDED"
        topup.failure_reason = None
        record_audit_log(
            db,
            action="wallet.topup_refund_refunded",
            entity_type="wallet_topup",
            entity_id=str(topup.id),
            actor_user_id=user_id,
            details={"amount": str(_q2(topup.amount)), "provider_refund_id": rid, "source": "live_sync"},
        )
        db.commit()
        msg = f"₹{_q2(topup.amount):.2f} refund is COMPLETED at Razorpay (ID: {rid})."
    elif gw_status == "failed":
        amt = _q2(topup.amount)
        attempt_seq = _next_attempt_seq(db, prefix=f"topup_refund:{topup.id}:")
        credit_wallet(
            db,
            user_id=user_id,
            amount=amt,
            entry_type="refund",
            reference=f"topup_refund_sync_restore:{topup.id}:{rid or attempt_seq}",
            description=f"Restored wallet balance after Razorpay refund failed ({rid or topup.id})",
        )
        topup.status = "CONFIRMED"
        topup.failure_reason = str(gw_raw.get("error_description") or "Razorpay reported refund failed")[:255]
        db.commit()
        msg = f"Razorpay refund failed ({topup.failure_reason}). ₹{amt:.2f} restored to your wallet."
    else:
        db.commit()
        msg = (
            f"Razorpay accepted your refund (ID: {rid}) and it is currently processing. Bank/UPI credit typically arrives within minutes to 5–7 business days."
            if rid
            else "Your refund is processing with Razorpay."
        )

    wallet = get_or_create_wallet(db, user_id, for_update=False)
    return {
        "topup_id": str(topup.id),
        "status": topup.status,
        "provider_refund_id": rid,
        "wallet_balance": f"{_q2(wallet.balance):.2f}",
        "message": msg,
    }


def list_refundable_wallet_sources(db: Session, *, user_id: UUID) -> dict[str, Any]:
    """Return user's unspent Razorpay wallet top-ups, unspent wallet-credited order refunds,
    and pre-preparation paid orders eligible for instant auto-refund.

    Rules:
    - If the customer purchased using wallet funds after a top-up/credit arrived, that source CANNOT be auto-refunded.
    - Repeat refunds ARE allowed for remaining unspent top-ups / credits still in the wallet (or after a failed/restored attempt).
    """
    from app.models.order import Order
    from app.models.stock_reservation import RefundTransaction

    wallet = get_or_create_wallet(db, user_id, for_update=False)
    bal = _q2(wallet.balance)

    topups = list(
        db.scalars(
            select(WalletTopup)
            .where(
                WalletTopup.user_id == user_id,
                WalletTopup.status.in_(("CONFIRMED", "REFUND_PROCESSING", "REFUNDED")),
            )
            .order_by(WalletTopup.created_at.desc())
            .limit(25)
        ).all()
    )
    # Best-effort live sync & backfill of provider_refund_id for REFUND_PROCESSING top-ups
    did_sync = False
    for t in topups:
        if t.status == "REFUND_PROCESSING":
            before_rid = t.provider_refund_id
            before_st = t.status
            rid = _backfill_topup_refund_id_from_audit(db, t)
            if rid != before_rid:
                did_sync = True
            if razorpay_gateway.use_live_api and (rid or t.razorpay_payment_id):
                try:
                    fetched = (
                        razorpay_gateway.fetch_refund(t.razorpay_payment_id or "", rid)
                        if rid
                        else {}
                    )
                    if not fetched and t.razorpay_payment_id:
                        rfs = razorpay_gateway.fetch_payment_refunds(t.razorpay_payment_id)
                        if rfs:
                            latest = rfs[-1]
                            t.provider_refund_id = str(latest.get("id") or "").strip() or t.provider_refund_id
                            fetched = {"status": latest.get("status"), "raw": latest}
                    gw_st = str(fetched.get("status") or "").lower()
                    if gw_st == "processed":
                        t.status = "REFUNDED"
                        t.failure_reason = None
                        did_sync = True
                    elif gw_st == "failed":
                        credit_wallet(
                            db,
                            user_id=user_id,
                            amount=_q2(t.amount),
                            entry_type="refund",
                            reference=f"topup_refund_sync_restore:{t.id}:{t.provider_refund_id or 'fail'}",
                            description=f"Restored wallet balance after Razorpay refund failed ({t.provider_refund_id or t.id})",
                        )
                        t.status = "CONFIRMED"
                        t.failure_reason = str((fetched.get("raw") or {}).get("error_description") or "Razorpay refund failed")[:255]
                        did_sync = True
                except Exception:
                    pass
            if t.status != before_st:
                did_sync = True
    if did_sync:
        db.commit()
        wallet = get_or_create_wallet(db, user_id, for_update=False)
        bal = _q2(wallet.balance)

    topup_rows = []
    for t in topups:
        amt = _q2(t.amount)
        since_dt = t.confirmed_at or t.created_at
        spent_after = _has_wallet_purchase_since(db, user_id=user_id, since_dt=since_dt)
        if t.status == "REFUND_PROCESSING":
            eligible = False
            reason_msg = (
                f"Sent to Razorpay (ID: {t.provider_refund_id}) — processing with bank/UPI (minutes to 5–7 business days)."
                if t.provider_refund_id
                else "Sent to Razorpay — processing with bank/UPI."
            )
        elif t.status == "REFUNDED":
            eligible = False
            reason_msg = f"Refund completed at Razorpay{f' (ID: {t.provider_refund_id})' if t.provider_refund_id else ''}."
        elif not t.razorpay_payment_id:
            eligible, reason_msg = False, "Missing Razorpay payment ID"
        elif spent_after:
            eligible, reason_msg = False, "This amount was already used for a purchase and cannot be refunded."
        elif bal < amt:
            eligible, reason_msg = False, f"Available wallet balance (₹{bal:.2f}) is below top-up amount (₹{amt:.2f})"
        else:
            eligible, reason_msg = True, None
        topup_rows.append(
            {
                "id": str(t.id),
                "amount": f"{amt:.2f}",
                "currency": t.currency,
                "razorpay_order_id": t.razorpay_order_id,
                "razorpay_payment_id": t.razorpay_payment_id,
                "provider_refund_id": t.provider_refund_id,
                "status": t.status,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "can_auto_refund": eligible,
                "ineligible_reason": reason_msg,
            }
        )

    # Unspent order refunds that were previously credited into CollegeBites Wallet
    # and can still be sent back to a REAL original Razorpay payment (pay_...)
    wallet_refunds = list(
        db.scalars(
            select(RefundTransaction)
            .where(
                RefundTransaction.user_id == user_id,
                RefundTransaction.refund_method == "wallet",
                RefundTransaction.status == "REFUNDED",
                RefundTransaction.original_provider_payment_id.like("pay_%"),
            )
            .order_by(RefundTransaction.completed_at.desc())
            .limit(25)
        ).all()
    )
    wr_order_ids = [r.order_id for r in wallet_refunds]
    wr_order_map = (
        {o.id: o.order_number for o in db.scalars(select(Order).where(Order.id.in_(wr_order_ids))).all()}
        if wr_order_ids
        else {}
    )
    credit_rows = []
    for r in wallet_refunds:
        amt = _q2(r.amount)
        ref_meta = r.gateway_response_json if isinstance(r.gateway_response_json, dict) else {}
        src_refund_status = str(ref_meta.get("wallet_to_source_status") or "").upper()
        since_dt = r.completed_at or r.created_at
        spent_after = _has_wallet_purchase_since(db, user_id=user_id, since_dt=since_dt)
        if src_refund_status in ("REFUNDED", "REFUND_PROCESSING"):
            eligible, reason_msg = False, f"Already sent to original payment method ({src_refund_status})"
        elif spent_after:
            eligible, reason_msg = False, "This wallet refund amount was already used for a purchase and cannot be refunded."
        elif bal < amt:
            eligible, reason_msg = False, f"Available wallet balance (₹{bal:.2f}) is below this credit (₹{amt:.2f})"
        else:
            eligible, reason_msg = True, None
        credit_rows.append(
            {
                "id": str(r.id),
                "refund_reference": r.refund_reference,
                "order_number": wr_order_map.get(r.order_id),
                "amount": f"{amt:.2f}",
                "status": src_refund_status or "IN_WALLET",
                "original_provider_payment_id": r.original_provider_payment_id,
                "can_auto_refund": eligible,
                "ineligible_reason": reason_msg,
            }
        )

    candidate_orders = list(
        db.scalars(
            select(Order)
            .where(
                Order.customer_id == user_id,
                Order.is_guest.is_(False),
                Order.status.in_(("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED")),
                Order.payment_status.in_(("CONFIRMED", "PAID")),
            )
            .order_by(Order.created_at.desc())
            .limit(20)
        ).all()
    )
    order_ids = [o.id for o in candidate_orders]
    blocked_ids = (
        set(
            db.scalars(
                select(RefundTransaction.order_id).where(
                    RefundTransaction.order_id.in_(order_ids),
                    RefundTransaction.status.in_(("REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED", "REFUND_FAILED")),
                )
            ).all()
        )
        if order_ids
        else set()
    )
    order_rows = [
        {
            "id": str(o.id),
            "order_number": o.order_number,
            "status": o.status,
            "payment_status": o.payment_status,
            "payment_method": o.payment_method,
            "total_amount": f"{_q2(o.total_amount):.2f}",
            "wallet_amount_applied": f"{_q2(getattr(o, 'wallet_amount_applied', 0) or 0):.2f}",
            "created_at": o.created_at.isoformat() if o.created_at else None,
        }
        for o in candidate_orders
        if o.id not in blocked_ids
    ]
    return {
        "wallet_balance": f"{bal:.2f}",
        "topups": topup_rows,
        "wallet_credits": credit_rows,
        "orders": order_rows,
    }


def auto_refund_wallet_topup(
    db: Session,
    *,
    topup_id: UUID,
    user_id: UUID,
    reason: str = "Customer-initiated unspent top-up refund",
) -> dict[str, Any]:
    """Atomically debit an unspent confirmed Razorpay wallet top-up and refund it to source via Razorpay.

    Caller MUST have already completed double verification (checkbox + 'REFUND' text + password check).
    - Strictly blocks refund if any wallet purchase debit occurred after the top-up was confirmed.
    - Uses attempt-scoped references so a previously failed/restored attempt CAN be retried cleanly.
    """
    topup = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_id).with_for_update())
    if not topup:
        raise HTTPException(status_code=404, detail="Wallet top-up record not found")
    if topup.user_id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized to refund this wallet top-up")
    if topup.status == "REFUNDED":
        raise HTTPException(status_code=409, detail="This top-up has already been refunded")
    if topup.status == "REFUND_PROCESSING":
        raise HTTPException(status_code=409, detail="A refund for this top-up is already processing with Razorpay")
    if topup.status != "CONFIRMED" or not topup.razorpay_payment_id:
        raise HTTPException(status_code=409, detail="Only confirmed Razorpay top-ups can be auto-refunded")

    since_dt = topup.confirmed_at or topup.created_at
    if _has_wallet_purchase_since(db, user_id=user_id, since_dt=since_dt):
        raise HTTPException(
            status_code=409,
            detail="This top-up amount was already used for a purchase and cannot be refunded.",
        )

    amt = _q2(topup.amount)
    attempt_seq = _next_attempt_seq(db, prefix=f"topup_refund:{topup.id}:")
    debit_ref = f"topup_refund:{topup.id}:{attempt_seq}"
    restore_ref = f"topup_refund_restore:{topup.id}:{attempt_seq}"
    rzp_payment_id = topup.razorpay_payment_id

    # 1. Atomically debit wallet FIRST so funds can never be spent concurrently during Razorpay call
    wallet, tx, created = debit_wallet(
        db,
        user_id=user_id,
        amount=amt,
        entry_type="refund",
        reference=debit_ref,
        description=f"Auto-refund of top-up {topup.razorpay_order_id} to original payment method (attempt {attempt_seq})",
        metadata_json={"topup_id": str(topup.id), "razorpay_payment_id": rzp_payment_id, "reason": reason[:200], "attempt": attempt_seq},
    )
    if not created:
        raise HTTPException(status_code=409, detail="This top-up refund attempt was already initiated")

    topup.status = "REFUND_PROCESSING"
    topup.failure_reason = None
    record_audit_log(
        db,
        action="wallet.topup_refund_initiated",
        entity_type="wallet_topup",
        entity_id=str(topup.id),
        actor_user_id=user_id,
        details={"amount": str(amt), "razorpay_payment_id": rzp_payment_id, "attempt": attempt_seq, "reason": reason[:200]},
    )
    # Commit atomic debit BEFORE calling Razorpay so zero DB locks are held during network IO!
    db.commit()

    # 2. Execute refund on Razorpay
    try:
        resp = razorpay_gateway.create_refund(
            provider_payment_id=rzp_payment_id,
            amount=amt,
            idempotency_key=debit_ref,
            reason=reason[:200],
            notes={"topup_id": str(topup.id), "user_id": str(user_id), "source": "wallet_auto_refund", "attempt": str(attempt_seq)},
        )
        gw_status = str(resp.get("status") or "pending").lower()
        provider_refund_id = str(resp.get("provider_refund_id") or "")
    except Exception as exc:
        err_msg = str(exc)[:250]
        is_timeout = any(
            k in err_msg.lower()
            for k in ("timeout", "timed out", "readtimeout", "connecttimeout", "connection aborted", "connection reset")
        )
        if is_timeout:
            topup_upd = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_id).with_for_update())
            if topup_upd is not None:
                topup_upd.failure_reason = f"Gateway timeout (reconciling): {err_msg}"[:255]
                db.commit()
            return {
                "topup_id": str(topup_id),
                "status": "REFUND_PROCESSING",
                "amount": f"{amt:.2f}",
                "provider_refund_id": None,
                "message": "Razorpay timed out while responding. Your wallet balance is held safely while we verify refund status.",
            }

        # Definitive rejection: restore wallet balance atomically with unique attempt ref!
        credit_wallet(
            db,
            user_id=user_id,
            amount=amt,
            entry_type="refund",
            reference=restore_ref,
            description=f"Restored wallet balance after failed top-up refund ({topup_id}, attempt {attempt_seq})",
            metadata_json={"error": err_msg, "attempt": attempt_seq},
        )
        topup_upd = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_id).with_for_update())
        if topup_upd is not None:
            topup_upd.status = "CONFIRMED"
            topup_upd.failure_reason = f"Refund failed: {err_msg}"[:255]
        record_audit_log(
            db,
            action="wallet.topup_refund_failed_restored",
            entity_type="wallet_topup",
            entity_id=str(topup_id),
            actor_user_id=user_id,
            details={"amount": str(amt), "attempt": attempt_seq, "error": err_msg},
        )
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"Razorpay could not process the refund ({err_msg}). Your wallet balance has been restored automatically and you can retry.",
        ) from exc

    topup_upd = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_id).with_for_update())
    if topup_upd is not None and provider_refund_id:
        topup_upd.provider_refund_id = provider_refund_id
    if gw_status == "processed":
        final_status = "REFUNDED"
        if topup_upd is not None:
            topup_upd.status = "REFUNDED"
            topup_upd.failure_reason = None
    elif gw_status == "failed":
        credit_wallet(
            db,
            user_id=user_id,
            amount=amt,
            entry_type="refund",
            reference=restore_ref,
            description=f"Restored wallet balance after gateway rejected refund ({topup_id}, attempt {attempt_seq})",
        )
        if topup_upd is not None:
            topup_upd.status = "CONFIRMED"
            topup_upd.failure_reason = "Gateway reported refund failed"
        db.commit()
        raise HTTPException(
            status_code=502,
            detail="Razorpay rejected the refund. Your wallet balance has been restored automatically and you can retry.",
        )
    else:
        final_status = "REFUND_PROCESSING"
        if topup_upd is not None:
            topup_upd.status = "REFUND_PROCESSING"

    record_audit_log(
        db,
        action=f"wallet.topup_refund_{final_status.lower()}",
        entity_type="wallet_topup",
        entity_id=str(topup_id),
        actor_user_id=user_id,
        details={"amount": str(amt), "provider_refund_id": provider_refund_id, "status": final_status, "attempt": attempt_seq},
    )
    db.commit()
    wallet_after = get_or_create_wallet(db, user_id, for_update=False)
    return {
        "topup_id": str(topup_id),
        "status": final_status,
        "amount": f"{amt:.2f}",
        "provider_refund_id": provider_refund_id or None,
        "wallet_balance": f"{_q2(wallet_after.balance):.2f}",
        "message": (
            f"₹{amt:.2f} refunded directly to your original payment method."
            if final_status == "REFUNDED"
            else f"₹{amt:.2f} refund submitted to Razorpay and is currently processing."
        ),
    }


def auto_refund_wallet_credit_to_source(
    db: Session,
    *,
    refund_id: UUID,
    user_id: UUID,
    reason: str = "Customer sent unspent wallet refund back to original payment method",
) -> dict[str, Any]:
    """Allow repeat refund of an unspent order refund sitting in the CollegeBites Wallet back to its original Razorpay payment.

    - Strictly blocked if ANY wallet purchase occurred after the refund was credited into the wallet.
    - Uses attempt-scoped ledger references so a failed/restored attempt can be retried cleanly.
    """
    from app.models.stock_reservation import RefundTransaction

    rt = db.scalar(select(RefundTransaction).where(RefundTransaction.id == refund_id).with_for_update())
    if rt is None:
        raise HTTPException(status_code=404, detail="Wallet refund credit not found")
    if rt.user_id != user_id:
        raise HTTPException(status_code=403, detail="Not authorized to refund this wallet credit")
    if rt.refund_method != "wallet" or rt.status != "REFUNDED":
        raise HTTPException(status_code=409, detail="Only completed wallet-credited refunds can be sent back to source")
    if not rt.original_provider_payment_id or not str(rt.original_provider_payment_id).startswith("pay_"):
        raise HTTPException(
            status_code=409,
            detail="Only wallet refunds originally paid via Razorpay can be sent back to the original payment method.",
        )

    meta = dict(rt.gateway_response_json or {}) if isinstance(rt.gateway_response_json, dict) else {}
    cur_src_status = str(meta.get("wallet_to_source_status") or "").upper()
    if cur_src_status in ("REFUNDED", "REFUND_PROCESSING"):
        raise HTTPException(status_code=409, detail=f"This wallet credit is already {cur_src_status} to source")

    since_dt = rt.completed_at or rt.created_at
    if _has_wallet_purchase_since(db, user_id=user_id, since_dt=since_dt):
        raise HTTPException(
            status_code=409,
            detail="This wallet refund amount was already used for a purchase and cannot be refunded.",
        )

    amt = _q2(rt.amount)
    attempt_seq = _next_attempt_seq(db, prefix=f"wcredit_to_src:{rt.id}:")
    debit_ref = f"wcredit_to_src:{rt.id}:{attempt_seq}"
    restore_ref = f"wcredit_to_src_restore:{rt.id}:{attempt_seq}"
    rzp_pid = rt.original_provider_payment_id

    debit_wallet(
        db,
        user_id=user_id,
        amount=amt,
        entry_type="refund",
        reference=debit_ref,
        order_id=rt.order_id,
        payment_id=rt.payment_id,
        description=f"Sent wallet refund {rt.refund_reference} back to original payment method (attempt {attempt_seq})",
    )
    meta["wallet_to_source_status"] = "REFUND_PROCESSING"
    meta["wallet_to_source_attempt"] = attempt_seq
    rt.gateway_response_json = meta
    db.commit()

    try:
        resp = razorpay_gateway.create_refund(
            provider_payment_id=rzp_pid,
            amount=amt,
            idempotency_key=debit_ref,
            reason=reason[:200],
            notes={"refund_reference": rt.refund_reference, "user_id": str(user_id), "source": "wallet_credit_to_source"},
        )
        gw_status = str(resp.get("status") or "pending").lower()
        provider_refund_id = str(resp.get("provider_refund_id") or "")
    except Exception as exc:
        err_msg = str(exc)[:250]
        is_timeout = any(
            k in err_msg.lower()
            for k in ("timeout", "timed out", "readtimeout", "connecttimeout", "connection aborted", "connection reset")
        )
        if is_timeout:
            return {
                "refund_id": str(rt.id),
                "status": "REFUND_PROCESSING",
                "amount": f"{amt:.2f}",
                "message": "Razorpay timed out. Your wallet balance is held safely while we verify refund status.",
            }
        credit_wallet(
            db,
            user_id=user_id,
            amount=amt,
            entry_type="refund",
            reference=restore_ref,
            order_id=rt.order_id,
            payment_id=rt.payment_id,
            description=f"Restored wallet balance after failed source refund ({rt.refund_reference}, attempt {attempt_seq})",
        )
        rt_upd = db.scalar(select(RefundTransaction).where(RefundTransaction.id == refund_id).with_for_update())
        if rt_upd is not None:
            m2 = dict(rt_upd.gateway_response_json or {}) if isinstance(rt_upd.gateway_response_json, dict) else {}
            m2["wallet_to_source_status"] = "FAILED_RESTORED"
            m2["wallet_to_source_error"] = err_msg
            rt_upd.gateway_response_json = m2
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"Razorpay could not process the refund ({err_msg}). Your wallet balance has been restored and you can retry.",
        ) from exc

    rt_upd = db.scalar(select(RefundTransaction).where(RefundTransaction.id == refund_id).with_for_update())
    final_status = "REFUNDED" if gw_status == "processed" else ("REFUND_PROCESSING" if gw_status != "failed" else "FAILED_RESTORED")
    if final_status == "FAILED_RESTORED":
        credit_wallet(
            db,
            user_id=user_id,
            amount=amt,
            entry_type="refund",
            reference=restore_ref,
            order_id=rt.order_id,
            payment_id=rt.payment_id,
            description=f"Restored wallet balance after gateway rejected source refund ({rt.refund_reference})",
        )
        if rt_upd is not None:
            m2 = dict(rt_upd.gateway_response_json or {}) if isinstance(rt_upd.gateway_response_json, dict) else {}
            m2["wallet_to_source_status"] = "FAILED_RESTORED"
            rt_upd.gateway_response_json = m2
        db.commit()
        raise HTTPException(status_code=502, detail="Razorpay rejected the refund. Wallet balance restored.")
    if rt_upd is not None:
        m2 = dict(rt_upd.gateway_response_json or {}) if isinstance(rt_upd.gateway_response_json, dict) else {}
        m2["wallet_to_source_status"] = final_status
        m2["wallet_to_source_provider_refund_id"] = provider_refund_id
        rt_upd.gateway_response_json = m2
    record_audit_log(
        db,
        action=f"wallet.credit_to_source_{final_status.lower()}",
        entity_type="refund_transaction",
        entity_id=str(refund_id),
        actor_user_id=user_id,
        details={"amount": str(amt), "provider_refund_id": provider_refund_id, "status": final_status, "attempt": attempt_seq},
    )
    db.commit()
    wallet_after = get_or_create_wallet(db, user_id, for_update=False)
    return {
        "refund_id": str(refund_id),
        "status": final_status,
        "amount": f"{amt:.2f}",
        "provider_refund_id": provider_refund_id or None,
        "wallet_balance": f"{_q2(wallet_after.balance):.2f}",
        "message": (
            f"₹{amt:.2f} sent directly to your original payment method."
            if final_status == "REFUNDED"
            else f"₹{amt:.2f} refund submitted to Razorpay and is processing."
        ),
    }
