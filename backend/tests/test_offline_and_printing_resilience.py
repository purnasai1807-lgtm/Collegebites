from __future__ import annotations

import base64
import importlib.util
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.printers.escpos import (
    build_escpos_receipt_bytes,
    parse_escpos_realtime_status,
)
from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import Order
from app.models.payment import Payment, PrintAttempt, PrinterDevice, ReceiptPrintJob
from app.models.system import AuditLog, LocalTransactionJournal
from app.services import receipt_service
from tests.conftest import login_as


def _create_confirmed_order(
    client: TestClient,
    student_headers: dict,
    canteen_id: str,
    dish_id: str,
    idem_key: str,
    *,
    pay_id: str | None = None,
) -> dict:
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": canteen_id,
            "payment_method": "razorpay",
            "idempotency_key": idem_key,
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": dish_id, "quantity": 1, "special_instructions": "Extra hot"}],
        },
    )
    assert co.status_code == 201, co.text
    pending = co.json()
    pid = pay_id or f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=pending["razorpay_order_id"],
        razorpay_payment_id=pid,
    )
    ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student_headers,
        json={
            "order_id": pending["id"],
            "razorpay_order_id": pending["razorpay_order_id"],
            "razorpay_payment_id": pid,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert ver.status_code == 200, ver.text
    return ver.json()


def test_escpos_hardware_error_detection_and_kitchen_privacy():
    # Cover open (bit 0x04 on offline byte)
    st_cover = parse_escpos_realtime_status(0x12, 0x04, 0x00, error_byte=0x00)
    assert st_cover["is_online"] is False
    assert st_cover["failure_code"] == "cover_open"
    assert st_cover["hardware_flags"]["cover_open"] is True

    # Paper jam / auto-cutter error (bit 0x08 on error byte)
    st_jam = parse_escpos_realtime_status(0x12, 0x00, 0x00, error_byte=0x08)
    assert st_jam["is_online"] is False
    assert st_jam["failure_code"] == "paper_jam"
    assert st_jam["hardware_flags"]["paper_jam"] is True

    # Thermal error (bit 0x40 on error byte)
    st_therm = parse_escpos_realtime_status(0x12, 0x00, 0x00, error_byte=0x40)
    assert st_therm["is_online"] is False
    assert st_therm["failure_code"] == "thermal_error"

    # Paper roll exhausted (bits 0x60 on paper byte)
    st_out = parse_escpos_realtime_status(0x12, 0x00, 0x60, error_byte=0x00)
    assert st_out["is_online"] is False
    assert st_out["paper_status"] == "out_of_paper"
    assert st_out["failure_code"] == "out_of_paper"

    # Kitchen receipt must never expose customer mobile or payment reference; reprint prints DUPLICATE COPY / REPRINT
    sample_snap = {
        "brand": "COLLEGEBITES",
        "college_name": "ACE Engineering College",
        "canteen_name": "Main Canteen",
        "counter_name": "Counter 1",
        "receipt_number": "REC-TEST-001",
        "order_number": "CB-TEST-001",
        "pickup_token": "A101",
        "qr_payload": "CBQR.customer.secret",
        "order_date": "13-12-2026",
        "order_time": "10:15 AM",
        "estimated_pickup_time": "10:25 AM",
        "order_type": "pickup",
        "order_status": "PLACED",
        "customer_name": "Private Student",
        "customer_type_label": "Customer",
        "customer_mobile_masked": "******3210",
        "payment_reference": "pay_secret_ref_999",
        "payment_method": "upi",
        "payment_status": "PAID",
        "subtotal_amount": "60.00",
        "discount_amount": "0.00",
        "tax_amount": "0.00",
        "total_paid": "60.00",
        "items": [
            {
                "item_name": "Masala Dosa",
                "quantity": 1,
                "unit_price": "60.00",
                "line_subtotal": "60.00",
                "special_instructions": "Less oil",
                "customizations": [],
            }
        ],
        "pickup_instructions": ["Collect at Counter 1"],
    }
    kitchen_raw = build_escpos_receipt_bytes(
        sample_snap,
        is_reprint=True,
        reprint_number=1,
        qr_override="CBK.kitchen.token",
        qr_label="KITCHEN READY QR",
        is_kitchen_copy=True,
    )
    assert b"DUPLICATE COPY / REPRINT #1" in kitchen_raw
    assert b"CBK.kitchen.token" in kitchen_raw
    assert b"CBQR.customer.secret" not in kitchen_raw
    assert b"******3210" not in kitchen_raw
    assert b"pay_secret_ref_999" not in kitchen_raw
    assert b"Less oil" in kitchen_raw


def test_separate_customer_and_kitchen_printers_offline_disconnect_and_reconciliation(
    client: TestClient,
    clean_db_and_seed: Session,
):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    cashier = login_as(client, "cashier@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    cid = main["id"]
    dish = client.get(f"/api/v1/menus/canteens/{cid}/items").json()[0]

    # Register separate Counter (customer receipt) and Kitchen thermal printers — both start DISCONNECTED/OFFLINE
    reg_counter = client.post(
        "/api/v1/printing/kitchen/printers/register",
        headers=manager["headers"],
        json={
            "canteen_id": cid,
            "department": "counter",
            "device_name": "Counter Customer Printer 80mm",
            "connection_type": "local_usb",
            "paper_width": "80mm",
        },
    )
    assert reg_counter.status_code == 201, reg_counter.text
    counter_creds = reg_counter.json()
    counter_hdr = {
        "X-Print-Agent-Id": counter_creds["agent_id"],
        "X-Print-Agent-Token": counter_creds["agent_token"],
    }

    reg_kitchen = client.post(
        "/api/v1/printing/kitchen/printers/register",
        headers=manager["headers"],
        json={
            "canteen_id": cid,
            "department": "kitchen",
            "device_name": "Kitchen Prep Printer 80mm",
            "connection_type": "local_usb",
            "paper_width": "80mm",
        },
    )
    assert reg_kitchen.status_code == 201, reg_kitchen.text
    kitchen_creds = reg_kitchen.json()
    kitchen_hdr = {
        "X-Print-Agent-Id": kitchen_creds["agent_id"],
        "X-Print-Agent-Token": kitchen_creds["agent_token"],
    }

    # Confirm order while BOTH printers are disconnected — jobs must persist durably without failing checkout!
    paid = _create_confirmed_order(client, student["headers"], cid, dish["id"], "dual-printer-offline-1")
    oid = UUID(paid["id"])

    # Unauthorized customer cannot view print dashboard, reconcile, or reprint
    assert client.get(f"/api/v1/printing/dashboard?canteen_id={cid}", headers=student["headers"]).status_code == 403

    # Multiple staff roles access unified Print Management Dashboard showing BOTH customer & kitchen jobs
    dash_mgr = client.get(f"/api/v1/printing/dashboard?canteen_id={cid}&scope=all", headers=manager["headers"])
    dash_cash = client.get(f"/api/v1/printing/dashboard?canteen_id={cid}&scope=all", headers=cashier["headers"])
    assert dash_mgr.status_code == 200 and dash_cash.status_code == 200
    d = dash_mgr.json()
    assert d["summary"]["customer_receipt_count"] == 1
    assert d["summary"]["kitchen_receipt_count"] == 1
    assert d["summary"]["total_printers"] == 2
    assert d["summary"]["online_printers"] == 0

    # Counter printer connects -> claims ONLY customer_receipt (never kitchen_receipt)
    assert client.post(
        "/api/v1/printing/agent/heartbeat",
        headers=counter_hdr,
        json={"is_connected": True, "is_online": True, "paper_status": "available"},
    ).status_code == 200
    c_claim = client.post("/api/v1/printing/agent/jobs/claim", headers=counter_hdr).json()
    assert c_claim["claimed"] is True
    assert c_claim["job"]["job_type"] == "customer_receipt"
    c_raw = base64.b64decode(c_claim["escpos_base64"])
    assert b"CBQR." in c_raw
    assert b"CBK." not in c_raw

    # Complete customer receipt with confirmed ESC/POS real-time status
    c_comp = client.post(
        f"/api/v1/printing/agent/jobs/{c_claim['job']['id']}/complete",
        headers=counter_hdr,
        json={
            "printed_segment_index": len(c_claim["segments"]),
            "printed_byte_offset": c_claim["segments"][-1]["byte_end"],
            "delivery_stage": "confirmed",
            "completion_confirmed": True,
            "confirmation_source": "escpos_realtime_status",
        },
    )
    assert c_comp.status_code == 200
    assert c_comp.json()["delivery_stage"] == "confirmed"
    assert c_comp.json()["completion_confirmed"] is True

    # Verify PrintAttempts recorded durably
    attempts = client.get(f"/api/v1/printing/jobs/{c_claim['job']['id']}/attempts", headers=manager["headers"]).json()
    assert len(attempts) >= 2
    assert attempts[0]["completion_confirmed"] is True

    # Kitchen printer connects -> claims kitchen_receipt -> power cut mid-print -> outcome_unknown!
    assert client.post(
        "/api/v1/printing/agent/heartbeat",
        headers=kitchen_hdr,
        json={"is_connected": True, "is_online": True, "paper_status": "available"},
    ).status_code == 200
    k_claim = client.post("/api/v1/printing/agent/jobs/claim", headers=kitchen_hdr).json()
    assert k_claim["claimed"] is True
    assert k_claim["job"]["job_type"] == "kitchen_receipt"
    k_job_id = k_claim["job"]["id"]
    k_raw = base64.b64decode(k_claim["escpos_base64"])
    assert b"CBK." in k_raw and b"CBQR." not in k_raw

    # Simulate uncertain outcome after power loss / unverified slip
    fail_unc = client.post(
        f"/api/v1/printing/agent/jobs/{k_job_id}/fail",
        headers=kitchen_hdr,
        json={
            "error_message": "Printer powered off before final cut confirmation",
            "outcome_unknown": True,
            "failure_code": "outcome_unknown",
            "printed_segment_index": 2,
            "printed_byte_offset": 120,
        },
    )
    assert fail_unc.status_code == 200
    assert fail_unc.json()["status"] == "outcome_unknown"
    assert fail_unc.json()["delivery_stage"] == "uncertain"

    # Must NOT auto-claim or allow blind /retry from outcome_unknown (duplicate protection!)
    assert client.post("/api/v1/printing/agent/jobs/claim", headers=kitchen_hdr).json()["claimed"] is False
    assert client.post(f"/api/v1/printing/jobs/{k_job_id}/retry", headers=kitchen["headers"]).status_code == 409

    # Non-manager kitchen staff CANNOT cancel via reconcile (403)
    deny_cancel = client.post(
        f"/api/v1/printing/jobs/{k_job_id}/reconcile",
        headers=kitchen["headers"],
        json={"resolution": "cancel", "reason": "Unauthorized cancel attempt"},
    )
    assert deny_cancel.status_code == 403

    # Authorized staff reconciles via authorized_reprint -> creates DUPLICATE COPY / REPRINT without new order/payment!
    orders_before = len(clean_db_and_seed.scalars(select(Order)).all())
    payments_before = len(clean_db_and_seed.scalars(select(Payment)).all())

    reconciled = client.post(
        f"/api/v1/printing/jobs/{k_job_id}/reconcile",
        headers=kitchen["headers"],
        json={"resolution": "authorized_reprint", "reason": "Half receipt torn when power dropped"},
    )
    assert reconciled.status_code == 200, reconciled.text
    rec_data = reconciled.json()
    assert rec_data["reprint_job"] is not None
    assert rec_data["reprint_job"]["is_reprint"] is True
    assert rec_data["reprint_job"]["order_id"] == str(oid)

    # Confirm zero new orders or payments were created by reprint
    clean_db_and_seed.expire_all()
    assert len(clean_db_and_seed.scalars(select(Order)).all()) == orders_before
    assert len(clean_db_and_seed.scalars(select(Payment)).all()) == payments_before

    # Probe printer status endpoint logs audit & returns live status
    probe_res = client.post(
        f"/api/v1/printing/printers/{counter_creds['printer']['id']}/probe",
        headers=manager["headers"],
    )
    assert probe_res.status_code == 200
    assert probe_res.json()["last_successful_print_at"] is not None

    # Verify audit trail recorded reconciliation and probe
    audits = clean_db_and_seed.scalars(
        select(AuditLog).where(AuditLog.action.in_(("printer.job_reconciled_authorized_reprint", "printer.status_probed")))
    ).all()
    assert len(audits) >= 2


def test_backend_restart_recovery_nonblocking_queue_and_simultaneous_orders(
    client: TestClient,
    clean_db_and_seed: Session,
):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    cid = main["id"]
    dish = client.get(f"/api/v1/menus/canteens/{cid}/items").json()[0]

    # Confirm 3 orders rapidly (simulating simultaneous checkout confirmations)
    orders = [
        _create_confirmed_order(client, student["headers"], cid, dish["id"], f"sim-order-{i}-{uuid4().hex[:6]}")
        for i in range(3)
    ]
    tokens = {o["pickup_token_code"] for o in orders}
    assert len(tokens) == 3  # All unique tokens

    # Every confirmed order has exactly 1 customer_receipt + 1 kitchen_receipt job
    for o in orders:
        jobs = clean_db_and_seed.scalars(select(ReceiptPrintJob).where(ReceiptPrintJob.order_id == UUID(o["id"]))).all()
        assert sorted(j.job_type for j in jobs) == ["customer_receipt", "kitchen_receipt"]

    # Register kitchen printer
    reg = client.post(
        "/api/v1/printing/kitchen/printers/register",
        headers=manager["headers"],
        json={"canteen_id": cid, "department": "kitchen", "device_name": "Kitchen Recovery Printer", "connection_type": "local_usb"},
    ).json()
    agent_hdr = {"X-Print-Agent-Id": reg["agent_id"], "X-Print-Agent-Token": reg["agent_token"]}
    client.post(
        "/api/v1/printing/agent/heartbeat",
        headers=agent_hdr,
        json={"is_connected": True, "is_online": True, "paper_status": "available"},
    )

    # Claim Order 1 and fail it with future next_retry_at -> MUST NOT block Order 2 & Order 3!
    c1 = client.post("/api/v1/printing/agent/jobs/claim", headers=agent_hdr).json()
    assert c1["claimed"] is True
    j1_id = c1["job"]["id"]
    client.post(
        f"/api/v1/printing/agent/jobs/{j1_id}/fail",
        headers=agent_hdr,
        json={"error_message": "Temporary USB glitch", "retry_delay_seconds": 120},
    )

    # Next claim immediately picks Order 2 (not blocked by failed Order 1!)
    c2 = client.post("/api/v1/printing/agent/jobs/claim", headers=agent_hdr).json()
    assert c2["claimed"] is True
    assert c2["job"]["id"] != j1_id

    # Simulate backend restart while Order 2 is mid-printing (stale started_at)
    j2 = clean_db_and_seed.get(ReceiptPrintJob, UUID(c2["job"]["id"]))
    assert j2 is not None
    j2.started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    j2.last_printed_segment_index = 2
    j2.last_printed_byte_offset = 96
    clean_db_and_seed.commit()

    rec = receipt_service.recover_stale_print_jobs(clean_db_and_seed, stale_seconds=60)
    clean_db_and_seed.commit()
    assert rec["marked_interrupted"] == 1

    clean_db_and_seed.expire_all()
    j2_after = clean_db_and_seed.get(ReceiptPrintJob, UUID(c2["job"]["id"]))
    assert j2_after is not None
    assert j2_after.status == "interrupted"
    assert j2_after.last_printed_segment_index == 2  # Checkpoint preserved across restart!


def test_offline_sync_journal_ordering_dedup_conflict_resolution_and_security(
    client: TestClient,
    clean_db_and_seed: Session,
):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")

    # 1. Ping endpoint returns uncached connectivity state metadata
    ping = client.get("/api/v1/sync/ping")
    assert ping.status_code == 200
    assert "no-store" in (ping.headers.get("cache-control") or "").lower()
    assert ping.json()["status"] == "ok"
    assert ping.json()["local_network_capable"] is True

    # 2. Unauthorized student cannot submit offline staff sync journal batch
    assert (
        client.post(
            "/api/v1/sync/journal/batch",
            headers=student["headers"],
            json={"authority_id": "student-device", "entries": []},
        ).status_code
        == 403
    )

    main = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    dish = client.get(f"/api/v1/menus/canteens/{main['id']}/items").json()[0]
    paid = _create_confirmed_order(client, student["headers"], main["id"], dish["id"], f"sync-ord-{uuid4().hex[:8]}")

    # 3. Submit ordered offline batch (intentionally out-of-order in array; timestamps enforce accept -> start -> ready)
    #    PLUS an illegal offline payment confirmation attempt (must be blocked as conflict, never silently dropped!)
    batch_payload = {
        "authority_id": "kitchen-tablet-01",
        "entries": [
            {
                "local_reference": "ref-003-ready",
                "record_type": "kitchen_order_mark_ready",
                "client_timestamp": "2026-12-13T10:03:00Z",
                "payload": {"order_id": paid["id"]},
            },
            {
                "local_reference": "ref-001-accept",
                "record_type": "kitchen_order_accept",
                "client_timestamp": "2026-12-13T10:01:00Z",
                "payload": {"order_id": paid["id"]},
            },
            {
                "local_reference": "ref-002-prep",
                "record_type": "kitchen_order_start_prep",
                "client_timestamp": "2026-12-13T10:02:00Z",
                "payload": {"order_id": paid["id"]},
            },
            {
                "local_reference": "ref-004-illegal-pay",
                "record_type": "payment_confirm",
                "client_timestamp": "2026-12-13T10:04:00Z",
                "payload": {"order_id": paid["id"]},
            },
        ],
    }
    res1 = client.post("/api/v1/sync/journal/batch", headers=kitchen["headers"], json=batch_payload)
    assert res1.status_code == 200, res1.text
    b1 = res1.json()
    assert b1["synced_count"] == 3
    assert b1["conflict_count"] == 1
    assert b1["duplicate_count"] == 0
    # Chronological order verified
    assert [r["local_reference"] for r in b1["results"]] == [
        "ref-001-accept",
        "ref-002-prep",
        "ref-003-ready",
        "ref-004-illegal-pay",
    ]
    assert b1["results"][-1]["status"] == "conflict"
    assert "cannot be synchronized offline" in b1["results"][-1]["conflict_reason"]

    # 4. Replaying identical batch deduplicates cleanly with zero duplicate side effects
    res2 = client.post("/api/v1/sync/journal/batch", headers=kitchen["headers"], json=batch_payload)
    assert res2.status_code == 200
    assert res2.json()["duplicate_count"] == 4
    assert res2.json()["synced_count"] == 0

    # 5. Direct kitchen endpoint X-Idempotency-Key deduplication persists in LocalTransactionJournal
    idem = f"k-direct-{uuid4().hex[:8]}"
    p1 = client.post(
        f"/api/v1/kitchen/orders/{paid['id']}/priority",
        headers={**kitchen["headers"], "X-Idempotency-Key": idem},
        json={"is_priority": True},
    )
    p2 = client.post(
        f"/api/v1/kitchen/orders/{paid['id']}/priority",
        headers={**kitchen["headers"], "X-Idempotency-Key": idem},
        json={"is_priority": True},
    )
    assert p1.status_code == 200 and p2.status_code == 200
    assert p1.json()["is_priority"] is True

    # Journal audit endpoint returns all durable records (never silently discarded)
    journal_rows = client.get("/api/v1/sync/journal?authority_id=kitchen-tablet-01", headers=kitchen["headers"]).json()
    assert len(journal_rows) == 4


def test_print_agent_spool_state_crash_recovery(tmp_path: Path):
    agent_path = Path(__file__).resolve().parents[2] / "print-agent" / "print_agent.py"
    spec = importlib.util.spec_from_file_location("cb_print_agent", agent_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cb_print_agent"] = mod
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop("cb_print_agent", None)

    spool_file = tmp_path / "spool.json"
    store1 = mod.SpoolStateStore(spool_file)
    store1.mark_in_flight("job-123", "CB-2026-0001", seg_idx=2, byte_off=140, supports_resume=False)

    # Simulate process crash and restart with fresh SpoolStateStore reading persisted disk file
    store2 = mod.SpoolStateStore(spool_file)
    assert store2.in_flight_job is not None
    store2.recover_unacknowledged_crash()
    assert store2.in_flight_job is None
    assert len(store2.pending_acks) == 1
    ack = store2.pending_acks[0]
    assert ack["path"] == "/printing/agent/jobs/job-123/fail"
    assert ack["payload"]["outcome_unknown"] is True
    assert ack["payload"]["printed_byte_offset"] == 140
