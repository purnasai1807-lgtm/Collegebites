"""
Tests for Portion Stock, No-Hold Checkout, First-Successful-Payment-Wins Concurrency,
Spend-Only Wallet Ledger, and Exception Refunds (Oversell & Canteen/Kitchen Rejection).

NOTE: Concurrency tests require PostgreSQL via a SEPARATE test database (TEST_DATABASE_URL).
A safety check refuses to run concurrency tests against any database whose name does not contain 'test'.
"""

from __future__ import annotations

import json
import threading
from decimal import Decimal
from urllib.parse import urlparse
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.integrations.razorpay_client import razorpay_gateway
from app.models.auth import User
from app.models.menu import FoodItem
from app.models.order import Order, OrderCancellation, OrderItem
from app.models.payment import Payment, PickupToken
from app.models.wallet import PendingRefund, Wallet, WalletTopup, WalletTransaction
from app.services import order_service, payment_service, wallet_service
from tests.conftest import TEST_DB_URL, TestingSessionLocal, login_as, test_engine


def _assert_safe_test_db() -> None:
    parsed = urlparse(TEST_DB_URL.replace("postgresql+psycopg://", "postgresql://"))
    db_name = (parsed.path or "").lstrip("/").lower()
    assert "test" in db_name, f"Refusing to run concurrency tests against non-test database: {db_name!r}"


def _setup_single_portion_item(client: TestClient, admin_headers: dict, portions: int = 1, price: str = "100.00"):
    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    cid = main["id"]
    cats = client.get(f"/api/v1/menus/canteens/{cid}/categories").json()
    cat_id = cats[0]["id"]
    slug = f"test-portion-{uuid4().hex[:8]}"
    res = client.post(
        "/api/v1/menus/items",
        headers=admin_headers,
        json={
            "canteen_id": cid,
            "category_id": cat_id,
            "name": f"Limited Dish {slug[-4:]}",
            "slug": slug,
            "base_price": price,
            "is_veg": True,
            "is_available": True,
            "available_portions": portions,
        },
    )
    assert res.status_code == 201, res.text
    return cid, res.json()


def _create_second_customer(client: TestClient) -> dict:
    email = f"student2-{uuid4().hex[:6]}@collegebites.edu"
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Second Student",
            "email": email,
            "phone": f"+9198{str(uuid4().int)[:8]}",
            "password": "Student@12345",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    return login_as(client, email, "Student@12345")


def _checkout_order_api(client: TestClient, headers: dict | None, canteen_id: str, items: list[dict], payment_method: str = "razorpay", guest: bool = False):
    payload: dict = {
        "canteen_id": canteen_id,
        "payment_method": payment_method,
        "idempotency_key": f"idem-{uuid4().hex}",
        "use_cart": False,
        "accepted_policy": True,
        "direct_items": items,
    }
    if guest:
        payload["guest_name"] = "Guest Buyer"
        payload["guest_phone"] = "+919876543211"
    res = client.post("/api/v1/orders/checkout", headers=headers or {}, json=payload)
    return res


