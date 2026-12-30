from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.models.college import Canteen
from app.models.menu import FoodAddon, FoodCategory, FoodItem, FoodItemAddon, FoodVariant
from app.models.order import Cart, CartItem, CartItemCustomization, Order
from app.models.promotion import Coupon, CouponRedemption
from app.schemas.order import (
    CartCustomizationOut,
    CartItemAddIn,
    CartItemOut,
    CartItemUpdateIn,
    CartSummaryOut,
)
from app.services.college_service import compute_canteen_live_status
from app.services.menu_service import compute_schedule_availability_map


def _quantize(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"))


def get_active_cart(
    db: Session,
    canteen_id: UUID,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
    create_if_missing: bool = False,
) -> Optional[Cart]:
    if not user_id and not guest_session_id:
        raise HTTPException(status_code=400, detail="Either user session or X-Guest-Session-ID header is required")

    stmt = (
        select(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.customizations))
        .where(Cart.canteen_id == canteen_id, Cart.status == "active")
    )
    if user_id:
        stmt = stmt.where(Cart.user_id == user_id)
    else:
        stmt = stmt.where(Cart.guest_session_id == guest_session_id, Cart.user_id.is_(None))
    cart = db.scalar(stmt)
    if not cart and create_if_missing:
        cart = Cart(
            user_id=user_id,
            guest_session_id=guest_session_id if not user_id else None,
            canteen_id=canteen_id,
            status="active",
        )
        db.add(cart)
        db.flush()
    return cart


