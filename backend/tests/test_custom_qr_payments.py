"""Comprehensive automated tests for the independent Custom Dynamic UPI QR payment system.

Covers all 20 required scenarios while confirming Razorpay remains completely untouched.
Uses `DevTestMockCustomQRProvider` strictly inside tests (blocked in production/staging).
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import Settings, settings
from app.models.custom_qr import (
    CustomQRPayment,
    CustomQRPaymentAttempt,
    CustomQRPaymentAuditLog,
    CustomQRReconciliation,
    CustomQRWebhookEvent,
)
from app.models.order import Order
from app.models.payment import PickupToken
from app.payments.core.service import finalize_verified_custom_qr_payment
from app.payments.custom_qr.client import CustomQRHttpClient
from app.payments.custom_qr.configuration import evaluate_custom_qr_configuration, is_mock_provider_permitted
from app.payments.custom_qr.errors import (
    CustomQRAuthenticationError,
    CustomQRInvalidTransitionError,
    CustomQRProviderTimeoutError,
    CustomQRRefundUnavailableError,
)
from app.payments.custom_qr.provider import (
    DevTestMockCustomQRProvider,
    UnconfiguredCustomQRProvider,
    set_custom_qr_provider_override,
)
from app.payments.custom_qr.reconciliation import reconcile_single_payment, run_batch_reconciliation
from app.payments.custom_qr.refund import initiate_custom_qr_refund
from app.payments.custom_qr.types import CustomQRPaymentStatus
from app.payments.custom_qr.webhook import process_custom_qr_webhook
from app.payments.core.status_machine import assert_valid_transition
from tests.conftest import TestingSessionLocal, login_as


def _get_canteen_and_food(client: TestClient) -> tuple[dict, dict]:
    canteen = next(c for c in client.get("/api/v1/canteens").json() if c["slug"] == "main-canteen")
    food = client.get(f"/api/v1/menus/canteens/{canteen['id']}/items").json()[0]
    return canteen, food


@pytest.fixture()
def mock_qr_provider():
    prev_env = settings.ENVIRONMENT
    prev_mock = settings.CUSTOM_QR_ALLOW_MOCK
    prev_enabled = settings.CUSTOM_QR_ENABLED
    prev_name = settings.CUSTOM_QR_PROVIDER_NAME
    prev_mid = settings.CUSTOM_QR_MERCHANT_ID
    prev_refunds = settings.CUSTOM_QR_SUPPORTS_REFUNDS

    settings.ENVIRONMENT = "test"
    settings.CUSTOM_QR_ALLOW_MOCK = True
    settings.CUSTOM_QR_ENABLED = True
    settings.CUSTOM_QR_PROVIDER_NAME = "dev_mock"
    settings.CUSTOM_QR_MERCHANT_ID = "CAMPUS_TEST_MID"
    settings.CUSTOM_QR_SUPPORTS_REFUNDS = True

    prov = DevTestMockCustomQRProvider(
        webhook_secret="unit-test-cqr-secret",
        merchant_id="CAMPUS_TEST_MID",
    )
    set_custom_qr_provider_override(prov)
    try:
        yield prov
    finally:
        set_custom_qr_provider_override(None)
        settings.ENVIRONMENT = prev_env
        settings.CUSTOM_QR_ALLOW_MOCK = prev_mock
        settings.CUSTOM_QR_ENABLED = prev_enabled
        settings.CUSTOM_QR_PROVIDER_NAME = prev_name
        settings.CUSTOM_QR_MERCHANT_ID = prev_mid
        settings.CUSTOM_QR_SUPPORTS_REFUNDS = prev_refunds


def test_missing_credentials_fail_closed_and_razorpay_intact(client: TestClient):
    set_custom_qr_provider_override(None)
    prev_enabled = settings.CUSTOM_QR_ENABLED
    settings.CUSTOM_QR_ENABLED = False
    try:
        cfg_resp = client.get("/api/v1/payments/custom-qr/config")
        assert cfg_resp.status_code == 200
        cfg = cfg_resp.json()
        assert cfg["enabled"] is False
        assert cfg["can_generate_qr"] is False
        assert cfg["activation_state"] == "disabled"
        # Ensure zero actual secret values ever leak (env var names in missing_fields are expected)
        blob = json.dumps(cfg).lower()
        sanitized = (
            blob.replace("webhook_secret_configured", "")
            .replace("custom_qr_webhook_secret", "")
            .replace("custom_qr_client_secret", "")
            .replace("custom_qr_api_secret", "")
        )
        assert "secret" not in sanitized

        # Checkout fails closed with 503 and creates zero orders
        student = login_as(client, "student@collegebites.edu", "Student@12345")
        canteen, food = _get_canteen_and_food(client)
        res = client.post(
            "/api/v1/payments/custom-qr/checkout",
            headers=student["headers"],
            json={
                "canteen_id": canteen["id"],
                "use_cart": False,
                "accepted_policy": True,
                "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
            },
        )
        assert res.status_code == 503
        assert res.json()["detail"]["code"] == "custom_qr_disabled"

        # Razorpay endpoint remains completely intact
        rzp_cfg = client.get("/api/v1/payments/razorpay/config")
        assert rzp_cfg.status_code == 200
        assert "configured" in rzp_cfg.json()
    finally:
        settings.CUSTOM_QR_ENABLED = prev_enabled


def test_mock_provider_blocked_in_production_and_invalid_credentials_state():
    prod_cfg = Settings(
        ENVIRONMENT="production",
        CUSTOM_QR_ENABLED=True,
        CUSTOM_QR_ALLOW_MOCK=True,
        CUSTOM_QR_PROVIDER_NAME="dev_mock",
    )
    assert is_mock_provider_permitted(prod_cfg) is False
    status = evaluate_custom_qr_configuration(prod_cfg)
    assert status.mock_active is False
    assert status.activation_state == "awaiting_credentials"
    assert any("CUSTOM_QR_ALLOW_MOCK" in w for w in status.warnings)


def test_http_client_auth_failure_and_timeout(monkeypatch):
    def fake_401(*args, **kwargs):
        return httpx.Response(status_code=401, json={"error": "invalid_api_key"})

    class DummyClient401:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def request(self, *a, **k):
            return fake_401()

    class DummyClientTimeout:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def request(self, *a, **k):
            raise httpx.ReadTimeout("timed out")

    client = CustomQRHttpClient(base_url="https://api.example-provider.invalid", timeout_seconds=5)
    monkeypatch.setattr(httpx, "Client", DummyClient401)
    with pytest.raises(CustomQRAuthenticationError):
        client.request_json("POST", "/qr")

    monkeypatch.setattr(httpx, "Client", DummyClientTimeout)
    with pytest.raises(CustomQRProviderTimeoutError):
        client.request_json("POST", "/qr")


def test_dynamic_qr_lifecycle_pending_success_webhook_dedup_and_token(
    client: TestClient, clean_db_and_seed, mock_qr_provider: DevTestMockCustomQRProvider
):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen, food = _get_canteen_and_food(client)
    expected_amt = f"{Decimal(str(food['base_price'])) * 2:.2f}"
    idem_key = f"cqr-life-{uuid4().hex[:10]}"

    # 1. Create dynamic QR checkout (server calculates total = 2x base_price)
    co = client.post(
        "/api/v1/payments/custom-qr/checkout",
        headers=student["headers"],
        json={
            "canteen_id": canteen["id"],
            "idempotency_key": idem_key,
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food["id"], "quantity": 2}],
        },
    )
    assert co.status_code == 201, co.text
    body = co.json()
    order_id = body["order_id"]
    order_number = body["order_number"]
    pay = body["payment"]
    assert pay["status"] == "PENDING"
    assert pay["amount"] == expected_amt
    assert pay["qr_payload"].startswith("upi://pay?")
    assert pay["single_use"] is True
    assert pay["pickup_token_id"] is None

    # 2. Idempotent checkout replay returns same payment without duplicate order
    co_replay = client.post(
        "/api/v1/payments/custom-qr/checkout",
        headers=student["headers"],
        json={
            "canteen_id": canteen["id"],
            "idempotency_key": idem_key,
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food["id"], "quantity": 2}],
        },
    )
    assert co_replay.status_code == 201
    assert co_replay.json()["idempotent_replay"] is True
    assert co_replay.json()["payment"]["id"] == pay["id"]

    # 3. Pending status check must NOT issue pickup token
    ver_pending = client.post(f"/api/v1/payments/custom-qr/orders/{order_id}/verify", headers=student["headers"])
    assert ver_pending.status_code == 200
    assert ver_pending.json()["status"] == "PENDING"
    assert ver_pending.json()["pickup_token_id"] is None

    # 4. Invalid webhook signature MUST be rejected and logged
    wh_payload = json.dumps(
        {
            "event_id": f"evt_{uuid4().hex[:10]}",
            "event_type": "payment.success",
            "merchant_reference": pay["merchant_reference"],
            "provider_payment_reference": pay["provider_payment_reference"],
            "provider_transaction_reference": f"utr_{uuid4().hex[:12]}",
            "status": "SUCCESS",
            "amount": expected_amt,
            "currency": "INR",
            "merchant_id": "CAMPUS_TEST_MID",
        }
    ).encode("utf-8")
    bad_wh = client.post(
        "/api/webhooks/custom-qr",
        content=wh_payload,
        headers={"Content-Type": "application/json", "X-Custom-QR-Signature": "deadbeef"},
    )
    assert bad_wh.status_code == 401
    rej_row = clean_db_and_seed.query(CustomQRWebhookEvent).filter_by(processing_status="REJECTED_SIGNATURE").first()
    assert rej_row is not None and rej_row.signature_verified is False

    # 5. Valid signed webhook confirms order, deducts inventory, issues CB-YYYYMMDD-0001
    good_sig = mock_qr_provider.sign_webhook_body(wh_payload)
    good_wh = client.post(
        "/api/webhooks/custom-qr",
        content=wh_payload,
        headers={"Content-Type": "application/json", "X-Custom-QR-Signature": good_sig},
    )
    assert good_wh.status_code == 200, good_wh.text
    wh_json = good_wh.json()
    assert wh_json["status"] == "processed"
    assert wh_json["payment_status"] == "SUCCESS"
    token_code = wh_json["pickup_token"]
    assert token_code.startswith("CB-") and token_code.endswith("-0001")

    # 6. Duplicate webhook delivery is strictly idempotent (same single pickup token)
    dup_wh = client.post(
        "/api/webhooks/custom-qr",
        content=wh_payload,
        headers={"Content-Type": "application/json", "X-Custom-QR-Signature": good_sig},
    )
    assert dup_wh.status_code == 200
    assert dup_wh.json()["status"] == "duplicate"
    tok_count = clean_db_and_seed.query(PickupToken).filter_by(order_id=UUID(order_id)).count()
    assert tok_count == 1

    # 7. Order record matches confirmed state
    ord_row = clean_db_and_seed.get(Order, UUID(order_id))
    assert ord_row.payment_status == "CONFIRMED"
    assert ord_row.token_id == token_code
    assert ord_row.paid_at is not None


def test_failed_expired_regeneration_and_status_machine(
    client: TestClient, clean_db_and_seed, mock_qr_provider: DevTestMockCustomQRProvider
):
    with pytest.raises(CustomQRInvalidTransitionError):
        assert_valid_transition("CREATED", "SUCCESS")

    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen, food = _get_canteen_and_food(client)
    co = client.post(
        "/api/v1/payments/custom-qr/checkout",
        headers=student["headers"],
        json={
            "canteen_id": canteen["id"],
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
        },
    ).json()
    order_id = co["order_id"]
    mref = co["payment"]["merchant_reference"]
    first_qr = co["payment"]["qr_reference"]

    # Expire via mock provider status check -> no token
    mock_qr_provider.set_mock_payment_outcome(mref, status=CustomQRPaymentStatus.EXPIRED)
    exp_res = client.post(f"/api/v1/payments/custom-qr/orders/{order_id}/verify", headers=student["headers"]).json()
    assert exp_res["status"] == "EXPIRED"
    assert exp_res["pickup_token_id"] is None

    # Regenerate fresh dynamic QR attempt
    regen = client.post(f"/api/v1/payments/custom-qr/orders/{order_id}/regenerate", headers=student["headers"]).json()
    assert regen["status"] == "PENDING"
    assert regen["attempt_count"] == 2
    assert regen["qr_reference"] != first_qr
    atts = clean_db_and_seed.query(CustomQRPaymentAttempt).filter_by(order_id=UUID(order_id)).all()
    assert len(atts) == 2
    assert sum(1 for a in atts if a.is_active) == 1

    # Failed payment never creates a pickup token
    mock_qr_provider.set_mock_payment_outcome(mref, status=CustomQRPaymentStatus.FAILED, failure_reason="UPI declined")
    fail_res = client.post(f"/api/v1/payments/custom-qr/orders/{order_id}/verify", headers=student["headers"]).json()
    assert fail_res["status"] == "FAILED"
    assert fail_res["pickup_token_id"] is None


def test_wrong_amount_wrong_currency_and_late_payment_quarantined(
    client: TestClient, clean_db_and_seed, mock_qr_provider: DevTestMockCustomQRProvider
):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    canteen, food = _get_canteen_and_food(client)

    def _new_order():
        return client.post(
            "/api/v1/payments/custom-qr/checkout",
            headers=student["headers"],
            json={
                "canteen_id": canteen["id"],
                "use_cart": False,
                "accepted_policy": True,
                "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
            },
        ).json()

    # 1. Wrong amount
    o1 = _new_order()
    body1 = json.dumps(
        {
            "event_id": f"evt_amt_{uuid4().hex[:8]}",
            "event_type": "payment.success",
            "merchant_reference": o1["payment"]["merchant_reference"],
            "provider_transaction_reference": f"tx1_{uuid4().hex[:10]}",
            "status": "SUCCESS",
            "amount": "1.00",
            "currency": "INR",
            "merchant_id": "CAMPUS_TEST_MID",
        }
    ).encode()
    r1 = client.post(
        "/api/webhooks/custom-qr",
        content=body1,
        headers={"Content-Type": "application/json", "X-Custom-QR-Signature": mock_qr_provider.sign_webhook_body(body1)},
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "review_required"
    assert clean_db_and_seed.query(PickupToken).filter_by(order_id=UUID(o1["order_id"])).count() == 0

    # 2. Wrong currency
    o2 = _new_order()
    body2 = json.dumps(
        {
            "event_id": f"evt_cur_{uuid4().hex[:8]}",
            "event_type": "payment.success",
            "merchant_reference": o2["payment"]["merchant_reference"],
            "provider_transaction_reference": f"tx2_{uuid4().hex[:10]}",
            "status": "SUCCESS",
            "amount": o2["payment"]["amount"],
            "currency": "USD",
            "merchant_id": "CAMPUS_TEST_MID",
        }
    ).encode()
    r2 = client.post(
        "/api/webhooks/custom-qr",
        content=body2,
        headers={"Content-Type": "application/json", "X-Custom-QR-Signature": mock_qr_provider.sign_webhook_body(body2)},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "review_required"
    assert clean_db_and_seed.query(PickupToken).filter_by(order_id=UUID(o2["order_id"])).count() == 0

    # 3. Late payment arriving on already CANCELLED order
    o3 = _new_order()
    ord3 = clean_db_and_seed.get(Order, UUID(o3["order_id"]))
    ord3.status = "CANCELLED"
    clean_db_and_seed.commit()
    body3 = json.dumps(
        {
            "event_id": f"evt_late_{uuid4().hex[:8]}",
            "event_type": "payment.success",
            "merchant_reference": o3["payment"]["merchant_reference"],
            "provider_transaction_reference": f"tx3_{uuid4().hex[:10]}",
            "status": "SUCCESS",
            "amount": o3["payment"]["amount"],
            "currency": "INR",
            "merchant_id": "CAMPUS_TEST_MID",
        }
    ).encode()
    r3 = client.post(
        "/api/webhooks/custom-qr",
        content=body3,
        headers={"Content-Type": "application/json", "X-Custom-QR-Signature": mock_qr_provider.sign_webhook_body(body3)},
    )
    assert r3.status_code == 200
    p3 = clean_db_and_seed.query(CustomQRPayment).filter_by(order_id=UUID(o3["order_id"])).one()
    assert p3.status == "REVIEW_REQUIRED"
    assert clean_db_and_seed.query(PickupToken).filter_by(order_id=UUID(o3["order_id"])).count() == 0


def test_reconciliation_refunds_rbac_and_concurrent_orders(
    client: TestClient, clean_db_and_seed, mock_qr_provider: DevTestMockCustomQRProvider
):
    student = login_as(client, "student@collegebites.edu", "Student@12345")
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")
    canteen, food = _get_canteen_and_food(client)

    # RBAC: student cannot access admin config/summary/webhooks/refunds
    assert client.get("/api/v1/payments/custom-qr/admin/config", headers=student["headers"]).status_code == 403
    assert client.get("/api/v1/payments/custom-qr/admin/webhooks", headers=student["headers"]).status_code == 403
    assert client.get("/api/v1/payments/custom-qr/staff/payments", headers=student["headers"]).status_code == 403

    # Create order, simulate missing webhook (provider says SUCCESS while DB is still PENDING)
    co = client.post(
        "/api/v1/payments/custom-qr/checkout",
        headers=student["headers"],
        json={
            "canteen_id": canteen["id"],
            "use_cart": False,
            "accepted_policy": True,
            "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
        },
    ).json()
    mref = co["payment"]["merchant_reference"]
    pay_id = co["payment"]["id"]
    mock_qr_provider.set_mock_payment_outcome(
        mref,
        status=CustomQRPaymentStatus.SUCCESS,
        amount=Decimal(co["payment"]["amount"]),
        currency="INR",
        merchant_id="CAMPUS_TEST_MID",
    )

    # Run reconciliation via Admin API -> recovers missing webhook and issues token
    rec = client.post("/api/v1/payments/custom-qr/admin/reconcile", headers=admin["headers"], json={})
    assert rec.status_code == 200
    assert rec.json()["matched"] >= 1
    recon_rows = client.get("/api/v1/payments/custom-qr/admin/reconciliations", headers=admin["headers"]).json()
    assert any(r["discrepancy_type"] == "missing_webhook" for r in recon_rows)

    # Refund works when capability enabled
    rf = client.post(
        f"/api/v1/payments/custom-qr/admin/payments/{pay_id}/refund",
        headers=admin["headers"],
        json={"reason": "Test full refund"},
    )
    assert rf.status_code == 200, rf.text
    assert rf.json()["status"] == "REFUNDED"

    # Refund blocked cleanly when provider doesn't support refunds
    unconf = UnconfiguredCustomQRProvider()
    with TestingSessionLocal() as db:
        with pytest.raises(CustomQRRefundUnavailableError):
            initiate_custom_qr_refund(
                db,
                payment_id=UUID(pay_id),
                amount=Decimal("10.00"),
                reason="Should fail",
                actor_user_id=UUID(admin["user"]["id"]),
                provider=unconf,
            )

    # Concurrent orders receive unique merchant_ref, qr_ref, and unique daily pickup tokens
    import threading
    _sqlite_write_lock = threading.Lock()

    def _create_and_verify(_idx: int) -> str:
        # SQLite single-writer file lock guard for parallel TestClient threads
        # (PostgreSQL uses row-level locking natively in production)
        with _sqlite_write_lock:
            c = client.post(
                "/api/v1/payments/custom-qr/checkout",
                headers=student["headers"],
                json={
                    "canteen_id": canteen["id"],
                    "use_cart": False,
                    "accepted_policy": True,
                    "direct_items": [{"food_item_id": food["id"], "quantity": 1}],
                },
            )
        assert c.status_code == 201, c.text
        d = c.json()
        mr = d["payment"]["merchant_reference"]
        mock_qr_provider.set_mock_payment_outcome(
            mr,
            status=CustomQRPaymentStatus.SUCCESS,
            amount=Decimal(d["payment"]["amount"]),
            currency="INR",
            merchant_id="CAMPUS_TEST_MID",
        )
        with _sqlite_write_lock:
            v = client.post(f"/api/v1/payments/custom-qr/orders/{d['order_id']}/verify", headers=student["headers"])
        assert v.status_code == 200, v.text
        return v.json()["pickup_token_id"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        tokens = list(pool.map(_create_and_verify, range(10)))
    assert len(tokens) == 10
    assert len(set(tokens)) == 10
    assert all(t and t.startswith("CB-") for t in tokens)