def test_cart_combined_line_portion_limit_and_no_checkout_hold(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    student1 = login_as(client, "student@collegebites.edu", "Student@12345")
    student2 = _create_second_customer(client)
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=3, price="50.00")

    # Line 1: qty 2 (spicy=Mild)
    r1 = client.post(
        "/api/v1/carts/items",
        headers=student1["headers"],
        json={"canteen_id": cid, "food_item_id": item["id"], "quantity": 2, "spice_level": "Mild"},
    )
    assert r1.status_code == 200, r1.text

    # Line 2: qty 2 (spicy=Spicy) -> combined 4 > 3 must be rejected!
    r2_fail = client.post(
        "/api/v1/carts/items",
        headers=student1["headers"],
        json={"canteen_id": cid, "food_item_id": item["id"], "quantity": 2, "spice_level": "Spicy"},
    )
    assert r2_fail.status_code == 400
    assert "Only 3 left" in r2_fail.json()["detail"]

    # Line 2: qty 1 -> combined 3 == 3 allowed
    r2_ok = client.post(
        "/api/v1/carts/items",
        headers=student1["headers"],
        json={"canteen_id": cid, "food_item_id": item["id"], "quantity": 1, "spice_level": "Spicy"},
    )
    assert r2_ok.status_code == 200, r2_ok.text
    cart_item_id = r2_ok.json()["items"][1]["id"]

    # Updating line 2 to qty 2 -> combined 4 > 3 rejected
    upd_fail = client.patch(
        f"/api/v1/carts/items/{cart_item_id}",
        headers=student1["headers"],
        json={"quantity": 2},
    )
    assert upd_fail.status_code == 400

    # Set item to 1 portion and confirm checkout does NOT hold stock
    upd_p = client.patch(f"/api/v1/menus/items/{item['id']}", headers=admin["headers"], json={"available_portions": 1})
    assert upd_p.status_code == 200
    assert upd_p.json()["available_portions"] == 1

    o1 = _checkout_order_api(client, student1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}])
    o2 = _checkout_order_api(client, student2["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}])
    assert o1.status_code == 201, o1.text
    assert o2.status_code == 201, o2.text

    # Stock MUST still be 1 (no hold on checkout!)
    refreshed = client.get(f"/api/v1/menus/items/{item['id']}").json()
    assert refreshed["available_portions"] == 1


def test_two_simultaneous_payments_for_one_item_postgresql(client: TestClient):
    _assert_safe_test_db()
    if test_engine.dialect.name != "postgresql":
        pytest.skip("Concurrency test requires PostgreSQL")

    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    s2 = _create_second_customer(client)
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=1, price="120.00")

    o1 = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()
    o2 = _checkout_order_api(client, s2["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()

    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def confirm_worker(order_dict: dict, user_id_str: str, pay_id: str):
        db = TestingSessionLocal()
        try:
            oid = UUID(order_dict["id"])
            ord_row = db.scalar(select(Order).where(Order.id == oid).with_for_update())
            pay_row = db.scalar(select(Payment).where(Payment.order_id == ord_row.id).with_for_update())
            barrier.wait(timeout=10)
            out = payment_service._finalize_confirmed_payment(
                db,
                order=ord_row,
                payment=pay_row,
                provider_payment_id=pay_id,
                payment_method="upi",
                payment_reference=pay_id,
                actor_user_id=ord_row.customer_id,
            )
            with lock:
                results.append(out.model_dump(mode="json"))
        except Exception as exc:
            db.rollback()
            with lock:
                errors.append(exc)
        finally:
            db.close()

    t1 = threading.Thread(target=confirm_worker, args=(o1, s1["user"]["id"], f"pay_race_1_{uuid4().hex[:6]}"))
    t2 = threading.Thread(target=confirm_worker, args=(o2, s2["user"]["id"], f"pay_race_2_{uuid4().hex[:6]}"))
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)

    assert not errors, f"Unexpected worker errors: {errors}"
    assert len(results) == 2

    winners = [r for r in results if r["payment_status"] == "CONFIRMED" and r["status"] == "PLACED"]
    losers = [r for r in results if r["payment_status"] == "FAILED" and r["status"] == "PAYMENT_FAILED"]
    assert len(winners) == 1, results
    assert len(losers) == 1, results
    assert losers[0]["failure_reason"] == "Sorry, this item just sold out."
    assert losers[0]["refund_status"] == "COMPLETED"

    with TestingSessionLocal() as db:
        fi = db.get(FoodItem, UUID(item["id"]))
        assert fi.available_portions == 0
        loser_uid = UUID(losers[0]["customer_id"])
        w = db.scalar(select(Wallet).where(Wallet.user_id == loser_uid))
        assert w is not None and w.balance == Decimal("120.00")
        refund_txs = db.scalars(
            select(WalletTransaction).where(
                WalletTransaction.user_id == loser_uid,
                WalletTransaction.entry_type == "refund",
            )
        ).all()
        assert len(refund_txs) == 1
        assert refund_txs[0].amount == Decimal("120.00")


def test_guest_oversell_refund_and_flagged_fallback(client: TestClient, monkeypatch):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=1, price="80.00")

    # Winner order takes the last portion
    o_win = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()
    # Two guest orders compete after stock runs out
    g1 = _checkout_order_api(client, None, cid, [{"food_item_id": item["id"], "quantity": 1}], guest=True).json()
    # Create guest order while stock still == 1
    g2 = _checkout_order_api(client, None, cid, [{"food_item_id": item["id"], "quantity": 1}], guest=True).json()

    sig_w = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=o_win["razorpay_order_id"], razorpay_payment_id="pay_win_g")
    win_res = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=s1["headers"],
        json={
            "order_id": o_win["id"],
            "razorpay_order_id": o_win["razorpay_order_id"],
            "razorpay_payment_id": "pay_win_g",
            "razorpay_signature": sig_w,
        },
    )
    assert win_res.status_code == 200 and win_res.json()["status"] == "PLACED"

    # Guest 1: live refund API unavailable -> FLAGGED_FOR_STAFF
    sig_g1 = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=g1["razorpay_order_id"], razorpay_payment_id="pay_g1_fail")
    r_g1 = client.post(
        "/api/v1/payments/razorpay/verify",
        headers={"X-Guest-Token": g1["guest_access_token"]},
        json={
            "order_id": g1["id"],
            "razorpay_order_id": g1["razorpay_order_id"],
            "razorpay_payment_id": "pay_g1_fail",
            "razorpay_signature": sig_g1,
        },
    )
    assert r_g1.status_code == 200
    assert r_g1.json()["failure_reason"] == "Sorry, this item just sold out."
    assert r_g1.json()["refund_status"] == "FLAGGED_FOR_STAFF"

    # Guest 2: Razorpay refund succeeds -> COMPLETED
    monkeypatch.setattr(
        razorpay_gateway,
        "refund_payment",
        lambda pid, amt_paise, notes=None, speed="normal": {"id": "rfnd_guest_ok_1", "amount": amt_paise},
    )
    sig_g2 = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=g2["razorpay_order_id"], razorpay_payment_id="pay_g2_ok")
    r_g2 = client.post(
        "/api/v1/payments/razorpay/verify",
        headers={"X-Guest-Token": g2["guest_access_token"]},
        json={
            "order_id": g2["id"],
            "razorpay_order_id": g2["razorpay_order_id"],
            "razorpay_payment_id": "pay_g2_ok",
            "razorpay_signature": sig_g2,
        },
    )
    assert r_g2.status_code == 200
    assert r_g2.json()["failure_reason"] == "Sorry, this item just sold out."
    assert r_g2.json()["refund_status"] == "COMPLETED"


