from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import Order
from app.models.payment import OrderHandoverRecord, OrderQRCode
from app.models.system import AuditLog
from tests.conftest import login_as


def _checkout_order(client: TestClient, headers: dict, canteen_id: str, food_id: str, qty: int = 1) -> dict:
    res = client.post(
        "/api/v1/orders/checkout",
        headers=headers,
        json={
            "canteen_id": canteen_id,
            "order_type": "pickup",
            "order_channel": "web",
            "payment_method": "razorpay",
            "idempotency_key": f"qr40-{uuid4().hex[:12]}",
            "accepted_policy": True,
            "use_cart": False,
            "direct_items": [{"food_item_id": food_id, "quantity": qty}],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _verify_payment(client: TestClient, headers: dict, order: dict) -> dict:
    pay_id = f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=order["razorpay_order_id"],
        razorpay_payment_id=pay_id,
    )
    res = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=headers,
        json={
            "order_id": order["id"],
            "razorpay_order_id": order["razorpay_order_id"],
            "razorpay_payment_id": pay_id,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_qr_persistence_across_refresh_logout_login_and_failed_payment_isolation(
    client: TestClient, clean_db_and_seed
):
    """
    Scenarios 1, 2, 3, 10:
    - Failed / pending payment never generates QR, token, or allows verification.
    - Verified payment generates one unique signed CBQR with server-stored 30m validity.
    - Page refresh AND logout -> re-login return the exact same QR and non-resetting server countdown.
    """
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    pickup = login_as(client, "pickup@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    # Scenario 10: Unpaid -> Failed payment must NEVER create a QR record
    unpaid = _checkout_order(client, student["headers"], main["id"], food["id"])
    assert unpaid["qr_token_raw"] is None
    assert unpaid["qr_verification_token"] is None
    assert clean_db_and_seed.scalar(select(OrderQRCode).where(OrderQRCode.order_id == UUID(unpaid["id"]))) is None

    fail_res = client.post(
        "/api/v1/payments/razorpay/fail",
        headers=student["headers"],
        json={
            "order_id": unpaid["id"],
            "razorpay_order_id": unpaid["razorpay_order_id"],
            "reason": "Bank declined UPI",
        },
    )
    assert fail_res.status_code == 200
    assert fail_res.json()["qr_token_raw"] is None
    assert clean_db_and_seed.scalar(select(OrderQRCode).where(OrderQRCode.order_id == UUID(unpaid["id"]))) is None

    # Staff looking up failed order number receives PAYMENT_FAILED and cannot collect
    failed_verify = client.post(
        "/api/v1/pickup/verify",
        headers=pickup["headers"],
        json={"order_number": unpaid["order_number"]},
    )
    assert failed_verify.status_code == 200
    assert failed_verify.json()["valid"] is False
    assert failed_verify.json()["can_handover"] is False
    assert failed_verify.json()["verification_status"] == "PAYMENT_FAILED"
    assert failed_verify.json()["result_code"] == "PAYMENT_FAILED"

    # Scenario 1: Verified payment generates unique CBQR + server validity timestamps + PNG download
    paid = _verify_payment(client, student["headers"], _checkout_order(client, student["headers"], main["id"], food["id"]))
    oid = UUID(paid["id"])
    qr_url_1 = paid["qr_token_raw"]
    qr_tok_1 = paid["qr_verification_token"]
    qr_exp_1 = paid["qr_expires_at"]
    assert qr_url_1 and "#token=CBQR." in qr_url_1
    assert qr_tok_1 and qr_tok_1.startswith("CBQR.")
    assert qr_exp_1 is not None
    assert 1790 <= int(paid["qr_remaining_seconds"]) <= 1805

    # Download QR PNG works cleanly
    png_res = client.get(f"/api/v1/tokens/receipts/{paid['order_number']}/qr.png", headers=student["headers"])
    assert png_res.status_code == 200
    assert png_res.headers["content-type"] == "image/png"
    assert png_res.content[:8] == b"\x89PNG\r\n\x1a\n"

    # Scenario 2: Refreshing order page & receipt multiple times returns identical QR & deadline
    refreshed_1 = client.get(f"/api/v1/orders/{paid['order_number']}", headers=student["headers"]).json()
    refreshed_2 = client.get(f"/api/v1/orders/{paid['order_number']}", headers=student["headers"]).json()
    rec_1 = client.get(f"/api/v1/tokens/receipts/{paid['order_number']}", headers=student["headers"]).json()
    assert refreshed_1["qr_token_raw"] == qr_url_1
    assert refreshed_2["qr_token_raw"] == qr_url_1
    assert refreshed_2["qr_verification_token"] == qr_tok_1
    assert refreshed_2["qr_expires_at"] == qr_exp_1
    assert rec_1["qr_payload"] == qr_url_1

    # Scenario 3: Customer logs out and logs back in -> identical QR & deadline preserved
    logout_res = client.post("/api/v1/auth/logout", headers=student["headers"])
    assert logout_res.status_code in (200, 204)
    student_relogin = login_as(client, "student@collegebites.edu", "Student@12345")
    after_relogin = client.get(f"/api/v1/orders/{paid['order_number']}", headers=student_relogin["headers"]).json()
    assert after_relogin["qr_token_raw"] == qr_url_1
    assert after_relogin["qr_verification_token"] == qr_tok_1
    assert after_relogin["qr_expires_at"] == qr_exp_1
    qr_rows = clean_db_and_seed.scalars(select(OrderQRCode).where(OrderQRCode.order_id == oid)).all()
    assert len(qr_rows) == 1


def test_qr_scan_states_mode_trap_immunity_expiry_extension_and_kitchen_delay(
    client: TestClient, clean_db_and_seed
):
    """
    Scenarios 4, 5, 6, 7, 8, 9, 11, 13:
    - Customer blocked from staff verification/extension/handover endpoints (403).
    - Invalid QR -> INVALID; unknown manual token/order -> ORDER_NOT_FOUND.
    - Order not ready -> NOT_READY & handover blocked.
    - Ready order -> VALID via raw CBQR, full URL, URL-encoded payload, mode-trap pickup_token field, and manual token fallback.
    - Expired QR -> EXPIRED & handover blocked until authorized extension with recorded reason is granted.
    - Kitchen delay -> legitimate QR auto-extended with audited reason and remains usable past 30 minutes.
    """
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    pickup_c2 = login_as(client, "pickup@collegebites.edu", "Staff@12345")  # Seeded counter-locked to Counter 2
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")  # Authorized for both Counter 1 & Counter 2

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    ord_a = _verify_payment(client, student["headers"], _checkout_order(client, student["headers"], main["id"], food["id"], qty=2))
    oid_a = UUID(ord_a["id"])

    # Customer RBAC isolation (403 on all staff pickup endpoints)
    assert client.post("/api/v1/pickup/verify", headers=student["headers"], json={"qr_payload": ord_a["qr_token_raw"]}).status_code == 403
    assert client.post("/api/v1/pickup/handover", headers=student["headers"], json={"order_id": ord_a["id"]}).status_code == 403
    assert (
        client.post(
            f"/api/v1/pickup/orders/{ord_a['id']}/extend-qr",
            headers=student["headers"],
            json={"additional_minutes": 15, "reason": "Unauthorized self-extend"},
        ).status_code
        == 403
    )

    # Counter-locked staff on Counter 2 scanning Counter 1 order gets WRONG_COUNTER
    wrong_cnt = client.post(
        "/api/v1/pickup/verify",
        headers=pickup_c2["headers"],
        json={"qr_payload": ord_a["qr_token_raw"]},
    ).json()
    assert wrong_cnt["valid"] is False
    assert wrong_cnt["verification_status"] == "WRONG_COUNTER"
    assert wrong_cnt["result_code"] == "WRONG_COUNTER"

    # Scenario 5: Invalid QR & Order Not Found
    bad_sig = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"qr_payload": "CBQR.tampered_token_payload.000000000000000000000000"},
    ).json()
    assert bad_sig["valid"] is False
    assert bad_sig["verification_status"] == "INVALID"
    assert bad_sig["result_code"] == "INVALID_QR"
    assert bad_sig["items"] == []

    missing_ord = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"order_number": "CB-20990101-999999"},
    ).json()
    assert missing_ord["valid"] is False
    assert missing_ord["verification_status"] == "ORDER_NOT_FOUND"
    assert missing_ord["result_code"] == "ORDER_NOT_FOUND"

    # Scenario 7: Order NOT READY -> collection blocked
    not_ready = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"qr_payload": ord_a["qr_token_raw"], "counter_id": ord_a["counter_id"]},
    ).json()
    assert not_ready["valid"] is False
    assert not_ready["can_handover"] is False
    assert not_ready["verification_status"] == "NOT_READY"
    assert not_ready["result_code"] == "ORDER_NOT_READY"
    assert len(not_ready["items"]) == 1
    assert (
        client.post(
            "/api/v1/pickup/handover",
            headers=manager["headers"],
            json={"order_id": ord_a["id"], "counter_id": ord_a["counter_id"], "verification_method": "qr_scan"},
        ).status_code
        == 409
    )

    # Mark Order A READY promptly (on-time)
    mk_ready = client.post(f"/api/v1/kitchen/orders/{ord_a['id']}/mark-ready", headers=kitchen["headers"])
    assert mk_ready.status_code == 200

    # Scenario 4 & 8: Valid QR works via URL, URL-encoded string, raw CBQR token, AND mode-trap `pickup_token` field!
    for variant_payload in (
        {"qr_payload": ord_a["qr_token_raw"], "counter_id": ord_a["counter_id"]},
        {"qr_payload": quote(ord_a["qr_token_raw"], safe=""), "counter_id": ord_a["counter_id"]},
        {"qr_payload": ord_a["qr_verification_token"], "counter_id": ord_a["counter_id"]},
        {"pickup_token": ord_a["qr_token_raw"], "counter_id": ord_a["counter_id"]},  # Mode-trap regression guard!
        {"pickup_token": ord_a["pickup_token_code"], "canteen_id": main["id"], "counter_id": ord_a["counter_id"]},
    ):
        v_ok = client.post("/api/v1/pickup/verify", headers=manager["headers"], json=variant_payload).json()
        assert v_ok["valid"] is True, variant_payload
        assert v_ok["can_handover"] is True
        assert v_ok["verification_status"] == "VALID"
        assert v_ok["result_code"] == "VALID_ORDER"
        assert v_ok["order_number"] == ord_a["order_number"]
        assert v_ok["pickup_token"] == ord_a["pickup_token_code"]

    # Scenario 6: Simulate 30-minute QR validity expiring after on-time READY -> EXPIRED until authorized extension
    past_exp = datetime.now(timezone.utc) - timedelta(minutes=5)
    past_paid = past_exp - timedelta(minutes=30)
    clean_db_and_seed.execute(
        update(Order).where(Order.id == oid_a).values(confirmed_at=past_paid, prep_deadline_at=past_exp)
    )
    clean_db_and_seed.execute(
        update(OrderQRCode)
        .where(OrderQRCode.order_id == oid_a)
        .values(issued_at=past_paid, valid_until=past_exp, expires_at=past_exp, extended_until=None)
    )
    clean_db_and_seed.commit()

    exp_scan = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"qr_payload": ord_a["qr_token_raw"], "counter_id": ord_a["counter_id"]},
    ).json()
    assert exp_scan["valid"] is False
    assert exp_scan["can_handover"] is False
    assert exp_scan["verification_status"] == "EXPIRED"
    assert exp_scan["result_code"] == "EXPIRED"
    assert exp_scan["can_extend_qr"] is True

    # Manual token lookup also enforces expiry (cannot silently bypass expired QR!)
    exp_manual = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"pickup_token": ord_a["pickup_token_code"], "canteen_id": main["id"], "counter_id": ord_a["counter_id"]},
    ).json()
    assert exp_manual["result_code"] == "EXPIRED"
    assert exp_manual["can_handover"] is False

    # Direct handover blocked while expired
    assert (
        client.post(
            "/api/v1/pickup/handover",
            headers=manager["headers"],
            json={"order_id": ord_a["id"], "counter_id": ord_a["counter_id"], "verification_method": "qr_scan"},
        ).status_code
        == 409
    )

    # Authorized staff grants +15m extension with recorded reason -> unlocks verification & handover
    ext_res = client.post(
        f"/api/v1/pickup/orders/{ord_a['id']}/extend-qr",
        headers=manager["headers"],
        json={"additional_minutes": 15, "reason": "Student delayed by lab exam; ID verified"},
    )
    assert ext_res.status_code == 200, ext_res.text
    ext_data = ext_res.json()
    assert ext_data["valid"] is True
    assert ext_data["can_handover"] is True
    assert ext_data["verification_status"] == "VALID"
    assert ext_data["qr_extension_reason"] == "Student delayed by lab exam; ID verified"

    audit_ext = clean_db_and_seed.scalar(
        select(AuditLog).where(AuditLog.action == "pickup.qr_extended", AuditLog.entity_id == ord_a["order_number"])
    )
    assert audit_ext is not None

    # Complete handover -> Scenario 8 & 9
    ho_ok = client.post(
        "/api/v1/pickup/handover",
        headers=manager["headers"],
        json={"order_id": ord_a["id"], "counter_id": ord_a["counter_id"], "verification_method": "qr_scan"},
    )
    assert ho_ok.status_code == 200, ho_ok.text
    assert ho_ok.json()["handed_over_by_user_id"] == manager["user"]["id"]

    dup_scan = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"qr_payload": ord_a["qr_token_raw"], "counter_id": ord_a["counter_id"]},
    ).json()
    assert dup_scan["valid"] is False
    assert dup_scan["can_handover"] is False
    assert dup_scan["verification_status"] == "ALREADY_COLLECTED"
    assert dup_scan["result_code"] == "ALREADY_COLLECTED"

    # Scenario 11: Kitchen delay beyond 30 minutes auto-extends QR validity with audited reason
    # (Order B lands on Counter 2, where pickup_c2 is assigned!)
    ord_b = _verify_payment(client, student["headers"], _checkout_order(client, student["headers"], main["id"], food["id"]))
    oid_b = UUID(ord_b["id"])
    old_paid = datetime.now(timezone.utc) - timedelta(minutes=38)
    old_dl = old_paid + timedelta(minutes=30)  # 8 minutes ago!
    clean_db_and_seed.execute(
        update(Order)
        .where(Order.id == oid_b)
        .values(confirmed_at=old_paid, prep_deadline_at=old_dl, is_delayed=True, delayed_at=old_dl)
    )
    clean_db_and_seed.execute(
        update(OrderQRCode).where(OrderQRCode.order_id == oid_b).values(issued_at=old_paid, valid_until=old_dl)
    )
    clean_db_and_seed.commit()

    # While still PLACED past 30m, scanning returns NOT_READY (NEVER EXPIRED!)
    still_cooking = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"qr_payload": ord_b["qr_token_raw"], "counter_id": ord_b["counter_id"]},
    ).json()
    assert still_cooking["verification_status"] == "NOT_READY"
    assert still_cooking["result_code"] == "ORDER_NOT_READY"

    # Kitchen marks delayed order READY -> auto-extends QR 30m from READY with recorded reason!
    assert client.post(f"/api/v1/kitchen/orders/{ord_b['id']}/mark-ready", headers=kitchen["headers"]).status_code == 200
    delayed_pickup = client.post(
        "/api/v1/pickup/verify",
        headers=manager["headers"],
        json={"qr_payload": ord_b["qr_token_raw"], "counter_id": ord_b["counter_id"]},
    ).json()
    assert delayed_pickup["valid"] is True
    assert delayed_pickup["can_handover"] is True
    assert delayed_pickup["verification_status"] == "VALID"
    assert delayed_pickup["qr_extended_until"] is not None
    assert delayed_pickup["qr_extension_reason"] is not None