def calculate_cart_summary(
    db: Session,
    canteen_id: UUID,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
) -> CartSummaryOut:
    canteen = db.get(Canteen, canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Canteen not found")

    is_open, crowd, eta, active_count = compute_canteen_live_status(db, canteen)
    has_capacity = not (canteen.auto_throttle_enabled and active_count >= canteen.max_concurrent_orders)
    validation_errors: list[str] = []
    if not is_open:
        validation_errors.append("Selected canteen is currently closed or paused.")
    if not has_capacity:
        validation_errors.append("Canteen is currently at maximum concurrent order capacity.")

    cart = get_active_cart(db, canteen_id, user_id=user_id, guest_session_id=guest_session_id, create_if_missing=False)
    if not cart:
        return CartSummaryOut(
            cart_id=None,
            canteen_id=canteen.id,
            canteen_name=canteen.name,
            coupon_code=None,
            items=[],
            subtotal_amount=Decimal("0.00"),
            discount_amount=Decimal("0.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("0.00"),
            is_canteen_open=is_open,
            has_capacity=has_capacity,
            estimated_prep_minutes=eta,
            validation_errors=validation_errors,
        )

    items_out: list[CartItemOut] = []
    subtotal = Decimal("0.00")

    food_ids = list({ci.food_item_id for ci in cart.items})
    variant_ids = list({ci.variant_id for ci in cart.items if ci.variant_id})
    addon_ids = list({c.addon_id for ci in cart.items for c in ci.customizations if c.customization_type == "addon" and c.addon_id})
    food_map = {f.id: f for f in db.scalars(select(FoodItem).where(FoodItem.id.in_(food_ids))).all()} if food_ids else {}
    cat_ids = list({f.category_id for f in food_map.values()})
    cat_map = {c.id: c for c in db.scalars(select(FoodCategory).where(FoodCategory.id.in_(cat_ids))).all()} if cat_ids else {}
    variant_map = {v.id: v for v in db.scalars(select(FoodVariant).where(FoodVariant.id.in_(variant_ids))).all()} if variant_ids else {}
    addon_map = {a.id: a for a in db.scalars(select(FoodAddon).where(FoodAddon.id.in_(addon_ids))).all()} if addon_ids else {}
    sched_map = compute_schedule_availability_map(db, food_ids, food_items_map=food_map)

    # Sum quantities across ALL cart lines per food_item_id for combined portion validation
    total_qty_by_food: dict[UUID, int] = {}
    for ci in cart.items:
        total_qty_by_food[ci.food_item_id] = total_qty_by_food.get(ci.food_item_id, 0) + int(ci.quantity or 0)
    portion_error_reported: set[UUID] = set()

    for ci in cart.items:
        food = food_map.get(ci.food_item_id)
        if not food or not food.is_active or food.canteen_id != canteen.id:
            validation_errors.append("One or more items in your cart are no longer active.")
            continue
        cat = cat_map.get(food.category_id)
        if not cat or not cat.is_active:
            validation_errors.append(f"{food.name} belongs to an inactive category.")
        if not food.is_available or food.insufficient_ingredients:
            validation_errors.append(f"{food.name} is currently unavailable.")
        if food.available_portions is not None and food.id not in portion_error_reported:
            if food.available_portions <= 0:
                validation_errors.append(f"{food.name} is sold out.")
                portion_error_reported.add(food.id)
            elif total_qty_by_food.get(food.id, 0) > food.available_portions:
                validation_errors.append(
                    f"Only {food.available_portions} left of {food.name} (you have {total_qty_by_food[food.id]} in your cart)."
                )
                portion_error_reported.add(food.id)
        if not sched_map.get(food.id, True):
            validation_errors.append(f"{food.name} is outside its scheduled serving hours or validity period.")

        unit_price = food.base_price
        variant_name = None
        if ci.variant_id:
            var = variant_map.get(ci.variant_id)
            if not var or var.food_item_id != food.id or not var.is_available:
                validation_errors.append(f"Selected variant for {food.name} is unavailable.")
            else:
                variant_name = var.name
                unit_price = var.absolute_price if var.absolute_price is not None else (food.base_price + var.price_delta)
        unit_price = _quantize(unit_price)

        addon_per_unit = Decimal("0.00")
        cust_outs: list[CartCustomizationOut] = []
        for cust in ci.customizations:
            if cust.customization_type == "addon" and cust.addon_id:
                addon = addon_map.get(cust.addon_id)
                if addon and addon.is_available:
                    line_addon_total = _quantize(addon.price * cust.quantity)
                    addon_per_unit += line_addon_total
                    cust_outs.append(
                        CartCustomizationOut(
                            customization_type="addon",
                            addon_id=addon.id,
                            option_name=addon.name,
                            option_value=f"x{cust.quantity}",
                            quantity=cust.quantity,
                            unit_price=addon.price,
                            total_price=line_addon_total,
                        )
                    )
            else:
                cust_outs.append(
                    CartCustomizationOut(
                        customization_type=cust.customization_type,
                        addon_id=None,
                        option_name=cust.option_name,
                        option_value=cust.option_value,
                        quantity=cust.quantity,
                        unit_price=Decimal("0.00"),
                        total_price=Decimal("0.00"),
                    )
                )

        line_sub = _quantize((unit_price + addon_per_unit) * ci.quantity)
        subtotal += line_sub
        items_out.append(
            CartItemOut(
                id=ci.id,
                food_item_id=food.id,
                item_name=food.name,
                variant_id=ci.variant_id,
                variant_name=variant_name,
                quantity=ci.quantity,
                unit_price=unit_price,
                addon_total_per_unit=addon_per_unit,
                line_subtotal=line_sub,
                special_instructions=ci.special_instructions,
                available_portions=food.available_portions,
                customizations=cust_outs,
            )
        )

    # Active pricing policy: exact listed prices only.
    # No discounts, no promotional coupons, and no additional checkout taxes/charges.
    # Ignore any legacy coupon_code lingering on historical carts.
    discount = Decimal("0.00")
    tax = Decimal("0.00")
    subtotal = _quantize(subtotal)
    total = subtotal

    return CartSummaryOut(
        cart_id=cart.id,
        canteen_id=canteen.id,
        canteen_name=canteen.name,
        coupon_code=None,
        coupon_valid=True,
        coupon_message=None,
        items=items_out,
        subtotal_amount=subtotal,
        discount_amount=discount,
        tax_amount=tax,
        total_amount=total,
        is_canteen_open=is_open,
        has_capacity=has_capacity,
        estimated_prep_minutes=eta,
        validation_errors=validation_errors,
    )


def evaluate_coupon_discount(
    db: Session,
    *,
    coupon_code: str,
    canteen_id: UUID,
    line_items: list[dict],
    subtotal: Decimal,
    user_id: Optional[UUID] = None,
    raise_on_invalid: bool = True,
) -> dict:
    msg = "Discounts and promotional coupon codes are disabled. All items are billed at exact listed prices."
    if raise_on_invalid:
        raise HTTPException(status_code=400, detail=msg)
    return {
        "valid": False,
        "code": (coupon_code or "").strip().upper(),
        "discount_amount": Decimal("0.00"),
        "message": msg,
        "coupon": None,
    }


def apply_coupon_to_cart(
    db: Session,
    *,
    canteen_id: UUID,
    coupon_code: str,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
) -> CartSummaryOut:
    raise HTTPException(
        status_code=400,
        detail="Discounts and promotional coupon codes are disabled. All items are billed at exact listed prices.",
    )


def remove_coupon_from_cart(
    db: Session,
    *,
    canteen_id: UUID,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
) -> CartSummaryOut:
    cart = get_active_cart(db, canteen_id, user_id=user_id, guest_session_id=guest_session_id, create_if_missing=False)
    if cart and cart.coupon_code:
        cart.coupon_code = None
        db.commit()
    return calculate_cart_summary(db, canteen_id, user_id=user_id, guest_session_id=guest_session_id)


def _validate_food_customizations(
    food: FoodItem,
    *,
    spice_level: Optional[str] = None,
    sugar_level: Optional[str] = None,
    removed_ingredients: Optional[list[str]] = None,
) -> None:
    """Validate optional customization selections against configured item choices when present."""
    if spice_level and isinstance(food.spice_levels, list) and len(food.spice_levels) > 0:
        allowed = {str(v).strip().lower() for v in food.spice_levels if str(v).strip()}
        if allowed and spice_level.strip().lower() not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid spice level '{spice_level}' for {food.name}. Allowed: {', '.join(str(v) for v in food.spice_levels)}",
            )
    if sugar_level and isinstance(food.sugar_levels, list) and len(food.sugar_levels) > 0:
        allowed = {str(v).strip().lower() for v in food.sugar_levels if str(v).strip()}
        if allowed and sugar_level.strip().lower() not in allowed:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid sugar level '{sugar_level}' for {food.name}. Allowed: {', '.join(str(v) for v in food.sugar_levels)}",
            )
    if removed_ingredients and isinstance(food.removable_ingredients, list) and len(food.removable_ingredients) > 0:
        allowed = {str(v).strip().lower() for v in food.removable_ingredients if str(v).strip()}
        if allowed:
            for rem in removed_ingredients:
                if rem and rem.strip().lower() not in allowed:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Ingredient '{rem}' cannot be removed from {food.name}",
                    )