def test_two_simultaneous_wallet_payments_with_money_for_only_one_postgresql(client: TestClient):
    _assert_safe_test_db()
    if test_engine.dialect.name != "postgresql":
        pytest.skip("Concurrency test requires PostgreSQL")

    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=5, price="100.00")

    # Credit wallet exactly ₹100 via verified Razorpay top-up
    top = client.post("/api/v1/wallet/topups", headers=s1["headers"], json={"amount": "100.00"}).json()
    sig = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=top["razorpay_order_id"], razorpay_payment_id="pay_top_100")
    ver = client.post(
        "/api/v1/wallet/topups/verify",
        headers=s1["headers"],
        json={
            "topup_id": top["id"],
            "razorpay_order_id": top["razorpay_order_id"],
            "razorpay_payment_id": "pay_top_100",
            "razorpay_signature": sig,
        },
    )
    assert ver.status_code == 200
    assert Decimal(ver.json()["wallet"]["balance"]) == Decimal("100.00")

    o1 = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}], payment_method="wallet").json()
    o2 = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}], payment_method="wallet").json()

    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    lock = threading.Lock()

    def wallet_worker(order_id: str, user_id: str):
        db = TestingSessionLocal()
        try:
            barrier.wait(timeout=10)
            out = payment_service.pay_order_with_wallet(db, order_id=UUID(order_id), user_id=UUID(user_id))
            with lock:
                outcomes.append(f"ok:{out.status}")
        except HTTPException as exc:
            db.rollback()
            with lock:
                outcomes.append(f"http_{exc.status_code}:{exc.detail}")
        finally:
            db.close()

    t1 = threading.Thread(target=wallet_worker, args=(o1["id"], s1["user"]["id"]))
    t2 = threading.Thread(target=wallet_worker, args=(o2["id"], s1["user"]["id"]))
    t1.start()
    t2.start()
    t1.join(timeout=20)
    t2.join(timeout=20)

    wins = [x for x in outcomes if x.startswith("ok:PLACED")]
    fails = [x for x in outcomes if "Insufficient wallet balance" in x]
    assert len(wins) == 1, outcomes
    assert len(fails) == 1, outcomes

    with TestingSessionLocal() as db:
        s1_uid = UUID(s1["user"]["id"])
        w = db.scalar(select(Wallet).where(Wallet.user_id == s1_uid))
        assert w.balance == Decimal("0.00")
        purchases = db.scalars(
            select(WalletTransaction).where(
                WalletTransaction.user_id == s1_uid,
                WalletTransaction.entry_type == "purchase",
            )
        ).all()
        assert len(purchases) == 1
        # Stock must be decremented ONLY once (5 -> 4), proving failed wallet debit rolled back stock!
        fi = db.get(FoodItem, UUID(item["id"]))
        assert fi.available_portions == 4


