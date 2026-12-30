from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import Order
from app.models.payment import DailyTokenCounter, PickupToken
from app.services import order_service, sequence_service
from tests.conftest import TEST_DB_URL, TestingSessionLocal, login_as


@pytest.fixture(autouse=True)
def _force_canteen_open(monkeypatch):
    """Keep tests deterministic regardless of wall-clock hour (e.g. midnight IST)."""
    orig = order_service.compute_canteen_live_status

    def _always_open(db, canteen, *args, **kwargs):
        _is_open, crowd, eta, active = orig(db, canteen, *args, **kwargs)
        return True, crowd, eta, active

    monkeypatch.setattr(order_service, "compute_canteen_live_status", _always_open)


def _main_dish(client: TestClient) -> tuple[str, str]:
    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    dish = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]
    return main["id"], dish["id"]


def _checkout_pending(client: TestClient, headers: dict, canteen_id: str, dish_id: str, idem: str) -> dict:
    res = client.post(
        "/api/v1/orders/checkout",
        headers=headers,
        json={
            "canteen_id": canteen_id,
            "payment_method": "razorpay",
            "idempotency_key": idem,
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": dish_id, "quantity": 1}],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _verify_paid(client: TestClient, headers: dict, pending: dict, pay_id: str | None = None) -> dict:
    pid = pay_id or f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=pending["razorpay_order_id"],
        razorpay_payment_id=pid,
    )
    res = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=headers,
        json={
            "order_id": pending["id"],
            "razorpay_order_id": pending["razorpay_order_id"],
            "razorpay_payment_id": pid,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_sequential_paid_tokens_no_token_for_pending_or_failed_and_duplicate_callback_safe(
    client: TestClient,
    clean_db_and_seed: Session,
    monkeypatch,
):
    day = date(2026, 12, 23)
    monkeypatch.setattr(sequence_service, "get_business_date", lambda at=None: day)

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen_id, dish_id = _main_dish(client)

    # Pending order must NOT get a token
    p1 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-pending-1")
    assert p1["token_id"] is None
    assert p1["pickup_token_code"] is None
    assert clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == UUID(p1["id"]))) is None

    # Failed payment must NOT get a token
    fail = client.post(
        "/api/v1/payments/razorpay/fail",
        headers=student["headers"],
        json={"order_id": p1["id"], "razorpay_order_id": p1["razorpay_order_id"], "reason": "Insufficient funds"},
    )
    assert fail.status_code == 200, fail.text
    assert clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == UUID(p1["id"]))) is None

    # First paid order -> CB-20261223-0001
    p2 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-paid-1")
    assert p2["token_id"] is None
    pay_id = "pay_dup_tok_001"
    v1 = _verify_paid(client, student["headers"], p2, pay_id=pay_id)
    assert v1["token_id"] == "CB-20261223-0001"
    assert v1["pickup_token_code"] == "CB-20261223-0001"
    assert v1["daily_token_number"] == 1
    assert v1["token_business_date"] == "2026-12-23"

    # Duplicate payment callback must NOT create a new token or increment counter
    v1_dup = _verify_paid(client, student["headers"], p2, pay_id=pay_id)
    assert v1_dup["token_id"] == "CB-20261223-0001"
    assert v1_dup["daily_token_number"] == 1

    # Second paid order -> CB-20261223-0002
    p3 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-paid-2")
    v2 = _verify_paid(client, student["headers"], p3)
    assert v2["token_id"] == "CB-20261223-0002"
    assert v2["daily_token_number"] == 2

    counter = clean_db_and_seed.get(DailyTokenCounter, day)
    assert counter is not None and counter.last_token_number == 2


def test_midnight_ist_reset_preserves_previous_day_and_uses_paid_at_date(
    client: TestClient,
    clean_db_and_seed: Session,
    monkeypatch,
):
    # Verify exact IST midnight boundary from UTC timestamps
    assert sequence_service.get_business_date(datetime(2026, 12, 23, 18, 29, 59, tzinfo=timezone.utc)) == date(2026, 12, 23)
    assert sequence_service.get_business_date(datetime(2026, 12, 23, 18, 30, 1, tzinfo=timezone.utc)) == date(2026, 12, 24)

    current_day = date(2026, 12, 23)
    monkeypatch.setattr(sequence_service, "get_business_date", lambda at=None: current_day)

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    canteen_id, dish_id = _main_dish(client)

    o1 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-d1-1")
    v1 = _verify_paid(client, student["headers"], o1)
    assert v1["token_id"] == "CB-20261223-0001"

    # Order created BEFORE midnight IST, paid AFTER midnight IST -> gets Dec 24 token 0001!
    o_cross = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-cross-midnight")
    current_day = date(2026, 12, 24)
    v_cross = _verify_paid(client, student["headers"], o_cross)
    assert v_cross["token_id"] == "CB-20261224-0001"
    assert v_cross["token_business_date"] == "2026-12-24"

    # Prior day record stays intact
    old_ord = clean_db_and_seed.get(Order, UUID(o1["id"]))
    assert old_ord is not None and old_ord.token_id == "CB-20261223-0001"

    # Admin history reports both days separately
    hist = client.get(
        "/api/v1/tokens/daily/history?start_date=2026-12-22&end_date=2026-12-25",
        headers=admin["headers"],
    )
    assert hist.status_code == 200, hist.text
    days_map = {d["business_date"]: d for d in hist.json()["days"]}
    assert days_map["2026-12-23"]["highest_token_id"] == "CB-20261223-0001"
    assert days_map["2026-12-24"]["highest_token_id"] == "CB-20261224-0001"


