"""Comprehensive concurrency, stock reservation, expiry, and automatic refund tests.

Verifies actual database rows across ALL required scenarios:
1. 100 simultaneous purchase attempts for Tea = 1 -> exactly 1 reservation, <= 1 order, 1 token, stock = 0
2. 100 simultaneous users purchasing last 10 items -> exactly 10 reservations, 10 distinct tokens, stock = 0
3. Multiple items in one order (atomic all-or-nothing rollback when one item is short)
4. Two users purchasing different items simultaneously (both succeed)
5. Payment gateway timeout during checkout -> compensating release, reserved_quantity = 0
6. Duplicate payment webhook / verify replay -> single pickup token, single stock deduction
7. Delayed payment capture after expiry & stock sold out -> automatic refund, 0 tokens, PAYMENT_EXCEPTION
8. Reservation expiration (unpaid released vs captured/in-flight NOT blindly released)
9. Concurrent cancellation -> idempotent release, reserved_quantity never negative
10. Refund gateway failure & idempotent retry -> REFUND_FAILED + alert -> retry succeeds
11. Server restart / recovery sweep -> stale reservations released & failed refunds retried
12. Admin monitoring APIs & RBAC -> student 403, admin 200 with accurate counts & timeline
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from app.integrations.razorpay_client import razorpay_gateway
from app.models.college import Canteen
from app.models.menu import FoodCategory, FoodItem
from app.models.order import Order
from app.models.payment import Payment, PickupToken
from app.models.stock_reservation import (
    InventoryTransaction,
    OrderPaymentEvent,
    RefundTransaction,
    ReservationItem,
    StockReservation,
)
from app.models.system import SecurityAlert
from app.schemas.order import CheckoutItemDirectIn, CheckoutRequest
from app.services import order_service, payment_service, stock_reservation_service as srs
from tests.conftest import TestingSessionLocal, login_as, test_engine


def _enable_sqlite_wal() -> None:
    if test_engine.dialect.name == "sqlite":
        with test_engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            conn.exec_driver_sql("PRAGMA busy_timeout=30000")


def _make_item(db: Session, *, name: str, slug: str, stock_quantity: int | None, price: str = "20.00") -> tuple[Canteen, FoodItem]:
    canteen = db.scalar(select(Canteen).order_by(Canteen.name))
    assert canteen is not None
    cat = db.scalar(select(FoodCategory).where(FoodCategory.canteen_id == canteen.id))
    assert cat is not None
    item = FoodItem(
        canteen_id=canteen.id,
        category_id=cat.id,
        name=name,
        slug=slug,
        base_price=Decimal(price),
        is_veg=True,
        is_available=True,
        is_active=True,
        available_portions=stock_quantity,
        reserved_quantity=0,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return canteen, item


def _checkout_direct(canteen_id, item_id, qty=1, idem_key=None, guest_suffix="1"):
    db = TestingSessionLocal()
    try:
        payload = CheckoutRequest(
            canteen_id=canteen_id,
            order_type="pickup",
            order_channel="web",
            payment_method="razorpay",
            use_cart=False,
            idempotency_key=idem_key,
            guest_name=f"Student {guest_suffix}",
            guest_phone=f"+919000{int(guest_suffix) % 1000000:06d}" if guest_suffix.isdigit() else "+919000000001",
            direct_items=[CheckoutItemDirectIn(food_item_id=item_id, quantity=qty)],
            accepted_policy=True,
        )
        out = order_service.checkout_order(
            db,
            payload,
            user_id=None,
            guest_session_id=f"guest-{guest_suffix}",
        )
        return ("ok", out)
    except HTTPException as exc:
        db.rollback()
        return ("http", exc.status_code, exc.detail)
    except Exception as exc:
        db.rollback()
        return ("err", type(exc).__name__, str(exc))
    finally:
        db.close()


def _verify_payment_for_order(db: Session, order_id, payment_id_suffix: str = "1") -> dict:
    order = db.get(Order, order_id)
    pay = db.scalar(select(Payment).where(Payment.order_id == order_id))
    assert order is not None and pay is not None
    rzp_pid = f"pay_test_{payment_id_suffix}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=pay.provider_order_id,
        razorpay_payment_id=rzp_pid,
    )
    from app.schemas.payment import RazorpayVerifyRequest

    return payment_service.verify_razorpay_checkout_payment(
        db,
        RazorpayVerifyRequest(
            order_id=order.id,
            razorpay_order_id=pay.provider_order_id,
            razorpay_payment_id=rzp_pid,
            razorpay_signature=sig,
        ),
    )


def test_100_simultaneous_attempts_for_single_tea(clean_db_and_seed: Session):
    _enable_sqlite_wal()
    canteen, tea = _make_item(clean_db_and_seed, name="Hot Tea", slug="conc-hot-tea", stock_quantity=1, price="15.00")

    results = []
    with ThreadPoolExecutor(max_workers=20) as pool:
        futs = [
            pool.submit(_checkout_direct, canteen.id, tea.id, 1, f"tea1-{i}", str(i))
            for i in range(100)
        ]
        for fut in as_completed(futs):
            results.append(fut.result())

    successes = [r for r in results if r[0] == "ok"]
    conflicts = [r for r in results if r[0] == "http" and r[1] == 409]
    others = [r for r in results if r[0] != "ok" and not (r[0] == "http" and r[1] == 409)]

    assert len(successes) == 1, f"Expected exactly 1 success, got {len(successes)} (others={others[:5]})"
    assert len(conflicts) == 99, f"Expected 99 sold-out 409s, got {len(conflicts)} (others={others[:5]})"
    assert "Sorry! This item has just sold out. Please update your cart." in str(conflicts[0][2])

    winning_order = successes[0][1]

    # Verify DB state BEFORE payment confirmation
    with TestingSessionLocal() as db:
        tea_db = db.get(FoodItem, tea.id)
        assert tea_db.stock_quantity == 1
        assert tea_db.reserved_quantity == 1
        assert tea_db.available_stock == 0
        assert db.scalar(select(func.count(StockReservation.id))) == 1
        assert db.scalar(select(func.count(PickupToken.id))) == 0

        # Confirm winning order payment
        _verify_payment_for_order(db, winning_order.id, "tea-win")

    # Verify DB state AFTER payment confirmation
    with TestingSessionLocal() as db:
        tea_db = db.get(FoodItem, tea.id)
        assert tea_db.stock_quantity == 0
        assert tea_db.reserved_quantity == 0
        assert tea_db.available_stock == 0
        assert db.scalar(select(func.count(PickupToken.id))) == 1
        assert db.scalar(select(func.count(Order.id)).where(Order.status == "PLACED")) == 1
        res_db = db.scalar(select(StockReservation).where(StockReservation.order_id == winning_order.id))
        assert res_db.status == "PAYMENT_SUCCESS"


def test_100_users_purchasing_last_10_items(clean_db_and_seed: Session):
    _enable_sqlite_wal()
    canteen, samosa = _make_item(clean_db_and_seed, name="Crispy Samosa", slug="conc-samosa-10", stock_quantity=10, price="20.00")

    results = []
    with ThreadPoolExecutor(max_workers=20) as pool:
        futs = [
            pool.submit(_checkout_direct, canteen.id, samosa.id, 1, f"sam10-{i}", str(i))
            for i in range(100)
        ]
        for fut in as_completed(futs):
            results.append(fut.result())

    successes = [r for r in results if r[0] == "ok"]
    conflicts = [r for r in results if r[0] == "http" and r[1] == 409]
    assert len(successes) == 10, f"Expected 10 successes, got {len(successes)}"
    assert len(conflicts) == 90, f"Expected 90 conflicts, got {len(conflicts)}"

    with TestingSessionLocal() as db:
        for idx, (_tag, ord_out) in enumerate(successes):
            _verify_payment_for_order(db, ord_out.id, f"sam-{idx}")

    with TestingSessionLocal() as db:
        sam_db = db.get(FoodItem, samosa.id)
        assert sam_db.stock_quantity == 0
        assert sam_db.reserved_quantity == 0
        tokens = db.scalars(select(PickupToken.token_code)).all()
        assert len(tokens) == 10
        assert len(set(tokens)) == 10


def test_multi_item_order_atomic_rollback_and_different_items_concurrent(clean_db_and_seed: Session):
    _enable_sqlite_wal()
    canteen, tea = _make_item(clean_db_and_seed, name="Masala Tea", slug="multi-tea", stock_quantity=1, price="15.00")
    _, coffee = _make_item(clean_db_and_seed, name="Filter Coffee", slug="multi-coffee", stock_quantity=1, price="25.00")

    # Request 1 Tea (available) + 2 Coffee (unavailable) -> entire order rolls back, Tea reserved remains 0!
    with TestingSessionLocal() as db:
        payload = CheckoutRequest(
            canteen_id=canteen.id,
            order_type="pickup",
            order_channel="web",
            payment_method="razorpay",
            use_cart=False,
            guest_name="Alice",
            guest_phone="+919111111111",
            direct_items=[
                CheckoutItemDirectIn(food_item_id=tea.id, quantity=1),
                CheckoutItemDirectIn(food_item_id=coffee.id, quantity=2),
            ],
            accepted_policy=True,
        )
        with pytest.raises(HTTPException) as exc:
            order_service.checkout_order(db, payload, guest_session_id="alice-multi")
        assert exc.value.status_code in (400, 409)
        db.rollback()

    with TestingSessionLocal() as db:
        assert db.get(FoodItem, tea.id).reserved_quantity == 0
        assert db.get(FoodItem, coffee.id).reserved_quantity == 0

    # Two users purchasing different items simultaneously -> both succeed!
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_checkout_direct, canteen.id, tea.id, 1, "diff-tea", "1")
        f2 = pool.submit(_checkout_direct, canteen.id, coffee.id, 1, "diff-coffee", "2")
        r1, r2 = f1.result(), f2.result()
    assert r1[0] == "ok" and r2[0] == "ok"


def test_gateway_timeout_releases_reservation(clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Ginger Tea", slug="gw-timeout-tea", stock_quantity=1, price="15.00")

    with patch.object(razorpay_gateway, "create_order", side_effect=TimeoutError("Razorpay timed out")):
        res = _checkout_direct(canteen.id, tea.id, 1, "gw-to-1", "1")
    assert res[0] == "http" and res[1] == 502

    with TestingSessionLocal() as db:
        tea_db = db.get(FoodItem, tea.id)
        assert tea_db.stock_quantity == 1
        assert tea_db.reserved_quantity == 0
        sr = db.scalar(select(StockReservation))
        assert sr is not None and sr.status == "RELEASED"
        ord_db = db.scalar(select(Order))
        assert ord_db is not None and ord_db.status == "PAYMENT_FAILED"

    # Next student can immediately reserve the released tea!
    res2 = _checkout_direct(canteen.id, tea.id, 1, "gw-to-2", "2")
    assert res2[0] == "ok"


def test_duplicate_webhook_prevents_duplicate_token_and_deduction(clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Cardamom Tea", slug="dup-wh-tea", stock_quantity=5, price="15.00")
    tag, ord_out = _checkout_direct(canteen.id, tea.id, 1, "dup-wh-1", "1")
    assert tag == "ok"

    body = json.dumps({
        "event": "payment.captured",
        "event_id": "evt_dup_1",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_dup_1",
                    "order_id": ord_out.razorpay_order_id,
                    "amount": 1500,
                    "currency": "INR",
                    "method": "upi",
                    "status": "captured",
                }
            }
        },
    }).encode("utf-8")
    sig = razorpay_gateway.compute_test_webhook_signature(raw_body=body)

    for _ in range(5):
        with TestingSessionLocal() as db:
            payment_service.handle_razorpay_webhook(db, body, sig)

    with TestingSessionLocal() as db:
        tea_db = db.get(FoodItem, tea.id)
        assert tea_db.stock_quantity == 4
        assert tea_db.reserved_quantity == 0
        assert db.scalar(select(func.count(PickupToken.id))) == 1
        deduct_txns = db.scalars(
            select(InventoryTransaction).where(
                InventoryTransaction.food_item_id == tea.id,
                InventoryTransaction.transaction_type == "DEDUCT",
            )
        ).all()
        assert len(deduct_txns) == 1


def test_delayed_payment_after_expiry_and_sold_out_triggers_auto_refund(clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Last Tea", slug="late-refund-tea", stock_quantity=1, price="15.00")

    # Student A reserves last Tea
    tag_a, ord_a = _checkout_direct(canteen.id, tea.id, 1, "late-a", "101")
    assert tag_a == "ok"

    # Simulate reservation expiry
    with TestingSessionLocal() as db:
        res_a = db.scalar(select(StockReservation).where(StockReservation.order_id == ord_a.id))
        res_a.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
        stats = srs.release_expired_stock_reservations(db, check_gateway=False)
        assert stats["expired_released"] == 1

    # Student B reserves and pays for the released last Tea -> stock becomes 0!
    tag_b, ord_b = _checkout_direct(canteen.id, tea.id, 1, "late-b", "102")
    assert tag_b == "ok"
    with TestingSessionLocal() as db:
        _verify_payment_for_order(db, ord_b.id, "pay-b-win")

    # Now Student A's delayed payment capture webhook arrives!
    late_body = json.dumps({
        "event": "payment.captured",
        "event_id": "evt_late_a",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_late_a",
                    "order_id": ord_a.razorpay_order_id,
                    "amount": 1500,
                    "currency": "INR",
                    "method": "upi",
                    "status": "captured",
                }
            }
        },
    }).encode("utf-8")
    late_sig = razorpay_gateway.compute_test_webhook_signature(raw_body=late_body)
    with TestingSessionLocal() as db:
        payment_service.handle_razorpay_webhook(db, late_body, late_sig)

    with TestingSessionLocal() as db:
        tea_db = db.get(FoodItem, tea.id)
        assert tea_db.stock_quantity == 0
        assert tea_db.reserved_quantity == 0

        ord_a_db = db.get(Order, ord_a.id)
        assert ord_a_db.status == "PAYMENT_EXCEPTION"
        assert ord_a_db.payment_status == "REFUNDED"
        assert ord_a_db.token_id is None
        assert db.scalar(select(PickupToken).where(PickupToken.order_id == ord_a.id)) is None

        # Student B still has the ONLY valid pickup token!
        assert db.scalar(select(PickupToken).where(PickupToken.order_id == ord_b.id)) is not None

        refund_db = db.scalar(select(RefundTransaction).where(RefundTransaction.order_id == ord_a.id))
        assert refund_db is not None
        assert refund_db.status == "REFUNDED"
        assert refund_db.provider_refund_id is not None
        assert Decimal(str(refund_db.amount)) == Decimal("15.00")


def test_expiry_sweeper_does_not_release_processing_payment(clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Lemon Tea", slug="proc-tea", stock_quantity=1, price="15.00")
    tag, ord_out = _checkout_direct(canteen.id, tea.id, 1, "proc-1", "1")
    assert tag == "ok"

    with TestingSessionLocal() as db:
        res = db.scalar(select(StockReservation).where(StockReservation.order_id == ord_out.id))
        pay = db.scalar(select(Payment).where(Payment.order_id == ord_out.id))
        res.expires_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        pay.gateway_metadata = {**(pay.gateway_metadata or {}), "processing_in_flight": True}
        db.commit()

        stats = srs.release_expired_stock_reservations(db, check_gateway=False)
        assert stats["expired_released"] == 0
        assert stats["skipped_processing"] == 1
        assert db.get(FoodItem, tea.id).reserved_quantity == 1


def test_concurrent_cancellation_releases_once(clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Green Tea", slug="cancel-tea", stock_quantity=2, price="15.00")
    tag, ord_out = _checkout_direct(canteen.id, tea.id, 2, "cancel-1", "1")
    assert tag == "ok"

    with TestingSessionLocal() as db:
        order_service.cancel_or_reject_order(
            db,
            ord_out.id,
            cancellation_type="cancelled",
            reason="Changed mind",
            actor_user_id=None,
            guest_access_token=ord_out.guest_access_token,
        )
        # Second release call must be strictly idempotent
        assert srs.release_reservation_for_order(db, order_id=ord_out.id, target_status="RELEASED", reason="dup") is False
        db.commit()

    with TestingSessionLocal() as db:
        tea_db = db.get(FoodItem, tea.id)
        assert tea_db.stock_quantity == 2
        assert tea_db.reserved_quantity == 0


def test_refund_gateway_failure_and_idempotent_retry(clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Iced Tea", slug="retry-refund-tea", stock_quantity=1, price="30.00")
    tag_a, ord_a = _checkout_direct(canteen.id, tea.id, 1, "rf-fail-a", "201")
    assert tag_a == "ok"

    with TestingSessionLocal() as db:
        res_a = db.scalar(select(StockReservation).where(StockReservation.order_id == ord_a.id))
        res_a.expires_at = datetime.now(timezone.utc) - timedelta(minutes=2)
        db.commit()
        srs.release_expired_stock_reservations(db, check_gateway=False)

    # Buy out last tea
    tag_b, ord_b = _checkout_direct(canteen.id, tea.id, 1, "rf-fail-b", "202")
    assert tag_b == "ok"
    with TestingSessionLocal() as db:
        _verify_payment_for_order(db, ord_b.id, "pay-rf-b")

    # Simulate gateway refund outage on late capture
    with patch.object(razorpay_gateway, "create_refund", side_effect=RuntimeError("Gateway 503 outage")):
        with TestingSessionLocal() as db:
            ord_a_db = db.get(Order, ord_a.id)
            pay_a_db = db.scalar(select(Payment).where(Payment.order_id == ord_a.id))
            res_a_db = db.scalar(select(StockReservation).where(StockReservation.order_id == ord_a.id))
            srs.initiate_automatic_refund(
                db,
                order=ord_a_db,
                payment=pay_a_db,
                reservation=res_a_db,
                provider_payment_id="pay_late_outage",
                reason="Stock exhausted",
                source="test_webhook",
            )
            db.commit()

    with TestingSessionLocal() as db:
        rf = db.scalar(select(RefundTransaction).where(RefundTransaction.order_id == ord_a.id))
        assert rf.status == "REFUND_FAILED"
        assert rf.retry_count == 1
        assert rf.next_retry_at is not None
        assert db.scalar(select(func.count(SecurityAlert.id)).where(SecurityAlert.alert_type == "auto_refund_failed")) == 1
        # Simulate restart + backoff elapsed, now gateway recovers
        rf.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()

        retry_stats = srs.retry_failed_refunds(db)
        assert retry_stats["refunded"] == 1

        rf_after = db.get(RefundTransaction, rf.id)
        assert rf_after.status == "REFUNDED"
        assert db.get(Order, ord_a.id).payment_status == "REFUNDED"

        # Running retry again must NOT re-call gateway
        retry_again = srs.retry_failed_refunds(db)
        assert retry_again["checked"] == 0


def test_admin_monitoring_endpoints_and_rbac(client, clean_db_and_seed: Session):
    canteen, tea = _make_item(clean_db_and_seed, name="Monitor Chai", slug="mon-chai", stock_quantity=3, price="15.00")
    tag, ord_out = _checkout_direct(canteen.id, tea.id, 1, "mon-1", "301")
    assert tag == "ok"

    student_auth = login_as(client, "student@collegebites.edu", "Student@12345")
    admin_auth = login_as(client, "admin@collegebites.edu", "Admin@12345")

    assert client.get("/api/v1/stock-protection/dashboard", headers=student_auth["headers"]).status_code == 403

    dash_resp = client.get(f"/api/v1/stock-protection/dashboard?canteen_id={canteen.id}", headers=admin_auth["headers"])
    assert dash_resp.status_code == 200, dash_resp.text
    counts = dash_resp.json()["counts"]
    assert counts["active_reservations"] == 1
    assert counts["pending_payments"] == 1

    tl_resp = client.get(f"/api/v1/stock-protection/orders/{ord_out.id}/timeline", headers=admin_auth["headers"])
    assert tl_resp.status_code == 200, tl_resp.text
    assert tl_resp.json()["reservation"]["status"] == "PAYMENT_PENDING"

    stock_resp = client.patch(
        f"/api/v1/stock-protection/items/{tea.id}/stock",
        json={"stock_quantity": 12, "notes": "Refilled kettle"},
        headers=admin_auth["headers"],
    )
    assert stock_resp.status_code == 200, stock_resp.text
    assert stock_resp.json()["stock_quantity"] == 12
    assert stock_resp.json()["available_stock"] == 11
