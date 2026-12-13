from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import DailySequenceCounter, Order
from app.models.payment import Payment, Receipt
from app.services import sequence_service
from app.services.report_service import export_report_pdf, export_report_xlsx, get_analytics_report, get_order_details_page
from tests.conftest import TestingSessionLocal, login_as

IST = ZoneInfo("Asia/Kolkata")


def _main_dish(client: TestClient) -> tuple[str, str]:
    canteens = client.get("/api/v1/canteens").json()
    main = next(c for c in canteens if c["slug"] == "main-canteen")
    items = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()
    dish = items[0]
    return main["id"], dish["id"]


def _checkout_pending_order(
    client: TestClient,
    headers: dict,
    canteen_id: str,
    dish_id: str,
    idem_key: str,
) -> dict:
    res = client.post(
        "/api/v1/orders/checkout",
        headers=headers,
        json={
            "canteen_id": canteen_id,
            "payment_method": "razorpay",
            "idempotency_key": idem_key,
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": dish_id, "quantity": 1}],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _verify_payment(client: TestClient, headers: dict, pending: dict, pay_id: str | None = None) -> dict:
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


def test_first_order_first_receipt_and_independent_sequences(
    client: TestClient,
    clean_db_and_seed: Session,
    monkeypatch,
):
    ist_day = date(2026, 12, 13)
    monkeypatch.setattr(sequence_service, "get_business_date", lambda at=None: ist_day)

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen_id, dish_id = _main_dish(client)

    # Order 1: remains unpaid/pending -> gets CB-20261213-00001, NO receipt number generated
    unpaid = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-seq-unpaid-1")
    assert unpaid["order_number"] == "CB-20261213-00001"
    assert re.fullmatch(r"CB-\d{8}-\d{5}", unpaid["order_number"])
    assert clean_db_and_seed.scalar(select(Receipt).where(Receipt.order_id == UUID(unpaid["id"]))) is None

    # Failed payment attempt on Order 1 must also not create a receipt
    fail_res = client.post(
        "/api/v1/payments/razorpay/fail",
        headers=student["headers"],
        json={
            "order_id": unpaid["id"],
            "razorpay_order_id": unpaid["razorpay_order_id"],
            "reason": "Bank timeout",
        },
    )
    assert fail_res.status_code == 200, fail_res.text
    assert clean_db_and_seed.scalar(select(Receipt).where(Receipt.order_id == UUID(unpaid["id"]))) is None

    # Order 2: confirmed -> gets CB-20261213-00002, and FIRST receipt REC-20261213-000001
    pending2 = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-seq-paid-2")
    assert pending2["order_number"] == "CB-20261213-00002"
    _verify_payment(client, student["headers"], pending2)
    rec2 = client.get(f"/api/v1/tokens/receipts/{pending2['order_number']}", headers=student["headers"]).json()
    assert rec2["receipt_number"] == "REC-20261213-000001"
    assert rec2["order_number"] == "CB-20261213-00002"
    assert re.fullmatch(r"REC-\d{8}-\d{6}", rec2["receipt_number"])

    # Order 3: confirmed -> gets CB-20261213-00003 and REC-20261213-000002
    pending3 = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-seq-paid-3")
    _verify_payment(client, student["headers"], pending3)
    rec3 = client.get(f"/api/v1/tokens/receipts/{pending3['order_number']}", headers=student["headers"]).json()
    assert pending3["order_number"] == "CB-20261213-00003"
    assert rec3["receipt_number"] == "REC-20261213-000002"
    assert rec3["order_number"] == "CB-20261213-00003"

    # Dashboards & drilldown / exports expose exact order_number & receipt_number
    my_orders = client.get("/api/v1/orders/my", headers=student["headers"])
    assert my_orders.status_code == 200
    nums = {o["order_number"] for o in my_orders.json()}
    assert {"CB-20261213-00001", "CB-20261213-00002", "CB-20261213-00003"}.issubset(nums)

    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    k_queue = client.get("/api/v1/kitchen/orders", headers=kitchen["headers"])
    assert k_queue.status_code == 200
    k_nums = {o["order_number"] for o in k_queue.json()}
    assert "CB-20261213-00002" in k_nums and "CB-20261213-00003" in k_nums
    assert "CB-20261213-00001" not in k_nums

    drill = get_order_details_page(clean_db_and_seed, preset="today", canteen_id=None)
    drill_map = {item["order_number"]: item["receipt_number"] for item in drill["items"]}
    assert drill_map.get("CB-20261213-00002") == "REC-20261213-000001"
    assert drill_map.get("CB-20261213-00003") == "REC-20261213-000002"

    rep = get_analytics_report(clean_db_and_seed, preset="today")
    assert len(export_report_xlsx(rep)) > 100
    assert len(export_report_pdf(rep)) > 100


def test_midnight_ist_reset_and_previous_day_history_preserved(
    client: TestClient,
    clean_db_and_seed: Session,
    monkeypatch,
):
    # Verify IST conversion edge cases right before and right after midnight IST:
    # 2026-12-13 18:29:59 UTC == 2026-12-13 23:59:59 IST -> 2026-12-13
    # 2026-12-13 18:30:01 UTC == 2026-12-14 00:00:01 IST -> 2026-12-14
    assert sequence_service.get_business_date(datetime(2026, 12, 13, 18, 29, 59, tzinfo=timezone.utc)) == date(2026, 12, 13)
    assert sequence_service.get_business_date(datetime(2026, 12, 13, 18, 30, 1, tzinfo=timezone.utc)) == date(2026, 12, 14)

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen_id, dish_id = _main_dish(client)

    # Day 1 (Dec 13, 2026 IST)
    current_day = date(2026, 12, 13)
    monkeypatch.setattr(sequence_service, "get_business_date", lambda at=None: current_day)

    o1 = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-day1-o1")
    _verify_payment(client, student["headers"], o1)
    o2 = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-day1-o2")
    _verify_payment(client, student["headers"], o2)
    r1 = client.get(f"/api/v1/tokens/receipts/{o1['order_number']}", headers=student["headers"]).json()
    r2 = client.get(f"/api/v1/tokens/receipts/{o2['order_number']}", headers=student["headers"]).json()
    assert o1["order_number"] == "CB-20261213-00001"
    assert o2["order_number"] == "CB-20261213-00002"
    assert r1["receipt_number"] == "REC-20261213-000001"
    assert r2["receipt_number"] == "REC-20261213-000002"

    # Cross Midnight IST -> Day 2 (Dec 14, 2026 IST)
    current_day = date(2026, 12, 14)
    o3 = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-day2-o1")
    _verify_payment(client, student["headers"], o3)
    r3 = client.get(f"/api/v1/tokens/receipts/{o3['order_number']}", headers=student["headers"]).json()
    assert o3["order_number"] == "CB-20261214-00001"
    assert r3["receipt_number"] == "REC-20261214-000001"

    # Historical Day 1 records are untouched and still returned in order history
    history = client.get("/api/v1/orders/my", headers=student["headers"]).json()
    history_nums = {o["order_number"] for o in history}
    assert {"CB-20261213-00001", "CB-20261213-00002", "CB-20261214-00001"}.issubset(history_nums)


def test_payment_retry_reprint_and_offline_sync_preserve_identifiers(
    client: TestClient,
    clean_db_and_seed: Session,
    monkeypatch,
):
    monkeypatch.setattr(sequence_service, "get_business_date", lambda at=None: date(2026, 12, 13))

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    canteen_id, dish_id = _main_dish(client)

    pending = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-retry-1")
    order_id = pending["id"]
    assert pending["order_number"] == "CB-20261213-00001"

    # Repeated checkout with same idempotency_key returns original order without incrementing counter
    retry_co = _checkout_pending_order(client, student["headers"], canteen_id, dish_id, "idem-retry-1")
    assert retry_co["order_number"] == "CB-20261213-00001"

    # Verify payment twice (simulating payment callback retry) -> single receipt REC-20261213-000001
    pay_id = "pay_retry_same_001"
    _verify_payment(client, student["headers"], pending, pay_id=pay_id)
    _verify_payment(client, student["headers"], pending, pay_id=pay_id)
    rec = client.get(f"/api/v1/tokens/receipts/{pending['order_number']}", headers=student["headers"]).json()
    assert rec["receipt_number"] == "REC-20261213-000001"

    # Authorized reprint -> retains REC-20261213-000001 and marks DUPLICATE COPY / REPRINT
    reprint_res = client.post(
        f"/api/v1/printing/receipts/{order_id}/reprint",
        headers=kitchen["headers"],
        json={"copy_type": "customer", "paper_width": "80mm", "reason": "Paper roll replaced"},
    )
    assert reprint_res.status_code == 200, reprint_res.text
    reprint_body = reprint_res.json()
    assert reprint_body["order_number"] == "CB-20261213-00001"
    clean_db_and_seed.expire_all()
    receipt_row = clean_db_and_seed.scalar(select(Receipt).where(Receipt.order_id == UUID(order_id)))
    assert receipt_row is not None
    assert receipt_row.receipt_number == "REC-20261213-000001"
    assert receipt_row.reprint_count == 1

    # Offline journal batch sync does not mutate or generate new order/receipt numbers
    sync_res = client.post(
        "/api/v1/sync/journal/batch",
        headers=kitchen["headers"],
        json={
            "authority_id": "kitchen-tablet-01",
            "entries": [
                {
                    "local_reference": f"offline-status-{uuid4().hex[:8]}",
                    "record_type": "order_status",
                    "payload": {"order_id": order_id, "status": "ACCEPTED"},
                }
            ],
        },
    )
    assert sync_res.status_code == 200, sync_res.text

    clean_db_and_seed.expire_all()
    refreshed_order = clean_db_and_seed.get(Order, UUID(order_id))
    assert refreshed_order is not None and refreshed_order.order_number == "CB-20261213-00001"
    refreshed_rec = clean_db_and_seed.scalar(select(Receipt).where(Receipt.order_id == UUID(order_id)))
    assert refreshed_rec is not None and refreshed_rec.receipt_number == "REC-20261213-000001"

    # Confirm counters stay at 1 for order and 1 for receipt
    order_cnt = clean_db_and_seed.scalar(
        select(DailySequenceCounter.last_sequence).where(
            DailySequenceCounter.sequence_type == "order",
            DailySequenceCounter.business_date == date(2026, 12, 13),
        )
    )
    rec_cnt = clean_db_and_seed.scalar(
        select(DailySequenceCounter.last_sequence).where(
            DailySequenceCounter.sequence_type == "receipt",
            DailySequenceCounter.business_date == date(2026, 12, 13),
        )
    )
    assert order_cnt == 1
    assert rec_cnt == 1


def test_backend_restart_resumes_from_persisted_counters():
    bdate = date(2026, 12, 13)

    with TestingSessionLocal() as db1:
        _, s1, ord1 = sequence_service.allocate_daily_order_number(db1, business_date=bdate)
        _, rs1, rec1 = sequence_service.allocate_daily_receipt_number(db1, business_date=bdate)
        db1.commit()
    assert (s1, ord1) == (1, "CB-20261213-00001")
    assert (rs1, rec1) == (1, "REC-20261213-000001")

    # Simulate clean backend process restart (clear any in-flight SQLite map & use new DB session)
    sequence_service._SQLITE_UNCOMMITTED.clear()

    with TestingSessionLocal() as db2:
        _, s2, ord2 = sequence_service.allocate_daily_order_number(db2, business_date=bdate)
        _, rs2, rec2 = sequence_service.allocate_daily_receipt_number(db2, business_date=bdate)
        db2.commit()
    assert (s2, ord2) == (2, "CB-20261213-00002")
    assert (rs2, rec2) == (2, "REC-20261213-000002")


def test_concurrent_order_and_receipt_number_allocations_are_unique():
    bdate = date(2026, 12, 13)
    worker_count = 12

    def _alloc_order() -> tuple[int, str]:
        with TestingSessionLocal() as db:
            _, seq, num = sequence_service.allocate_daily_order_number(db, business_date=bdate)
            db.commit()
            return seq, num

    def _alloc_receipt() -> tuple[int, str]:
        with TestingSessionLocal() as db:
            _, seq, num = sequence_service.allocate_daily_receipt_number(db, business_date=bdate)
            db.commit()
            return seq, num

    with ThreadPoolExecutor(max_workers=6) as pool:
        order_results = list(pool.map(lambda _: _alloc_order(), range(worker_count)))
        receipt_results = list(pool.map(lambda _: _alloc_receipt(), range(worker_count)))

    order_seqs = sorted(s for s, _ in order_results)
    order_nums = {n for _, n in order_results}
    assert order_seqs == list(range(1, worker_count + 1))
    assert len(order_nums) == worker_count
    assert all(re.fullmatch(r"CB-20261213-\d{5}", n) for n in order_nums)

    receipt_seqs = sorted(s for s, _ in receipt_results)
    receipt_nums = {n for _, n in receipt_results}
    assert receipt_seqs == list(range(1, worker_count + 1))
    assert len(receipt_nums) == worker_count
    assert all(re.fullmatch(r"REC-20261213-\d{6}", n) for n in receipt_nums)
