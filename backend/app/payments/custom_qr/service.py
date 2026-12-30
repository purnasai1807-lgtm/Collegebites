"""End-to-end Custom Dynamic UPI QR payment orchestration service.

Completely independent from Razorpay (`payment_service.py`).
Calculates prices exclusively on the backend, prevents duplicate active QR attempts,
handles expiry/retry/cancellation, and strictly verifies payments before confirming orders
or issuing daily IST pickup tokens (`CB-YYYYMMDD-NNN`).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import generate_guest_access_token, sha256_hex
from app.core.time_utils import get_college_tz
from app.models.college import Canteen
from app.models.custom_qr import (
    CustomQRPayment,
    CustomQRPaymentAttempt,
    CustomQRRefund,
)
from app.models.menu import FoodAddon, FoodCategory, FoodItem, FoodItemAddon, FoodVariant, Recipe, RecipeIngredient
from app.models.order import Order, OrderItem, OrderItemCustomization, OrderStatusHistory
from app.payments.core.audit import record_custom_qr_audit
from app.payments.core.idempotency import (
    build_checkout_idempotency_key,
    generate_attempt_reference,
    generate_merchant_reference,
)
from app.payments.core.repository import (
    get_active_attempt,
    get_last_successful_payment_at,
    get_order_by_number,
    get_order_locked,
    get_payment_by_id,
    get_payment_by_order_id,
    list_attempts,
    record_transaction,
)
from app.payments.core.service import (
    finalize_verified_custom_qr_payment,
    mark_payment_review_required,
    notify_custom_qr_event,
)
from app.payments.core.status_machine import ACTIVE_OPEN_STATUSES, assert_valid_transition
from app.payments.custom_qr.configuration import evaluate_custom_qr_configuration
from app.payments.custom_qr.errors import (
    CustomQRError,
    CustomQRVerificationError,
)
from app.payments.custom_qr.provider import CustomQRProvider, get_custom_qr_provider
from app.payments.custom_qr.types import (
    CreatePaymentRequest,
    CustomQRPaymentStatus,
    GenerateDynamicQRRequest,
)
from app.payments.custom_qr.verification import verify_payment_claims
from app.services.cart_service import _validate_food_customizations, get_active_cart
from app.services.college_service import compute_canteen_live_status
from app.services.menu_service import compute_schedule_availability_map
from app.services.sequence_service import allocate_daily_order_number


def _q2(val: Decimal) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"))


def _authorize_student_or_staff(
    order: Order,
    *,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
) -> None:
    if is_staff:
        if staff_canteen_id and order.canteen_id != staff_canteen_id:
            raise HTTPException(status_code=403, detail="Staff user is not authorized for this canteen.")
        return
    if order.customer_id and user_id == order.customer_id:
        return
    if order.is_guest and guest_access_token and order.guest_access_token_hash == sha256_hex(guest_access_token):
        return
    if not user_id and not guest_access_token:
        raise HTTPException(status_code=401, detail="Authentication or guest access token required.")
    raise HTTPException(status_code=403, detail="Not authorized to access this payment.")


def serialize_custom_qr_payment(
    db: Session,
    payment: CustomQRPayment,
    *,
    order: Optional[Order] = None,
    include_attempts: bool = True,
) -> dict[str, Any]:
    ord_row = order or db.get(Order, payment.order_id)
    now = datetime.now(timezone.utc)
    exp = payment.expires_at
    if exp and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    rem_seconds = max(0, int((exp - now).total_seconds())) if exp and payment.status in ACTIVE_OPEN_STATUSES else 0

    attempts_out = []
    if include_attempts:
        for att in list_attempts(db, payment.id):
            attempts_out.append(
                {
                    "id": str(att.id),
                    "attempt_number": att.attempt_number,
                    "merchant_attempt_reference": att.merchant_attempt_reference,
                    "qr_reference": att.qr_reference,
                    "status": att.status,
                    "is_active": att.is_active,
                    "expires_at": att.expires_at.isoformat() if att.expires_at else None,
                    "completed_at": att.completed_at.isoformat() if att.completed_at else None,
                    "failure_reason": att.failure_reason,
                    "created_at": att.created_at.isoformat() if att.created_at else None,
                }
            )

    return {
        "id": str(payment.id),
        "order_id": str(payment.order_id),
        "order_number": ord_row.order_number if ord_row else None,
        "student_id": str(payment.student_id) if payment.student_id else None,
        "canteen_id": str(payment.canteen_id),
        "provider_name": payment.provider_name,
        "environment": payment.environment,
        "merchant_reference": payment.merchant_reference,
        "provider_payment_reference": payment.provider_payment_reference,
        "provider_transaction_reference": payment.provider_transaction_reference,
        "qr_reference": payment.qr_reference,
        "qr_payload": payment.qr_payload,
        "qr_image_url": payment.qr_image_url,
        "qr_format": payment.qr_format,
        "single_use": payment.single_use,
        "amount": f"{_q2(payment.amount):.2f}",
        "currency": payment.currency,
        "status": payment.status,
        "refund_status": payment.refund_status,
        "refunded_amount": f"{_q2(payment.refunded_amount):.2f}",
        "attempt_count": payment.attempt_count,
        "expires_at": exp.isoformat() if exp else None,
        "remaining_seconds": rem_seconds,
        "verified_at": payment.verified_at.isoformat() if payment.verified_at else None,
        "cancelled_at": payment.cancelled_at.isoformat() if payment.cancelled_at else None,
        "failure_code": payment.failure_code,
        "failure_reason": payment.failure_reason,
        "review_reason": payment.review_reason,
        "order_status": ord_row.status if ord_row else None,
        "order_payment_status": ord_row.payment_status if ord_row else None,
        "pickup_token_id": ord_row.token_id if ord_row else None,
        "created_at": payment.created_at.isoformat() if payment.created_at else None,
        "updated_at": payment.updated_at.isoformat() if payment.updated_at else None,
        "attempts": attempts_out,
    }


def _generate_qr_attempt(
    db: Session,
    *,
    order: Order,
    payment: CustomQRPayment,
    active_provider: CustomQRProvider,
    actor_user_id: Optional[UUID],
    ip_address: Optional[str],
    is_retry: bool = False,
) -> CustomQRPaymentAttempt:
    """Create a fresh dynamic QR attempt while preventing duplicate active attempts."""
    now = datetime.now(timezone.utc)
    cfg = evaluate_custom_qr_configuration(settings)
    expiry_mins = cfg.qr_expiry_minutes

    # Auto-expire stale active attempt if past expiry
    open_attempt = get_active_attempt(db, payment.id, for_update=True)
    if open_attempt:
        att_exp = open_attempt.expires_at
        if att_exp and att_exp.tzinfo is None:
            att_exp = att_exp.replace(tzinfo=timezone.utc)
        if att_exp and att_exp <= now:
            open_attempt.is_active = False
            open_attempt.status = "EXPIRED"
            if payment.status in ("CREATED", "PENDING"):
                payment.status = assert_valid_transition(payment.status, "EXPIRED")
        elif not is_retry:
            return open_attempt
        else:
            # Explicit retry: expire previous open attempt before issuing replacement QR
            open_attempt.is_active = False
            open_attempt.status = "CANCELLED"
            try:
                active_provider.expire_payment(open_attempt.provider_payment_reference or open_attempt.merchant_attempt_reference)
            except CustomQRError:
                pass

    next_num = int(payment.attempt_count or 0) + 1
    attempt_ref = generate_attempt_reference(payment.merchant_reference, next_num)

    # Ensure backend payment intent exists at provider
    prov_pay_ref = payment.provider_payment_reference
    if not prov_pay_ref:
        created = active_provider.create_payment(
            CreatePaymentRequest(
                merchant_reference=payment.merchant_reference,
                order_id=str(order.id),
                order_number=order.order_number,
                amount=_q2(order.total_amount),
                currency=payment.currency,
                student_id=str(order.customer_id) if order.customer_id else None,
                description=f"CollegeBites Order {order.order_number}",
                expiry_minutes=expiry_mins,
                single_use=cfg.supports_single_use,
                callback_url=cfg.webhook_url,
            )
        )
        prov_pay_ref = created.provider_payment_reference
        payment.provider_payment_reference = prov_pay_ref
        if created.merchant_id and not payment.merchant_id:
            payment.merchant_id = created.merchant_id

    qr_resp = active_provider.generate_dynamic_qr(
        GenerateDynamicQRRequest(
            merchant_reference=payment.merchant_reference,
            merchant_attempt_reference=attempt_ref,
            provider_payment_reference=prov_pay_ref,
            order_id=str(order.id),
            order_number=order.order_number,
            amount=_q2(order.total_amount),
            currency=payment.currency,
            expiry_minutes=expiry_mins,
            single_use=cfg.supports_single_use,
            description=f"CollegeBites Order {order.order_number}",
        )
    )

    exp_ts = qr_resp.expires_at or (now + timedelta(minutes=expiry_mins))
    attempt = CustomQRPaymentAttempt(
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        attempt_number=next_num,
        merchant_attempt_reference=attempt_ref,
        idempotency_key=f"att:{attempt_ref}",
        provider_name=active_provider.provider_name,
        provider_payment_reference=qr_resp.provider_payment_reference or prov_pay_ref,
        qr_reference=qr_resp.qr_reference,
        qr_payload=qr_resp.qr_payload,
        qr_image_url=qr_resp.qr_image_url,
        qr_format=qr_resp.qr_format,
        amount=_q2(order.total_amount),
        currency=payment.currency,
        status="PENDING",
        is_active=True,
        expires_at=exp_ts,
        provider_response_sanitized=qr_resp.raw_sanitized,
    )
    db.add(attempt)
    db.flush()

    prev = payment.status
    payment.provider_name = active_provider.provider_name
    payment.provider_payment_reference = qr_resp.provider_payment_reference or prov_pay_ref
    payment.qr_reference = qr_resp.qr_reference
    payment.qr_payload = qr_resp.qr_payload
    payment.qr_image_url = qr_resp.qr_image_url
    payment.qr_format = qr_resp.qr_format
    payment.single_use = qr_resp.single_use
    payment.attempt_count = next_num
    payment.expires_at = exp_ts
    payment.failure_code = None
    payment.failure_reason = None
    payment.status = assert_valid_transition(prev, "PENDING")

    record_transaction(
        db,
        payment=payment,
        attempt_id=attempt.id,
        transaction_type="qr_generate",
        status="PENDING",
        source="api",
        raw_summary_sanitized={"attempt_number": next_num, "qr_reference": qr_resp.qr_reference, "is_retry": is_retry},
    )
    record_custom_qr_audit(
        db,
        action="qr.regenerated" if is_retry else "qr.generated",
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        actor_user_id=actor_user_id,
        previous_status=prev,
        new_status="PENDING",
        ip_address=ip_address,
        details={"attempt_number": next_num, "qr_reference": qr_resp.qr_reference},
    )
    return attempt


def checkout_with_custom_qr(
    db: Session,
    *,
    canteen_id: UUID,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
    guest_name: Optional[str] = None,
    guest_phone: Optional[str] = None,
    guest_email: Optional[str] = None,
    order_type: str = "pickup",
    notes: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    accepted_policy: bool = True,
    use_cart: bool = True,
    direct_items: Optional[list[dict[str, Any]]] = None,
    ip_address: Optional[str] = None,
    provider: Optional[CustomQRProvider] = None,
) -> dict[str, Any]:
    """Create a fresh order server-side & generate a Custom Dynamic UPI QR (fails closed if unconfigured)."""
    if not accepted_policy:
        raise HTTPException(status_code=400, detail="Please acknowledge the college payment policy before checkout.")

    active_provider = provider or get_custom_qr_provider()
    # Fail closed BEFORE creating any pending order if provider is disabled/unconfigured!
    cfg = evaluate_custom_qr_configuration(settings)
    if provider is None and cfg.activation_state not in ("ready", "mock_dev_only"):
        # Trigger exact typed error from UnconfiguredCustomQRProvider
        active_provider.authenticate()

    scoped_idem = build_checkout_idempotency_key(idempotency_key, user_id)
    if scoped_idem:
        existing_pay = db.scalar(select(CustomQRPayment).where(CustomQRPayment.idempotency_key == scoped_idem))
        if existing_pay:
            ord_row = db.get(Order, existing_pay.order_id)
            return {"payment": serialize_custom_qr_payment(db, existing_pay, order=ord_row), "idempotent_replay": True}

    canteen = db.get(Canteen, canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Selected canteen is unavailable.")
    is_open, _crowd, eta, _active_cnt = compute_canteen_live_status(db, canteen)
    if not is_open:
        raise HTTPException(status_code=400, detail="Canteen is currently closed.")

    cart = None
    line_specs: list[dict[str, Any]] = []
    if direct_items:
        line_specs = list(direct_items)
    elif use_cart:
        cart = get_active_cart(db, canteen.id, user_id, guest_session_id)
        if not cart or not cart.items:
            raise HTTPException(status_code=400, detail="Your cart is empty.")
        for ci in cart.items:
            addons = [{"addon_id": UUID(str(c.addon_id)), "quantity": int(c.quantity)} for c in ci.customizations if c.addon_id]
            line_specs.append(
                {
                    "food_item_id": ci.food_item_id,
                    "variant_id": ci.variant_id,
                    "quantity": int(ci.quantity),
                    "special_instructions": ci.special_instructions,
                    "addons": addons,
                }
            )
    if not line_specs:
        raise HTTPException(status_code=400, detail="No order items supplied.")

    food_ids = [UUID(str(s["food_item_id"])) for s in line_specs]
    foods = db.scalars(select(FoodItem).where(FoodItem.id.in_(food_ids))).all()
    food_map = {f.id: f for f in foods}
    cat_ids = list({f.category_id for f in foods})
    cat_map = {c.id: c for c in db.scalars(select(FoodCategory).where(FoodCategory.id.in_(cat_ids))).all()} if cat_ids else {}
    sched_map = compute_schedule_availability_map(db, food_ids, food_items_map=food_map)

    recipes = {r.food_item_id: r for r in db.scalars(select(Recipe).where(Recipe.food_item_id.in_(food_ids))).all()}
    recipe_ids = [r.id for r in recipes.values()]
    reqs_by_recipe: dict[UUID, list[RecipeIngredient]] = {}
    if recipe_ids:
        for req in db.scalars(select(RecipeIngredient).where(RecipeIngredient.recipe_id.in_(recipe_ids))).all():
            reqs_by_recipe.setdefault(req.recipe_id, []).append(req)

    subtotal = Decimal("0.00")
    max_prep = canteen.default_prep_time_minutes
    prepared: list[tuple[FoodItem, Optional[FoodVariant], int, Decimal, Decimal, Decimal, Optional[str], list[dict]]] = []
    needed_ingredients: dict[UUID, Decimal] = {}

    for spec in line_specs:
        fid = UUID(str(spec["food_item_id"]))
        qty = int(spec.get("quantity", 1))
        if qty <= 0 or qty > 50:
            raise HTTPException(status_code=400, detail="Item quantity must be between 1 and 50.")
        food = food_map.get(fid)
        if not food or food.canteen_id != canteen.id or not food.is_active:
            raise HTTPException(status_code=400, detail="Food item not found in canteen.")
        cat = cat_map.get(food.category_id)
        if not cat or not cat.is_active:
            raise HTTPException(status_code=400, detail=f"{food.name}'s category is currently inactive.")
        if not food.is_available or food.insufficient_ingredients:
            raise HTTPException(status_code=400, detail=f"{food.name} is currently unavailable.")
        if not sched_map.get(food.id, True):
            raise HTTPException(status_code=400, detail=f"{food.name} is outside its scheduled serving hours.")

        recipe = recipes.get(food.id)
        if recipe:
            for req in reqs_by_recipe.get(recipe.id, ()):
                per_unit = (req.quantity_required * Decimal(qty)) / Decimal(max(1, recipe.yield_portions))
                needed_ingredients[req.ingredient_id] = needed_ingredients.get(req.ingredient_id, Decimal("0.000")) + per_unit

        variant: Optional[FoodVariant] = None
        unit_price = food.base_price
        if spec.get("variant_id"):
            variant = db.get(FoodVariant, UUID(str(spec["variant_id"])))
            if not variant or variant.food_item_id != food.id or not variant.is_available:
                raise HTTPException(status_code=400, detail=f"Variant for {food.name} is unavailable.")
            unit_price = variant.absolute_price if variant.absolute_price is not None else (food.base_price + variant.price_delta)
        unit_price = _q2(unit_price)

        _validate_food_customizations(
            food,
            spice_level=spec.get("spice_level"),
            sugar_level=spec.get("sugar_level"),
            removed_ingredients=spec.get("removed_ingredients") or [],
        )
        addon_per_unit = Decimal("0.00")
        cust_dicts: list[dict] = []
        for ad in spec.get("addons") or []:
            ad_id = UUID(str(ad["addon_id"]))
            ad_qty = int(ad.get("quantity", 1))
            link = db.scalar(select(FoodItemAddon).where(FoodItemAddon.food_item_id == food.id, FoodItemAddon.addon_id == ad_id))
            addon = db.get(FoodAddon, ad_id)
            if not link or not addon or not addon.is_available or ad_qty > link.max_quantity:
                raise HTTPException(status_code=400, detail="Invalid or unavailable add-on.")
            lt = _q2(addon.price * ad_qty)
            addon_per_unit += lt
            cust_dicts.append(
                {
                    "addon_id": addon.id,
                    "customization_type": "addon",
                    "option_name": addon.name,
                    "option_value": f"x{ad_qty}",
                    "quantity": ad_qty,
                    "unit_price": addon.price,
                    "total_price": lt,
                }
            )
        line_sub = _q2((unit_price + addon_per_unit) * qty)
        subtotal += line_sub
        max_prep = max(max_prep, food.prep_time_minutes)
        prepared.append((food, variant, qty, unit_price, addon_per_unit, line_sub, spec.get("special_instructions"), cust_dicts))

    requested_qty_by_food: dict[UUID, int] = {}
    for s in line_specs:
        fid_s = UUID(str(s["food_item_id"]))
        requested_qty_by_food[fid_s] = requested_qty_by_food.get(fid_s, 0) + int(s.get("quantity", 1))
    for fid_s, req_tot in requested_qty_by_food.items():
        f_chk = food_map.get(fid_s)
        if f_chk and f_chk.available_portions is not None:
            if f_chk.available_portions <= 0:
                raise HTTPException(status_code=400, detail=f"{f_chk.name} is sold out.")
            if req_tot > f_chk.available_portions:
                raise HTTPException(status_code=400, detail=f"Only {f_chk.available_portions} left of {f_chk.name}.")

    # No stock reservation at checkout: stock is deducted atomically only upon payment confirmation.
    total_amount = _q2(subtotal)
    now = datetime.now(timezone.utc)
    is_guest = user_id is None
    raw_guest_token, guest_token_hash = generate_guest_access_token() if is_guest else (None, None)

    order_bdate, order_seq, order_number = allocate_daily_order_number(db)
    order = Order(
        order_number=order_number,
        business_date=order_bdate,
        daily_order_sequence=order_seq,
        canteen_id=canteen.id,
        customer_id=user_id,
        is_guest=is_guest,
        guest_name=guest_name.strip() if guest_name else None,
        guest_phone=guest_phone.strip() if guest_phone else None,
        guest_email=guest_email.strip() if guest_email else None,
        guest_access_token_hash=guest_token_hash,
        order_type=order_type,
        order_channel="web",
        status="PAYMENT_PENDING",
        payment_status="PENDING",
        payment_method="custom_qr",
        subtotal_amount=total_amount,
        discount_amount=Decimal("0.00"),
        tax_amount=Decimal("0.00"),
        total_amount=total_amount,
        estimated_prep_minutes=max(eta, max_prep),
        estimated_pickup_at=now + timedelta(minutes=max(eta, max_prep)),
        notes=notes,
    )
    db.add(order)
    db.flush()

    for food, variant, qty, unit_p, addon_u, line_sub, instr, custs in prepared:
        oi = OrderItem(
            order_id=order.id,
            food_item_id=food.id,
            variant_id=variant.id if variant else None,
            station_id=getattr(food, "station_id", None),
            prep_status="PENDING",
            item_name=food.name,
            variant_name=variant.name if variant else None,
            quantity=qty,
            unit_price=unit_p,
            addon_total_per_unit=addon_u,
            line_subtotal=line_sub,
            tax_amount=Decimal("0.00"),
            line_total=line_sub,
            special_instructions=instr,
        )
        db.add(oi)
        db.flush()
        for c in custs:
            db.add(OrderItemCustomization(order_item_id=oi.id, **c))

    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status="CREATED",
            to_status="PAYMENT_PENDING",
            changed_by_user_id=user_id,
            reason="Order created for Custom Dynamic UPI QR payment",
        )
    )

    merchant_ref = generate_merchant_reference(order.order_number)
    payment = CustomQRPayment(
        order_id=order.id,
        student_id=user_id,
        canteen_id=canteen.id,
        provider_name=active_provider.provider_name,
        environment=cfg.environment,
        merchant_id=(settings.CUSTOM_QR_MERCHANT_ID or None),
        merchant_reference=merchant_ref,
        idempotency_key=scoped_idem,
        single_use=cfg.supports_single_use,
        amount=total_amount,
        currency=cfg.currency,
        status="CREATED",
        refund_status="NONE" if active_provider.supports_refunds else "UNAVAILABLE",
    )
    db.add(payment)
    db.flush()

    _generate_qr_attempt(
        db,
        order=order,
        payment=payment,
        active_provider=active_provider,
        actor_user_id=user_id,
        ip_address=ip_address,
        is_retry=False,
    )

    if cart:
        cart.status = "converted"

    notify_custom_qr_event(
        db,
        order,
        event_type="custom_qr_payment_initiated",
        title=f"Complete UPI Payment • {order.order_number}",
        message=f"Scan your dynamic UPI QR to pay ₹{total_amount:.2f} for order {order.order_number}.",
        priority="normal",
    )
    db.commit()
    return {
        "order_id": str(order.id),
        "order_number": order.order_number,
        "guest_access_token": raw_guest_token,
        "payment": serialize_custom_qr_payment(db, payment, order=order),
        "idempotent_replay": False,
    }


def regenerate_qr_for_order(
    db: Session,
    *,
    order_id: UUID,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
    ip_address: Optional[str] = None,
    provider: Optional[CustomQRProvider] = None,
) -> dict[str, Any]:
    order = get_order_locked(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    _authorize_student_or_staff(
        order,
        user_id=user_id,
        is_staff=is_staff,
        staff_canteen_id=staff_canteen_id,
        guest_access_token=guest_access_token,
    )
    payment = get_payment_by_order_id(db, order.id, for_update=True)
    if not payment:
        raise HTTPException(status_code=404, detail="No Custom Dynamic UPI QR payment found for this order.")
    if payment.status == "SUCCESS" or order.payment_status == "CONFIRMED":
        raise HTTPException(status_code=409, detail="Order payment is already verified and confirmed.")
    if order.status in ("CANCELLED", "REJECTED"):
        raise HTTPException(status_code=409, detail=f"Cannot generate a QR for a {order.status} order.")

    active_provider = provider or get_custom_qr_provider()
    _generate_qr_attempt(
        db,
        order=order,
        payment=payment,
        active_provider=active_provider,
        actor_user_id=user_id,
        ip_address=ip_address,
        is_retry=True,
    )
    db.commit()
    for pr_id in db.info.pop("_pending_guest_refund_ids", []):
        from app.services.refund_service import dispatch_guest_pending_refund

        dispatch_guest_pending_refund(db, pr_id)
    return serialize_custom_qr_payment(db, payment, order=order)


def verify_and_sync_payment_status(
    db: Session,
    *,
    order_id: UUID,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
    ip_address: Optional[str] = None,
    provider: Optional[CustomQRProvider] = None,
) -> dict[str, Any]:
    """Query the provider's authoritative status API and verify all claims before confirming."""
    order = get_order_locked(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    _authorize_student_or_staff(
        order,
        user_id=user_id,
        is_staff=is_staff,
        staff_canteen_id=staff_canteen_id,
        guest_access_token=guest_access_token,
    )
    payment = get_payment_by_order_id(db, order.id, for_update=True)
    if not payment:
        raise HTTPException(status_code=404, detail="No Custom Dynamic UPI QR payment found for this order.")

    if payment.status == "SUCCESS":
        return serialize_custom_qr_payment(db, payment, order=order)

    now = datetime.now(timezone.utc)
    exp = payment.expires_at
    if exp and exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp and exp <= now and payment.status in ("CREATED", "PENDING"):
        payment.status = assert_valid_transition(payment.status, "EXPIRED")
        record_custom_qr_audit(
            db,
            action="payment.expired_detected",
            custom_qr_payment_id=payment.id,
            order_id=order.id,
            actor_user_id=user_id,
            previous_status="PENDING",
            new_status="EXPIRED",
            ip_address=ip_address,
        )

    active_provider = provider or get_custom_qr_provider()
    try:
        prov_status = active_provider.verify_payment(payment.provider_payment_reference or payment.merchant_reference)
    except CustomQRError:
        db.commit()
        raise

    record_transaction(
        db,
        payment=payment,
        transaction_type="status_check",
        status=prov_status.status.value,
        source="staff" if is_staff else "student",
        amount=prov_status.amount,
        currency=prov_status.currency,
        provider_transaction_reference=prov_status.provider_transaction_reference,
        raw_summary_sanitized=prov_status.raw_sanitized,
    )

    if prov_status.status == CustomQRPaymentStatus.SUCCESS:
        try:
            verify_payment_claims(
                payment=payment,
                order=order,
                reported_merchant_reference=prov_status.merchant_reference,
                reported_amount=prov_status.amount,
                reported_currency=prov_status.currency,
                reported_merchant_id=prov_status.merchant_id,
                reported_status=prov_status.status,
                reported_provider_tx_ref=prov_status.provider_transaction_reference,
            )
        except CustomQRVerificationError as exc:
            mark_payment_review_required(
                db,
                payment=payment,
                order=order,
                reason=exc.message,
                discrepancy_type=exc.discrepancy_type or "amount_mismatch",
                provider_amount=prov_status.amount,
                provider_tx_ref=prov_status.provider_transaction_reference,
                provider_status=prov_status.status.value,
                source="status_check",
                actor_user_id=user_id,
            )
            db.commit()
            return serialize_custom_qr_payment(db, payment, order=order)

        finalize_verified_custom_qr_payment(
            db,
            order=order,
            payment=payment,
            provider_transaction_reference=prov_status.provider_transaction_reference or "",
            verified_at=prov_status.paid_at or now,
            source="status_check",
            actor_user_id=user_id,
            raw_summary=prov_status.raw_sanitized,
        )
    elif prov_status.status == CustomQRPaymentStatus.FAILED and payment.status not in ("SUCCESS", "REFUNDED"):
        payment.status = assert_valid_transition(payment.status, "FAILED")
        payment.failure_code = prov_status.failure_code
        payment.failure_reason = (prov_status.failure_reason or "Payment failed at provider")[:255]
        order.payment_status = "FAILED"
    elif prov_status.status == CustomQRPaymentStatus.EXPIRED and payment.status not in ("SUCCESS", "REFUNDED"):
        payment.status = assert_valid_transition(payment.status, "EXPIRED")
    elif prov_status.status == CustomQRPaymentStatus.PROCESSING and payment.status in ("CREATED", "PENDING"):
        payment.status = assert_valid_transition(payment.status, "PROCESSING")

    db.commit()
    for pr_id in db.info.pop("_pending_guest_refund_ids", []):
        from app.services.refund_service import dispatch_guest_pending_refund

        dispatch_guest_pending_refund(db, pr_id)
    return serialize_custom_qr_payment(db, payment, order=order)


def cancel_open_payment(
    db: Session,
    *,
    order_id: UUID,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    guest_access_token: Optional[str] = None,
    ip_address: Optional[str] = None,
    provider: Optional[CustomQRProvider] = None,
) -> dict[str, Any]:
    order = get_order_locked(db, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    _authorize_student_or_staff(
        order,
        user_id=user_id,
        is_staff=is_staff,
        guest_access_token=guest_access_token,
    )
    payment = get_payment_by_order_id(db, order.id, for_update=True)
    if not payment:
        raise HTTPException(status_code=404, detail="No Custom Dynamic UPI QR payment found.")
    if payment.status == "SUCCESS":
        raise HTTPException(status_code=409, detail="Cannot cancel a verified successful payment.")

    active_provider = provider or get_custom_qr_provider()
    try:
        active_provider.expire_payment(payment.provider_payment_reference or payment.merchant_reference)
    except CustomQRError:
        pass

    prev = payment.status
    payment.status = assert_valid_transition(prev, "CANCELLED")
    payment.cancelled_at = datetime.now(timezone.utc)
    open_att = get_active_attempt(db, payment.id, for_update=True)
    if open_att:
        open_att.is_active = False
        open_att.status = "CANCELLED"
    record_transaction(
        db,
        payment=payment,
        transaction_type="cancel",
        status="CANCELLED",
        source="staff" if is_staff else "student",
    )
    record_custom_qr_audit(
        db,
        action="payment.cancelled",
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        actor_user_id=user_id,
        previous_status=prev,
        new_status="CANCELLED",
        ip_address=ip_address,
    )
    db.commit()
    for pr_id in db.info.pop("_pending_guest_refund_ids", []):
        from app.services.refund_service import dispatch_guest_pending_refund

        dispatch_guest_pending_refund(db, pr_id)
    return serialize_custom_qr_payment(db, payment, order=order)


def get_payment_for_order_number(
    db: Session,
    *,
    order_number: str,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
) -> dict[str, Any]:
    order = get_order_by_number(db, order_number)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found.")
    _authorize_student_or_staff(
        order,
        user_id=user_id,
        is_staff=is_staff,
        staff_canteen_id=staff_canteen_id,
        guest_access_token=guest_access_token,
    )
    payment = get_payment_by_order_id(db, order.id)
    if not payment:
        raise HTTPException(status_code=404, detail="No Custom Dynamic UPI QR payment found for this order.")
    return serialize_custom_qr_payment(db, payment, order=order)


def get_admin_analytics_summary(db: Session, *, canteen_id: Optional[UUID] = None) -> dict[str, Any]:
    stmt = select(CustomQRPayment)
    if canteen_id:
        stmt = stmt.where(CustomQRPayment.canteen_id == canteen_id)
    payments = list(db.scalars(stmt).all())

    tz = get_college_tz()
    now_ist = datetime.now(tz)
    today_date = now_ist.date()
    month_key = (now_ist.year, now_ist.month)

    total = len(payments)
    success = failed = pending = expired = review = refunded = 0
    daily_rev = Decimal("0.00")
    monthly_rev = Decimal("0.00")
    refund_total = Decimal("0.00")

    for p in payments:
        st = p.status.upper()
        if st == "SUCCESS":
            success += 1
        elif st == "FAILED":
            failed += 1
        elif st in ("CREATED", "PENDING", "PROCESSING"):
            pending += 1
        elif st == "EXPIRED":
            expired += 1
        elif st == "REVIEW_REQUIRED":
            review += 1
        elif st in ("REFUNDED", "REFUND_PENDING"):
            refunded += 1

        if st in ("SUCCESS", "REFUND_PENDING", "REFUNDED") and p.verified_at:
            v_ist = p.verified_at.astimezone(tz) if p.verified_at.tzinfo else p.verified_at.replace(tzinfo=timezone.utc).astimezone(tz)
            if v_ist.date() == today_date:
                daily_rev += p.amount
            if (v_ist.year, v_ist.month) == month_key:
                monthly_rev += p.amount
        refund_total += p.refunded_amount or Decimal("0.00")

    finished = success + failed
    success_rate = round((success / finished) * 100, 1) if finished > 0 else 0.0
    failure_rate = round((failed / finished) * 100, 1) if finished > 0 else 0.0
    cfg = evaluate_custom_qr_configuration(settings)
    last_tx_at = get_last_successful_payment_at(db)

    return {
        "total_transactions": total,
        "successful_transactions": success,
        "pending_transactions": pending,
        "failed_transactions": failed,
        "expired_transactions": expired,
        "review_required_transactions": review,
        "refund_transactions": refunded,
        "daily_revenue": f"{_q2(daily_rev):.2f}",
        "monthly_revenue": f"{_q2(monthly_rev):.2f}",
        "refund_total": f"{_q2(refund_total):.2f}",
        "success_rate_percent": success_rate,
        "failure_rate_percent": failure_rate,
        "last_successful_transaction_at": last_tx_at.isoformat() if last_tx_at else None,
        "configuration": cfg.to_public_dict(),
    }


def run_provider_connection_probe() -> dict[str, Any]:
    """Safely check provider auth readiness without ever exposing secrets."""
    cfg = evaluate_custom_qr_configuration(settings)
    checked_at = datetime.now(timezone.utc).isoformat()
    if cfg.activation_state not in ("ready", "mock_dev_only"):
        return {
            "ok": False,
            "checked_at": checked_at,
            "activation_state": cfg.activation_state,
            "message": (
                "Custom Dynamic UPI QR is disabled."
                if cfg.activation_state == "disabled"
                else "Awaiting official provider API credentials and documentation."
            ),
            "missing_fields": cfg.missing_fields,
        }
    try:
        res = get_custom_qr_provider().authenticate()
        return {
            "ok": res.authenticated,
            "checked_at": checked_at,
            "activation_state": cfg.activation_state,
            "provider_name": res.provider_name,
            "message": "Provider authentication succeeded.",
        }
    except CustomQRError as exc:
        return {
            "ok": False,
            "checked_at": checked_at,
            "activation_state": cfg.activation_state,
            "message": exc.message,
        }
