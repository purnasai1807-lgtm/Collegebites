from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.core.time_utils import today_college
from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import Order
from app.models.payment import DailyTokenCounter, OrderTokenSequence, PickupToken
from tests.conftest import login_as


def _place_paid_order(client: TestClient, student_headers: dict, canteen_id: str, food_id: str) -> dict:
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": canteen_id,
            "order_type": "pickup",
            "order_channel": "web",
            "payment_method": "razorpay",
            "idempotency_key": f"tkn-{uuid4().hex[:12]}",
            "accepted_policy": True,
            "use_cart": False,
            "direct_items": [{"food_item_id": food_id, "quantity": 1}],
        },
    )
    assert co.status_code == 201, co.text
    order = co.json()
    pay_id = f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=order["razorpay_order_id"],
        razorpay_payment_id=pay_id,
    )
    ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student_headers,
        json={
            "order_id": order["id"],
            "razorpay_order_id": order["razorpay_order_id"],
            "razorpay_payment_id": pay_id,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert ver.status_code == 200, ver.text
    return ver.json()


def test_tokens_never_repeat_across_days_and_stale_orders_hidden_by_default(client: TestClient, clean_db_and_seed):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")

    main_canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main_canteen['id']}/items").json()[0]

    # Place a prior-day order and backdate both Order + PickupToken + sequence row by 5 days
    prior_order = _place_paid_order(client, student["headers"], main_canteen["id"], food["id"])
    prior_token = prior_order["pickup_token_code"]
    assert prior_token.startswith("CB-") and prior_token.endswith("-001")
    # Move prior order to READY so it stays active on DB
    assert client.post(f"/api/v1/kitchen/orders/{prior_order['id']}/accept", headers=kitchen["headers"]).status_code == 200
    assert client.post(f"/api/v1/kitchen/orders/{prior_order['id']}/start-preparing", headers=kitchen["headers"]).status_code == 200
    assert client.post(f"/api/v1/kitchen/orders/{prior_order['id']}/mark-ready", headers=kitchen["headers"]).status_code == 200

    stale_dt = datetime.now(timezone.utc) - timedelta(days=5)
    stale_date = today_college() - timedelta(days=5)
    stale_token_id = f"CB-{stale_date.strftime('%Y%m%d')}-001"

    ord_row = clean_db_and_seed.get(Order, UUID(prior_order["id"]))
    assert ord_row is not None
    ord_row.created_at = stale_dt
    ord_row.token_business_date = stale_date
    ord_row.token_id = stale_token_id
    tok_row = clean_db_and_seed.query(PickupToken).filter(PickupToken.order_id == ord_row.id).one()
    tok_row.service_date = stale_date
    tok_row.token_code = stale_token_id
    today_counter = clean_db_and_seed.get(DailyTokenCounter, today_college())
    if today_counter is not None:
        clean_db_and_seed.delete(today_counter)
        clean_db_and_seed.flush()
    stale_counter = clean_db_and_seed.get(DailyTokenCounter, stale_date)
    if stale_counter is None:
        clean_db_and_seed.add(DailyTokenCounter(business_date=stale_date, last_token_number=1))
    clean_db_and_seed.commit()

    # Now place a brand-new order today: starts cleanly at today's CB-YYYYMMDD-001 (distinct from stale date!)
    today_order = _place_paid_order(client, student["headers"], main_canteen["id"], food["id"])
    assert today_order["pickup_token_code"].startswith("CB-") and today_order["pickup_token_code"].endswith("-001")
    assert today_order["pickup_token_code"] != stale_token_id

    # Default KDS excludes stale prior-day tickets so old tickets do not clutter today's screen
    live_kds = client.get(f"/api/v1/kitchen/canteens/{main_canteen['id']}/orders", headers=kitchen["headers"]).json()
    live_ids = {o["id"] for o in live_kds}
    assert today_order["id"] in live_ids
    assert prior_order["id"] not in live_ids

    # Opt-in include_stale=true surfaces older uncollected tickets when staff wants to clear them
    all_kds = client.get(
        f"/api/v1/kitchen/canteens/{main_canteen['id']}/orders?include_stale=true",
        headers=kitchen["headers"],
    ).json()
    all_ids = {o["id"] for o in all_kds}
    assert today_order["id"] in all_ids
    assert prior_order["id"] in all_ids

    # Manual pickup verification can still resolve the prior active token cleanly across any counter
    ver_old = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"pickup_token": stale_token_id, "canteen_id": main_canteen["id"]},
    )
    assert ver_old.status_code == 200, ver_old.text
    assert ver_old.json()["can_handover"] is True
    assert ver_old.json()["order_id"] == prior_order["id"]