def add_item_to_cart(
    db: Session,
    payload: CartItemAddIn,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
) -> CartSummaryOut:
    canteen = db.get(Canteen, payload.canteen_id)
    if not canteen or not canteen.is_active:
        raise HTTPException(status_code=404, detail="Selected canteen is unavailable")
    is_open, _, _, _ = compute_canteen_live_status(db, canteen)
    if not is_open:
        raise HTTPException(status_code=400, detail="Canteen is currently closed, paused, or on holiday")

    food = db.get(FoodItem, payload.food_item_id)
    if not food or food.canteen_id != payload.canteen_id or not food.is_active:
        raise HTTPException(status_code=404, detail="Food item not found in selected canteen")
    cat = db.get(FoodCategory, food.category_id)
    if not cat or not cat.is_active:
        raise HTTPException(status_code=400, detail=f"{food.name}'s category is currently unavailable")
    if not food.is_available or food.insufficient_ingredients:
        raise HTTPException(status_code=400, detail=f"{food.name} is currently unavailable")
    avail_stock = food.available_stock
    if avail_stock is not None and avail_stock <= 0:
        raise HTTPException(
            status_code=409,
            detail=f"Sorry! This item has just sold out. Please update your cart. ({food.name})",
        )
    if not compute_schedule_availability_map(db, [food.id], food_items_map={food.id: food}).get(food.id, True):
        raise HTTPException(status_code=400, detail=f"{food.name} is not available in the current menu schedule or validity window")

    _validate_food_customizations(
        food,
        spice_level=payload.spice_level,
        sugar_level=payload.sugar_level,
        removed_ingredients=payload.removed_ingredients,
    )

    if payload.variant_id:
        var = db.get(FoodVariant, payload.variant_id)
        if not var or var.food_item_id != food.id or not var.is_available:
            raise HTTPException(status_code=400, detail="Invalid or unavailable variant selected")

    cart = get_active_cart(db, payload.canteen_id, user_id=user_id, guest_session_id=guest_session_id, create_if_missing=True)
    if avail_stock is not None:
        existing_qty = sum(
            int(existing_ci.quantity or 0)
            for existing_ci in (cart.items or [])
            if existing_ci.food_item_id == food.id
        )
        if existing_qty + int(payload.quantity) > avail_stock:
            raise HTTPException(
                status_code=400,
                detail=f"Only {avail_stock} left of {food.name} (already {existing_qty} in cart).",
            )
    ci = CartItem(
        cart_id=cart.id,
        food_item_id=food.id,
        variant_id=payload.variant_id,
        quantity=payload.quantity,
        special_instructions=payload.special_instructions,
    )
    db.add(ci)
    db.flush()

    if payload.spice_level:
        db.add(CartItemCustomization(cart_item_id=ci.id, customization_type="spice", option_name="Spice Level", option_value=payload.spice_level))
    if payload.sugar_level:
        db.add(CartItemCustomization(cart_item_id=ci.id, customization_type="sugar", option_name="Sugar Level", option_value=payload.sugar_level))
    for rem in payload.removed_ingredients:
        db.add(CartItemCustomization(cart_item_id=ci.id, customization_type="remove_ingredient", option_name="Remove", option_value=rem))

    for ad in payload.addons:
        link = db.scalar(select(FoodItemAddon).where(FoodItemAddon.food_item_id == food.id, FoodItemAddon.addon_id == ad.addon_id))
        addon = db.get(FoodAddon, ad.addon_id)
        if not link or not addon or not addon.is_available:
            raise HTTPException(status_code=400, detail="Invalid or unavailable add-on selected")
        if ad.quantity > link.max_quantity:
            raise HTTPException(status_code=400, detail=f"Maximum {link.max_quantity} allowed for {addon.name}")
        db.add(
            CartItemCustomization(
                cart_item_id=ci.id,
                customization_type="addon",
                addon_id=addon.id,
                option_name=addon.name,
                option_value=f"x{ad.quantity}",
                quantity=ad.quantity,
            )
        )

    db.commit()
    db.expire_all()
    return calculate_cart_summary(db, payload.canteen_id, user_id=user_id, guest_session_id=guest_session_id)


