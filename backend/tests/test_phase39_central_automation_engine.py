"""
Phase 2 (Central Automation Engine) Verification Suite:
- Transactional outbox emission & processing across full order/payment/token/counter/kitchen/pickup/analytics lifecycle
- Strict idempotent deduplication (`event_key`) and replay safety
- Savepoint-isolated failure handling, exponential backoff retry, secret scrubbing, and dead-letter escalation
- Crash / restart recovery (stale `processing` lock reclamation + pending drain + maintenance sweep)
- Emergency governance kill-switch isolation (essential lifecycle continues; non-essential skips)
- Verification of fixed pre-existing automation bugs (`escalate_overdue_orders` kwarg, `PaymentReconciliation` discrepancy count, `executions/{id}/retry`)
- RBAC enforcement on automation event & recovery endpoints
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.integrations.razorpay_client import razorpay_gateway
from app.models.campus_ops import AutomationEvent, AutomationExecution, AutomationWorkflow, OperationalIncident
from app.models.payment import Payment, PaymentReconciliation
from app.models.system import SystemEvent
from app.services import automation_service, event_engine_service, maintenance_service
from tests.conftest import TestingSessionLocal, login_as


def _main_canteen_id(client: TestClient) -> str:
    return next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")["id"]


def _checkout_and_verify_razorpay(client: TestClient, student_headers: dict, cid: str) -> dict:
    items = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    food = next(it for it in items if it.get("is_available", True))
    co = client.post(
        "/api/v1/orders/checkout",
        headers=student_headers,
        json={
            "canteen_id": cid,
            "order_type": "pickup",
            "order_channel": "web",
            "payment_method": "razorpay",
            "idempotency_key": f"p39-{uuid4().hex[:12]}",
            "use_cart": False,
            "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
            "accepted_policy": True,
        },
    )
    assert co.status_code == 201, co.text
    order = co.json()
    rzp_oid = order["razorpay_order_id"]
    rzp_pid = f"pay_{uuid4().hex[:14]}"
    sig = razorpay_gateway.compute_test_payment_signature(
        razorpay_order_id=rzp_oid,
        razorpay_payment_id=rzp_pid,
    )
    ver = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=student_headers,
        json={
            "order_id": order["id"],
            "razorpay_order_id": rzp_oid,
            "razorpay_payment_id": rzp_pid,
            "razorpay_signature": sig,
            "payment_method": "upi",
        },
    )
    assert ver.status_code == 200, ver.text
    return ver.json()


def test_01_full_order_lifecycle_emits_and_processes_correlated_events(client: TestClient):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    cid = _main_canteen_id(client)

    # 1. Unpaid order must NOT create active order/token/kitchen events
    items = client.get(f"/api/v1/menus/canteens/{cid}/items").json()
    unpaid = client.post(
        "/api/v1/orders/checkout",
        headers=student["headers"],
        json={
            "canteen_id": cid,
            "payment_method": "razorpay",
            "use_cart": False,
            "direct_items": [{"food_item_id": items[0]["id"], "quantity": 1}],
            "accepted_policy": True,
        },
    )
    assert unpaid.status_code == 201, unpaid.text
    unpaid_id = unpaid.json()["id"]
    unpaid_events = client.get(
        f"/api/v1/command-center/automation/events?aggregate_id={unpaid_id}",
        headers=admin["headers"],
    ).json()
    unpaid_types = {e["event_type"] for e in unpaid_events}
    assert "order.activated" not in unpaid_types
    assert "token.generated" not in unpaid_types
    assert "kitchen.dispatched" not in unpaid_types

    # 2. Verified Razorpay order -> kitchen accept -> preparing -> ready -> handover
    order = _checkout_and_verify_razorpay(client, student["headers"], cid)
    oid = order["id"]

    assert client.post(f"/api/v1/kitchen/orders/{oid}/accept", headers=kitchen["headers"]).status_code == 200
    assert client.post(f"/api/v1/kitchen/orders/{oid}/start-preparing", headers=kitchen["headers"]).status_code == 200
    assert client.post(f"/api/v1/kitchen/orders/{oid}/mark-ready", headers=kitchen["headers"]).status_code == 200
    ho = client.post(
        "/api/v1/pickup/handover",
        headers=manager["headers"],
        json={"order_id": oid, "verification_method": "manual_token"},
    )
    assert ho.status_code == 200, ho.text

    # Verify correlated event chain in PostgreSQL outbox
    with TestingSessionLocal() as db:
        evs = list(
            db.scalars(
                select(AutomationEvent)
                .where(AutomationEvent.correlation_id == f"order:{oid}")
                .order_by(AutomationEvent.created_at.asc())
            ).all()
        )
    ev_types = {e.event_type for e in evs}
    for required in (
        "payment.verified",
        "order.activated",
        "token.generated",
        "counter.assigned",
        "kitchen.dispatched",
        "inventory.consumed",
        "order.prep_updated",
        "pickup.ready",
        "order.completed",
        "analytics.updated",
    ):
        assert required in ev_types, f"Missing lifecycle event {required}; got {ev_types}"
    assert all(e.status == "processed" for e in evs), [(e.event_type, e.status, e.last_error) for e in evs]

    # Metrics API reports healthy processed counts
    metrics = client.get("/api/v1/command-center/automation/events/metrics", headers=admin["headers"])
    assert metrics.status_code == 200
    mdata = metrics.json()
    assert mdata["processed_count"] >= len(evs)
    assert mdata["dead_letter_count"] == 0


def test_02_idempotency_retry_backoff_dlq_secret_scrubbing_and_manual_recovery(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")

    attempts_seen = {"count": 0, "should_fail": True}

    def _flaky_handler(_db, _ev):
        attempts_seen["count"] += 1
        if attempts_seen["should_fail"]:
            raise RuntimeError("Upstream failed with Bearer super_secret_tok_999 and rzp_live_abc12345")
        return {"recovered_ok": True, "attempt": attempts_seen["count"]}

    event_engine_service.EVENT_HANDLERS["test.flaky_op"] = _flaky_handler
    try:
        with TestingSessionLocal() as db:
            ev1, created1 = event_engine_service.emit_event(
                db,
                event_type="test.flaky_op",
                event_key="test.flaky_op:dedup-1",
                aggregate_type="system",
                aggregate_id="sys-1",
                payload={"api_key": "raw_secret_key", "pickup_token": "A001", "note": "Bearer xyz123"},
                max_attempts=2,
                auto_dispatch=False,
            )
            ev2, created2 = event_engine_service.emit_event(
                db,
                event_type="test.flaky_op",
                event_key="test.flaky_op:dedup-1",
                aggregate_type="system",
                aggregate_id="sys-1",
                auto_dispatch=False,
            )
            db.commit()
            assert created1 is True and created2 is False
            assert ev1.id == ev2.id
            # Secret scrubbing verified on payload while keeping benign pickup_token
            assert ev1.payload_json["api_key"] == "[REDACTED]"
            assert ev1.payload_json["pickup_token"] == "A001"
            assert "[REDACTED]" in ev1.payload_json["note"]
            eid = ev1.id

            # Attempt 1 fails -> retry_scheduled with exponential backoff & scrubbed error
            r1 = event_engine_service.process_event(db, eid, worker_id="test")
            assert r1["status"] == "retry_scheduled"
            assert r1["attempts"] == 1
            assert r1["next_retry_at"] is not None
            assert "super_secret_tok_999" not in (r1["last_error"] or "")
            assert "rzp_live_abc12345" not in (r1["last_error"] or "")

            # Attempt 2 exhausts max_attempts -> dead_letter + SystemEvent + OperationalIncident
            r2 = event_engine_service.process_event(db, eid, worker_id="test")
            assert r2["status"] == "dead_letter"
            assert r2["attempts"] == 2

            sys_ev = db.scalar(
                select(SystemEvent).where(SystemEvent.event_code == "automation_event_dead_letter")
            )
            inc = db.scalar(
                select(OperationalIncident).where(OperationalIncident.related_entity_id == str(eid))
            )
            assert sys_ev is not None
            assert inc is not None

        # Fix handler & trigger manual recovery via API
        attempts_seen["should_fail"] = False
        rec = client.post(
            f"/api/v1/command-center/automation/events/{eid}/retry",
            headers=admin["headers"],
        )
        assert rec.status_code == 200, rec.text
        assert rec.json()["status"] == "processed"
        assert rec.json()["result"]["recovered_ok"] is True

        # Idempotent replay on already processed event does NOT re-run handler
        before_calls = attempts_seen["count"]
        with TestingSessionLocal() as db:
            replay = event_engine_service.process_event(db, eid, worker_id="test")
            assert replay["already_processed"] is True
        assert attempts_seen["count"] == before_calls
    finally:
        event_engine_service.EVENT_HANDLERS.pop("test.flaky_op", None)


def test_03_restart_recovery_reclaims_stale_locks_and_drains_pending(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    cid = UUID(_main_canteen_id(client))

    with TestingSessionLocal() as db:
        # 1. Pending event left uncommitted to handler (simulating post-commit crash)
        ev_pending, _ = event_engine_service.emit_event(
            db,
            event_type="analytics.updated",
            event_key="test.recovery.pending.1",
            aggregate_type="canteen",
            aggregate_id=str(cid),
            canteen_id=cid,
            payload={"reason": "crash_pending_test"},
            auto_dispatch=False,
        )
        # 2. Stale locked `processing` event (simulating dead worker process)
        ev_stale, _ = event_engine_service.emit_event(
            db,
            event_type="analytics.updated",
            event_key="test.recovery.stale.1",
            aggregate_type="canteen",
            aggregate_id=str(cid),
            canteen_id=cid,
            payload={"reason": "crash_stale_lock_test"},
            auto_dispatch=False,
        )
        ev_stale.status = "processing"
        ev_stale.locked_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        ev_stale.locked_by = "crashed-worker-pid-99"
        db.commit()
        p_id, s_id = ev_pending.id, ev_stale.id

    rec = client.post(
        "/api/v1/command-center/automation/events/recover?limit=20&stale_lock_seconds=60",
        headers=admin["headers"],
    )
    assert rec.status_code == 200, rec.text
    body = rec.json()
    assert body["recovered_stale_locks"] >= 1
    assert body["processed_count"] >= 2

    with TestingSessionLocal() as db:
        assert db.get(AutomationEvent, p_id).status == "processed"
        assert db.get(AutomationEvent, s_id).status == "processed"


def test_04_governance_kill_switch_preserves_essential_events_and_bugfixes_work(client: TestClient):
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    owner = login_as(client, "owner@collegebites.edu", "Owner@12345")
    cid = _main_canteen_id(client)

    # RBAC: customer and COLLEGE_OWNER strictly forbidden from automation event APIs
    for actor in (student, owner):
        assert client.get("/api/v1/command-center/automation/events", headers=actor["headers"]).status_code == 403
        assert client.get("/api/v1/command-center/automation/events/metrics", headers=actor["headers"]).status_code == 403
        assert client.post("/api/v1/command-center/automation/events/recover", headers=actor["headers"]).status_code == 403

    # Governance kill-switch pauses non-essential events, NOT essential order activation
    assert (
        client.post(
            "/api/v1/command-center/governance/emergency-toggle",
            headers=admin["headers"],
            json={"enabled": False, "reason": "Phase 2 kill-switch drill"},
        ).status_code
        == 200
    )
    with TestingSessionLocal() as db:
        ev_non_ess, _ = event_engine_service.emit_event(
            db,
            event_type="analytics.updated",
            event_key="test.non_essential.override.1",
            aggregate_type="canteen",
            aggregate_id=cid,
            is_essential=False,
            auto_dispatch=False,
        )
        db.commit()
        res_skip = event_engine_service.process_event(db, ev_non_ess.id, worker_id="test")
        assert res_skip["status"] == "skipped_override"

    # Essential payment/order activation still succeeds cleanly while override is active!
    order = _checkout_and_verify_razorpay(client, student["headers"], cid)
    assert order["status"] == "PLACED"
    assert order["pickup_token_code"]

    # Re-enable automation
    assert (
        client.post(
            "/api/v1/command-center/governance/emergency-toggle",
            headers=admin["headers"],
            json={"enabled": True, "reason": "Drill complete"},
        ).status_code
        == 200
    )

    # Bugfix 1: `wf_delayed_order_escalation` executes without TypeError on keyword-only canteen_id
    wfs = client.get("/api/v1/command-center/workflows", headers=admin["headers"]).json()
    delay_wf = next(w for w in wfs if w["workflow_key"] == "wf_delayed_order_escalation")
    wf_res = client.post(
        f"/api/v1/command-center/workflows/{delay_wf['id']}/execute",
        headers=admin["headers"],
        json={"canteen_id": cid, "dedup_key": "p2-delay-wf-fix-test"},
    )
    assert wf_res.status_code == 200, wf_res.text
    assert wf_res.json()["status"] == "executed", wf_res.json()

    # Bugfix 2: `POST /executions/{id}/retry` recovers a failed workflow execution
    with TestingSessionLocal() as db:
        wf_obj = db.scalar(select(AutomationWorkflow).where(AutomationWorkflow.workflow_key == "wf_delayed_order_escalation"))
        failed_ex = AutomationExecution(
            workflow_id=wf_obj.id,
            canteen_id=UUID(cid),
            status="failed",
            error_message="Simulated transient failure",
            retry_count=1,
            trigger_evidence_json={},
            proposed_action_json={"action_type": wf_obj.action_type},
        )
        db.add(failed_ex)
        db.commit()
        failed_ex_id = failed_ex.id

    retried = client.post(
        f"/api/v1/command-center/executions/{failed_ex_id}/retry",
        headers=admin["headers"],
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "executed"
    assert retried.json()["retry_count"] == 2

    # Bugfix 3: Command Center unified-status accurately counts PaymentReconciliation(status='discrepancy')
    with TestingSessionLocal() as db:
        pay = db.scalar(select(Payment).where(Payment.order_id == UUID(order["id"])))
        db.add(
            PaymentReconciliation(
                payment_id=pay.id,
                order_id=pay.order_id,
                gateway_provider="razorpay",
                expected_amount=pay.amount,
                settled_amount=Decimal("0.00"),
                discrepancy_amount=pay.amount,
                status="discrepancy",
                discrepancy_type="amount_mismatch",
                reconciliation_source="auto",
            )
        )
        db.commit()

    uni = client.get("/api/v1/command-center/unified-status", headers=admin["headers"])
    assert uni.status_code == 200, uni.text
    assert uni.json()["payments_razorpay_24h"]["open_reconciliation_discrepancies"] >= 1

    # Maintenance sweep runs automation_event_recovery cleanly
    with TestingSessionLocal() as db:
        mres = maintenance_service.run_scheduled_maintenance(db, trigger="test_phase2")
        assert "automation_event_recovery" in mres
        assert mres["status"] == "ok"