def test_concurrent_two_staff_simultaneous_handover_allows_strictly_one(
    client: TestClient, clean_db_and_seed
):
    """
    Scenario 12: Two staff members confirm collection simultaneously -> strictly one succeeds (200)
    and all concurrent duplicates fail cleanly (409) with a single OrderHandoverRecord in DB.
    """
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    cashier_staff = login_as(client, "cashier@collegebites.edu", "Staff@12345")
    manager_staff = login_as(client, "manager@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]

    ord_race = _verify_payment(client, student["headers"], _checkout_order(client, student["headers"], main["id"], food["id"]))
    assert client.post(f"/api/v1/kitchen/orders/{ord_race['id']}/mark-ready", headers=kitchen["headers"]).status_code == 200

    # Both staff members verify the QR simultaneously
    for hdrs in (cashier_staff["headers"], manager_staff["headers"]):
        ver = client.post(
            "/api/v1/pickup/verify",
            headers=hdrs,
            json={"qr_payload": ord_race["qr_token_raw"], "counter_id": ord_race["counter_id"]},
        )
        assert ver.status_code == 200 and ver.json()["can_handover"] is True

    # Both staff members submit /pickup/handover simultaneously across 4 worker threads
    staff_headers_pool = [
        cashier_staff["headers"],
        manager_staff["headers"],
        cashier_staff["headers"],
        manager_staff["headers"],
    ]

    def _attempt_handover(hdrs: dict) -> int:
        res = client.post(
            "/api/v1/pickup/handover",
            headers=hdrs,
            json={
                "order_id": ord_race["id"],
                "counter_id": ord_race["counter_id"],
                "verification_method": "qr_scan",
            },
        )
        return res.status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(_attempt_handover, staff_headers_pool))

    assert statuses.count(200) == 1, f"Expected strictly 1 successful handover, got {statuses}"
    assert statuses.count(409) == 3, f"Expected 3 rejected duplicate handovers, got {statuses}"

    clean_db_and_seed.expire_all()
    handovers = clean_db_and_seed.scalars(
        select(OrderHandoverRecord).where(OrderHandoverRecord.order_id == UUID(ord_race["id"]))
    ).all()
    assert len(handovers) == 1