def test_cancellation_refund_history_and_staff_cannot_edit_token(
    client: TestClient,
    clean_db_and_seed: Session,
    monkeypatch,
):
    day = date(2026, 12, 23)
    monkeypatch.setattr(sequence_service, "get_business_date", lambda at=None: day)

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    canteen_id, dish_id = _main_dish(client)

    o1 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-cancel-1")
    v1 = _verify_paid(client, student["headers"], o1)
    assert v1["token_id"] == "CB-20261223-0001"

    # Cancel order -> token retained in history, counter NOT decremented
    cancel_res = client.post(
        f"/api/v1/orders/{o1['id']}/cancel",
        headers=admin["headers"],
        json={"reason": "Customer requested cancellation"},
    )
    assert cancel_res.status_code == 200, cancel_res.text

    clean_db_and_seed.expire_all()
    cancelled_ord = clean_db_and_seed.get(Order, UUID(o1["id"]))
    assert cancelled_ord is not None and cancelled_ord.token_id == "CB-20261223-0001"
    cancelled_tok = clean_db_and_seed.scalar(select(PickupToken).where(PickupToken.order_id == UUID(o1["id"])))
    assert cancelled_tok is not None and cancelled_tok.status == "REVOKED"
    assert cancelled_tok.token_code == "CB-20261223-0001"

    # Next paid order gets 0002 (never reuses cancelled 0001!)
    o2 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-after-cancel-2")
    v2 = _verify_paid(client, student["headers"], o2)
    assert v2["token_id"] == "CB-20261223-0002"

    # Simulate refunded status on o2 in history (retained, never decrements counter)
    o2_row = clean_db_and_seed.get(Order, UUID(o2["id"]))
    assert o2_row is not None
    o2_row.status = "REFUNDED"
    clean_db_and_seed.commit()

    # Order 3 still gets 0003
    o3 = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-after-refund-3")
    v3 = _verify_paid(client, student["headers"], o3)
    assert v3["token_id"] == "CB-20261223-0003"

    # Staff status transitions preserve token_id
    assert client.post(f"/api/v1/kitchen/orders/{o3['id']}/accept", headers=kitchen["headers"]).status_code == 200
    assert client.post(f"/api/v1/kitchen/orders/{o3['id']}/start-preparing", headers=kitchen["headers"]).status_code == 200
    ready = client.post(f"/api/v1/kitchen/orders/{o3['id']}/mark-ready", headers=kitchen["headers"])
    assert ready.status_code == 200 and ready.json()["token_id"] == "CB-20261223-0003"

    summary = client.get(f"/api/v1/tokens/daily/summary?business_date=2026-12-23", headers=kitchen["headers"])
    assert summary.status_code == 200, summary.text
    sdata = summary.json()
    assert sdata["total_generated_tokens"] == 3
    assert sdata["cancelled_or_refunded_count"] == 2
    assert sdata["ready_count"] == 1
    assert sdata["current_token_id"] == "CB-20261223-0003"


def test_database_and_application_restart_do_not_reset_token_counter():
    bdate = date(2026, 12, 23)
    with TestingSessionLocal() as db1:
        _, s1, t1 = sequence_service.allocate_daily_token(db1, business_date=bdate)
        db1.commit()
    assert (s1, t1) == (1, "CB-20261223-0001")

    # Simulate both app restart (clear in-flight dict) and brand-new DB engine/pool
    sequence_service._SQLITE_UNCOMMITTED.clear()
    fresh_engine = create_engine(TEST_DB_URL, pool_pre_ping=True)
    FreshSession = sessionmaker(bind=fresh_engine, autocommit=False, autoflush=False, expire_on_commit=False)
    try:
        with FreshSession() as db2:
            _, s2, t2 = sequence_service.allocate_daily_token(db2, business_date=bdate)
            db2.commit()
        assert (s2, t2) == (2, "CB-20261223-0002")
    finally:
        fresh_engine.dispose()