def update_cart_item(
    db: Session,
    cart_item_id: UUID,
    payload: CartItemUpdateIn,
    user_id: Optional[UUID] = None,
    guest_session_id: Optional[str] = None,
) -> CartSummaryOut:
    ci = db.get(CartItem, cart_item_id)
    if not ci:
        raise HTTPException(status_code=404, detail="Cart item not found")
    cart = db.get(Cart, ci.cart_id)
    if not cart or cart.status != "active":
        raise HTTPException(status_code=403, detail="Not authorized for this cart")
    if user_id is not None:
        if cart.user_id != user_id:
            raise HTTPException(status_code=403, detail="Not authorized for this cart")
    else:
        if cart.user_id is not None or not guest_session_id or cart.guest_session_id != guest_session_id:
            raise HTTPException(status_code=403, detail="Not authorized for this cart")

    if payload.quantity == 0:
        canteen_id = cart.canteen_id
        db.delete(ci)
        db.commit()
        db.expire_all()
        return calculate_cart_summary(db, canteen_id, user_id=user_id, guest_session_id=guest_session_id)

    food = db.get(FoodItem, ci.food_item_id)
    if not food or food.canteen_id != cart.canteen_id or not food.is_active:
        raise HTTPException(status_code=400, detail="Food item is no longer active")
    cat = db.get(FoodCategory, food.category_id)
    if not cat or not cat.is_active:
        raise HTTPException(status_code=400, detail=f"{food.name}'s category is currently unavailable")
    if not food.is_available or food.insufficient_ingredients:
        raise HTTPException(status_code=400, detail=f"{food.name} is currently unavailable")
    avail_stock_upd = food.available_stock
    if avail_stock_upd is not None and avail_stock_upd <= 0:
        raise HTTPException(
            status_code=409,
            detail=f"Sorry! This item has just sold out. Please update your cart. ({food.name})",
        )
    if not compute_schedule_availability_map(db, [food.id], food_items_map={food.id: food}).get(food.id, True):
        raise HTTPException(status_code=400, detail=f"{food.name} is outside its scheduled serving hours or validity period")

    if payload.quantity is not None:
        if avail_stock_upd is not None:
            other_qty = int(
                db.scalar(
                    select(func.coalesce(func.sum(CartItem.quantity), 0)).where(
                        CartItem.cart_id == cart.id,
                        CartItem.food_item_id == food.id,
                        CartItem.id != ci.id,
                    )
                )
                or 0
            )
            if other_qty + int(payload.quantity) > avail_stock_upd:
                raise HTTPException(
                    status_code=400,
                    detail=f"Only {avail_stock_upd} left of {food.name} (other cart lines have {other_qty}).",
                )
        ci.quantity = payload.quantity
    if payload.variant_id is not None:
        var = db.get(FoodVariant, payload.variant_id)
        if not var or var.food_item_id != ci.food_item_id or not var.is_available:
            raise HTTPException(status_code=400, detail="Invalid or unavailable variant selected")
        ci.variant_id = payload.variant_id
    if payload.special_instructions is not None:
        ci.special_instructions = payload.special_instructions

    if any(
        x is not None
        for x in (payload.spice_level, payload.sugar_level, payload.removed_ingredients, payload.addons)
    ):
        _validate_food_customizations(
            food,
            spice_level=payload.spice_level,
            sugar_level=payload.sugar_level,
            removed_ingredients=payload.removed_ingredients,
        )
        for old in list(ci.customizations):
            db.delete(old)
        db.flush()
        if payload.spice_level:
            db.add(CartItemCustomization(cart_item_id=ci.id, customization_type="spice", option_name="Spice Level", option_value=payload.spice_level))
        if payload.sugar_level:
            db.add(CartItemCustomization(cart_item_id=ci.id, customization_type="sugar", option_name="Sugar Level", option_value=payload.sugar_level))
        for rem in (payload.removed_ingredients or []):
            db.add(CartItemCustomization(cart_item_id=ci.id, customization_type="remove_ingredient", option_name="Remove", option_value=rem))
        for ad in (payload.addons or []):
            link = db.scalar(select(FoodItemAddon).where(FoodItemAddon.food_item_id == ci.food_item_id, FoodItemAddon.addon_id == ad.addon_id))
            addon = db.get(FoodAddon, ad.addon_id)
            if not link or not addon or not addon.is_available:
                raise HTTPException(status_code=400, detail="Invalid or unavailable add-on selected")
            if ad.quantity > link.max_quantity:
                raise HTTPException(status_code=400, detail=f"Maximum {link.max_quantity} allowed for {addon.name}")
            db.add(
                CartItemCustomization(
                    cart_item_id=ci.id,
                    customization_type="addon",
                    addon_id=addon.id,
                    option_name=addon.name,
                    option_value=f"x{ad.quantity}",
                    quantity=ad.quantity,
                )
            )

    db.commit()
    db.expire_all()
    return calculate_cart_summary(db, cart.canteen_id, user_id=user_id, guest_session_id=guest_session_id)