def test_duplicate_webhook_for_order_and_wallet_topup(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=5, price="75.00")

    # 1. Duplicate webhook for order payment.captured
    ord_data = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 2}]).json()
    wh_body = json.dumps({
        "event_id": f"evt_ord_{uuid4().hex[:8]}",
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_wh_ord_1",
                    "order_id": ord_data["razorpay_order_id"],
                    "amount": 7500 * 2,
                    "currency": "INR",
                    "method": "upi",
                }
            }
        },
    }).encode("utf-8")
    wh_sig = razorpay_gateway.compute_test_webhook_signature(raw_body=wh_body)
    w1 = client.post("/api/v1/payments/razorpay/webhook", content=wh_body, headers={"X-Razorpay-Signature": wh_sig})
    w2 = client.post("/api/v1/payments/razorpay/webhook", content=wh_body, headers={"X-Razorpay-Signature": wh_sig})
    assert w1.status_code == 200 and w1.json()["status"] == "processed"
    assert w2.status_code == 200 and w2.json()["status"] == "already_processed"

    with TestingSessionLocal() as db:
        fi = db.get(FoodItem, UUID(item["id"]))
        assert fi.available_portions == 3  # deducted once (5 - 2 = 3), not twice!

    # 2. Duplicate webhook for wallet top-up (and top-up NOT credited before verification!)
    top = client.post("/api/v1/wallet/topups", headers=s1["headers"], json={"amount": "200.00"}).json()
    assert Decimal(client.get("/api/v1/wallet", headers=s1["headers"]).json()["balance"]) == Decimal("0.00")

    wh_top_body = json.dumps({
        "event_id": f"evt_top_{uuid4().hex[:8]}",
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_wh_top_1",
                    "order_id": top["razorpay_order_id"],
                    "amount": 20000,
                    "currency": "INR",
                    "method": "upi",
                }
            }
        },
    }).encode("utf-8")
    wh_top_sig = razorpay_gateway.compute_test_webhook_signature(raw_body=wh_top_body)
    wt1 = client.post("/api/v1/payments/razorpay/webhook", content=wh_top_body, headers={"X-Razorpay-Signature": wh_top_sig})
    wt2 = client.post("/api/v1/payments/razorpay/webhook", content=wh_top_body, headers={"X-Razorpay-Signature": wh_top_sig})
    assert wt1.status_code == 200 and wt1.json()["status"] == "processed"
    assert wt2.status_code == 200 and wt2.json()["status"] == "already_processed"

    assert Decimal(client.get("/api/v1/wallet", headers=s1["headers"]).json()["balance"]) == Decimal("200.00")
    txs = client.get("/api/v1/wallet/transactions", headers=s1["headers"]).json()
    assert len(txs) == 1 and txs[0]["entry_type"] == "topup"


