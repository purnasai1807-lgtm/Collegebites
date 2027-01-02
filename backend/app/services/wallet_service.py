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
    if entry_type != "purchase":
        raise HTTPException(status_code=400, detail="Wallet can only be debited for order purchases")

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