def test_concurrency_200_tokens_all_unique_and_sequential():
    bdate = date(2026, 12, 23)
    total_orders = 200
    t0 = time.perf_counter()

    def _alloc() -> tuple[int, str]:
        with TestingSessionLocal() as db:
            _, seq, tok = sequence_service.allocate_daily_token(db, business_date=bdate)
            db.commit()
            return seq, tok

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(lambda _: _alloc(), range(total_orders)))

    elapsed = time.perf_counter() - t0
    seqs = sorted(s for s, _ in results)
    toks = {t for _, t in results}
    assert seqs == list(range(1, total_orders + 1))
    assert len(toks) == total_orders
    assert all(re.fullmatch(r"CB-20261223-\d{4,}", t) for t in toks)
    # 200 allocations must complete well under 60s (target: >= 200 orders/minute)
    assert elapsed < 60.0


def test_token_format_0001_to_infinity_no_lex_bug_and_24h_reset():
    day1 = date(2026, 12, 30)
    day2 = date(2026, 12, 31)

    # Zero-padded 4 digits for 1..9999, expanding seamlessly past 9999 with no ceiling
    assert sequence_service.format_daily_token_id(day1, 1) == "CB-20261230-0001"
    assert sequence_service.format_daily_token_id(day1, 42) == "CB-20261230-0042"
    assert sequence_service.format_daily_token_id(day1, 9999) == "CB-20261230-9999"
    assert sequence_service.format_daily_token_id(day1, 10000) == "CB-20261230-10000"
    assert sequence_service.format_daily_token_id(day1, 123456) == "CB-20261230-123456"
    assert sequence_service.format_daily_token_id(day1, 1000000) == "CB-20261230-1000000"

    # Simulate reaching token 9999 -> next must be 10000 -> 10001 (no string MAX() bug!)
    with TestingSessionLocal() as db:
        db.add(DailyTokenCounter(business_date=day1, last_token_number=9999))
        db.commit()

        _, s_10k, t_10k = sequence_service.allocate_daily_token(db, business_date=day1)
        db.commit()
        assert (s_10k, t_10k) == (10000, "CB-20261230-10000")

        _, s_10k1, t_10k1 = sequence_service.allocate_daily_token(db, business_date=day1)
        db.commit()
        assert (s_10k1, t_10k1) == (10001, "CB-20261230-10001")

        # 24h boundary: midnight IST (18:30:00 UTC) starts next day fresh at 0001!
        after_midnight_ist = datetime(2026, 12, 30, 18, 30, 0, tzinfo=timezone.utc)
        d_next, s_next, t_next = sequence_service.allocate_daily_token(db, paid_at=after_midnight_ist)
        db.commit()
        assert (d_next, s_next, t_next) == (day2, 1, "CB-20261231-0001")

        # Previous day counter remains untouched at 10001
        assert db.get(DailyTokenCounter, day1).last_token_number == 10001


def test_continuation_after_existing_3digit_tokens_same_day(client: TestClient, clean_db_and_seed: Session):
    day = date(2026, 12, 30)
    with TestingSessionLocal() as db:
        # Simulate earlier today having issued 3-digit counter up to 3
        db.add(DailyTokenCounter(business_date=day, last_token_number=3))
        db.commit()
        _, seq, tok = sequence_service.allocate_daily_token(db, business_date=day)
        db.commit()
        assert (seq, tok) == (4, "CB-20261230-0004")


def test_short_token_display_and_manual_short_pickup_verification(client: TestClient, clean_db_and_seed: Session):
    assert sequence_service.format_short_token("CB-20261230-0001") == "0001"
    assert sequence_service.format_short_token("CB-20261230-001") == "0001"
    assert sequence_service.format_short_token("CB-20261230-9999") == "9999"
    assert sequence_service.format_short_token("CB-20261230-10000") == "10000"
    assert sequence_service.format_short_token("A001") == "A001"
    assert sequence_service.format_short_token(None) == ""

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    pickup = login_as(client, "pickup@collegebites.edu", "Staff@12345")
    canteen_id, dish_id = _main_dish(client)
    pending = _checkout_pending(client, student["headers"], canteen_id, dish_id, "dtok-short-verify")
    verified = _verify_paid(client, student["headers"], pending)
    short_code = sequence_service.format_short_token(verified["token_id"])
    assert short_code == "0001"

    # Pickup staff can verify by typing short "0001" OR "1"
    r_short = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"pickup_token": short_code, "canteen_id": canteen_id},
    )
    assert r_short.status_code == 200, r_short.text
    assert r_short.json()["order_number"] == pending["order_number"]

    r_num = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"pickup_token": "1", "canteen_id": canteen_id},
    )
    assert r_num.status_code == 200, r_num.text
    assert r_num.json()["order_number"] == pending["order_number"]