def test_failed_multi_item_order_rolls_back_all_items(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    s2 = _create_second_customer(client)
    cid, item_a = _setup_single_portion_item(client, admin["headers"], portions=5, price="40.00")
    _, item_b = _setup_single_portion_item(client, admin["headers"], portions=1, price="60.00")

    # Top up student 1 wallet
    top = client.post("/api/v1/wallet/topups", headers=s1["headers"], json={"amount": "200.00"}).json()
    sig = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=top["razorpay_order_id"], razorpay_payment_id="pay_multi_top")
    client.post(
        "/api/v1/wallet/topups/verify",
        headers=s1["headers"],
        json={"topup_id": top["id"], "razorpay_order_id": top["razorpay_order_id"], "razorpay_payment_id": "pay_multi_top", "razorpay_signature": sig},
    )

    # Student 1 creates multi-item order (Item A x2, Item B x1)
    multi = _checkout_order_api(
        client,
        s1["headers"],
        cid,
        [{"food_item_id": item_a["id"], "quantity": 2}, {"food_item_id": item_b["id"], "quantity": 1}],
        payment_method="wallet",
    ).json()

    # Student 2 buys the last portion of Item B first
    b_win = _checkout_order_api(client, s2["headers"], cid, [{"food_item_id": item_b["id"], "quantity": 1}]).json()
    sig_b = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=b_win["razorpay_order_id"], razorpay_payment_id="pay_b_win")
    client.post(
        "/api/v1/payments/razorpay/verify",
        headers=s2["headers"],
        json={"order_id": b_win["id"], "razorpay_order_id": b_win["razorpay_order_id"], "razorpay_payment_id": "pay_b_win", "razorpay_signature": sig_b},
    )

    # Now Student 1 tries to pay for the multi-item order -> MUST fail as a whole!
    pay_res = client.post(f"/api/v1/payments/wallet/pay/{multi['id']}", headers=s1["headers"])
    assert pay_res.status_code == 200
    assert pay_res.json()["status"] == "PAYMENT_FAILED"
    assert pay_res.json()["failure_reason"] == "Sorry, this item just sold out."

    # Item A MUST remain at 5 (NOT decremented!), Item B at 0, Wallet untouched at 200.00
    with TestingSessionLocal() as db:
        assert db.get(FoodItem, UUID(item_a["id"])).available_portions == 5
        assert db.get(FoodItem, UUID(item_b["id"])).available_portions == 0
    assert Decimal(client.get("/api/v1/wallet", headers=s1["headers"]).json()["balance"]) == Decimal("200.00")


def test_kitchen_rejection_auto_refund_vs_customer_cancel_no_refund_and_pos_reversal(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    cashier = login_as(client, "cashier@collegebites.edu", "Staff@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=2, price="90.00")

    # 1. Paid order rejected by kitchen -> auto wallet credit ONCE
    ord1 = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()
    sig1 = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=ord1["razorpay_order_id"], razorpay_payment_id="pay_rej_1")
    client.post(
        "/api/v1/payments/razorpay/verify",
        headers=s1["headers"],
        json={"order_id": ord1["id"], "razorpay_order_id": ord1["razorpay_order_id"], "razorpay_payment_id": "pay_rej_1", "razorpay_signature": sig1},
    )
    rej = client.post(f"/api/v1/kitchen/orders/{ord1['id']}/reject", headers=admin["headers"], json={"reason": "Burner issue"})
    assert rej.status_code == 200
    assert rej.json()["status"] == "REJECTED"
    assert Decimal(client.get("/api/v1/wallet", headers=s1["headers"]).json()["balance"]) == Decimal("90.00")

    # 2. Paid order cancelled by customer -> NO refund!
    ord2 = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()
    sig2 = razorpay_gateway.compute_test_payment_signature(razorpay_order_id=ord2["razorpay_order_id"], razorpay_payment_id="pay_can_1")
    client.post(
        "/api/v1/payments/razorpay/verify",
        headers=s1["headers"],
        json={"order_id": ord2["id"], "razorpay_order_id": ord2["razorpay_order_id"], "razorpay_payment_id": "pay_can_1", "razorpay_signature": sig2},
    )
    can = client.post(f"/api/v1/orders/{ord2['id']}/cancel", headers=s1["headers"], json={"reason": "Changed my mind"})
    assert can.status_code == 200
    assert can.json()["status"] == "CANCELLED"
    # Balance unchanged (still 90.00, NOT 180.00)
    assert Decimal(client.get("/api/v1/wallet", headers=s1["headers"]).json()["balance"]) == Decimal("90.00")

    # 3. Cashier POS (upi_pos) on sold-out item -> 409 reversal message
    pos_ord = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}])
    # Item has 0 left now!
    assert pos_ord.status_code == 400
    # Force-set portion to 1, create pending order, then drop to 0 and try cashier collect
    client.patch(f"/api/v1/menus/items/{item['id']}", headers=admin["headers"], json={"available_portions": 1})
    pend = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()
    client.patch(f"/api/v1/menus/items/{item['id']}", headers=admin["headers"], json={"available_portions": 0})
    pos_fail = client.post(
        "/api/v1/payments/counter/collect",
        headers=cashier["headers"],
        json={"order_id": pend["id"], "payment_method": "upi_pos"},
    )
    assert pos_fail.status_code == 409
    assert "return or reverse the payment" in pos_fail.json()["detail"].lower()

    # 4. Wallet has no withdrawal endpoint
    assert client.post("/api/v1/wallet/withdraw", headers=s1["headers"], json={"amount": "10.00"}).status_code in (404, 405)


def test_zero_stock_auto_marks_unavailable_and_replenish_restores(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    s1 = login_as(client, "student@collegebites.edu", "Student@12345")
    cid, item = _setup_single_portion_item(client, admin["headers"], portions=1, price="50.00")

    # Purchase the last portion -> stock hits 0 AND is_available becomes False automatically
    ord_data = _checkout_order_api(client, s1["headers"], cid, [{"food_item_id": item["id"], "quantity": 1}]).json()
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=ord_data["razorpay_order_id"], razorpay_payment_id="pay_zero_auto"
    )
    res = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=s1["headers"],
        json={
            "order_id": ord_data["id"],
            "razorpay_order_id": ord_data["razorpay_order_id"],
            "razorpay_payment_id": "pay_zero_auto",
            "razorpay_signature": sig,
        },
    )
    assert res.status_code == 200 and res.json()["status"] == "PLACED"

    item_after = client.get(f"/api/v1/menus/items/{item['id']}").json()
    assert item_after["available_portions"] == 0
    assert item_after["is_available"] is False
    assert item_after["is_available_to_order"] is False

    # Cannot manually mark available while quantity is still 0
    bad_enable = client.patch(
        f"/api/v1/menus/items/{item['id']}",
        headers=admin["headers"],
        json={"is_available": True},
    )
    assert bad_enable.status_code == 400

    # Replenishing from 0 -> 10 automatically restores availability
    restock = client.patch(
        f"/api/v1/menus/items/{item['id']}",
        headers=admin["headers"],
        json={"available_portions": 10},
    )
    assert restock.status_code == 200
    assert restock.json()["available_portions"] == 10
    assert restock.json()["is_available"] is True
    assert restock.json()["is_available_to_order"] is True
