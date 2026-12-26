"""Comprehensive enterprise security hardening tests (local SQLite test DB ONLY — never touches production)."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import settings
from app.core.logging import redact_secrets_in_text, scrub_sensitive_data
from app.core.url_safety import validate_safe_outbound_url
from app.integrations import sms_provider
from app.models.auth import User
from app.models.college import Canteen
from app.models.menu import FoodItem
from app.models.system import AuditLog, BackupRecord, SecurityAlert
from app.services import backup_service, security_service
from tests.conftest import login_as


def test_security_headers_present_on_api_and_health(client: TestClient, clean_db_and_seed):
    r_api = client.get("/api/v1/canteens")
    assert r_api.status_code == 200
    hdrs = {k.lower(): v for k, v in r_api.headers.items()}
    assert hdrs.get("x-content-type-options") == "nosniff"
    assert hdrs.get("x-frame-options") == "DENY"
    assert hdrs.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "camera=(self)" in hdrs.get("permissions-policy", "")
    assert hdrs.get("x-permitted-cross-domain-policies") == "none"
    assert hdrs.get("cross-origin-opener-policy") == "same-origin-allow-popups"
    assert hdrs.get("cross-origin-resource-policy") == "same-site"
    assert "default-src 'none'" in hdrs.get("content-security-policy", "")
    assert hdrs.get("x-request-id")

    r_unauth = client.get("/api/v1/security/dashboard")
    assert r_unauth.status_code == 401
    assert "no-store" in r_unauth.headers.get("cache-control", "").lower()


def test_ssrf_url_validator_and_sms_webhook_guard(monkeypatch):
    unsafe_urls = [
        "http://127.0.0.1:8000/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/internal",
        "http://192.168.1.1/router",
        "http://172.16.0.9/service",
        "http://metadata.google.internal/computeMetadata/v1/",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "https://user:pass@example.com/hook",
        "http://[::1]/loopback",
    ]
    for bad in unsafe_urls:
        with pytest.raises(ValueError):
            validate_safe_outbound_url(bad, require_https=False, resolve_dns=False)

    with pytest.raises(ValueError):
        validate_safe_outbound_url("http://example.com/hook", require_https=True, resolve_dns=False)

    assert (
        validate_safe_outbound_url("https://hooks.example.com/sms", require_https=True, resolve_dns=False)
        == "https://hooks.example.com/sms"
    )

    monkeypatch.setattr(settings, "SMS_PROVIDER", "webhook")
    monkeypatch.setattr(settings, "SMS_WEBHOOK_URL", "http://169.254.169.254/latest/meta-data/")
    ok, reason = sms_provider.send_sms_or_whatsapp("+919000000001", "test")
    assert ok is False
    assert reason == "sms_webhook_unsafe_url"


def test_file_upload_security_limits(client: TestClient, clean_db_and_seed):
    db_session = clean_db_and_seed
    admin_hdr = login_as(client, "superadmin@collegebites.edu", "Admin@12345")["headers"]
    canteen = db_session.scalar(select(Canteen))
    item = db_session.scalar(select(FoodItem).where(FoodItem.canteen_id == canteen.id))

    # Fake image disguised as PNG rejected
    r_fake_img = client.post(
        f"/api/v1/menus/items/{item.id}/upload-image",
        headers=admin_hdr,
        files={"file": ("shell.png", b"<?php echo 'pwn'; ?>", "image/png")},
    )
    assert r_fake_img.status_code == 400

    # Oversized image (>512 KB) rejected
    r_big_img = client.post(
        f"/api/v1/menus/items/{item.id}/upload-image",
        headers=admin_hdr,
        files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + (b"0" * (520 * 1024)), "image/png")},
    )
    assert r_big_img.status_code == 400

    # Disallowed extension on menu CSV import rejected
    r_bad_csv = client.post(
        f"/api/v1/menus/canteens/{canteen.id}/import-csv",
        headers=admin_hdr,
        files={"file": ("evil.exe", b"a,b,c\n1,2,3", "application/octet-stream")},
    )
    assert r_bad_csv.status_code == 400

    # Oversized menu CSV import (>2 MB) rejected
    r_big_csv = client.post(
        f"/api/v1/menus/canteens/{canteen.id}/import-csv",
        headers=admin_hdr,
        files={"file": ("huge.csv", b"a" * (2 * 1024 * 1024 + 64), "text/csv")},
    )
    assert r_big_csv.status_code == 400

    # Disallowed extension & oversized file on timetable import rejected
    r_bad_tt = client.post(
        "/api/v1/campus-intelligence/timetables/import",
        headers=admin_hdr,
        files={"file": ("payload.sh", b"echo hi", "text/plain")},
    )
    assert r_bad_tt.status_code == 400

    r_big_tt = client.post(
        "/api/v1/campus-intelligence/timetables/import",
        headers=admin_hdr,
        files={"file": ("tt.csv", b"x" * (2 * 1024 * 1024 + 64), "text/csv")},
    )
    assert r_big_tt.status_code == 400


def test_sqli_xss_payloads_safe_and_parameterized(client: TestClient, clean_db_and_seed):
    db_session = clean_db_and_seed
    admin_hdr = login_as(client, "superadmin@collegebites.edu", "Admin@12345")["headers"]
    canteen = db_session.scalar(select(Canteen))

    sqli_payload = "' OR '1'='1'; DROP TABLE users; --"
    r_login = client.post("/api/v1/auth/login", json={"identifier": sqli_payload, "password": "wrong"})
    assert r_login.status_code == 401
    # Users table completely intact
    assert db_session.scalar(select(User.id)) is not None

    r_menu = client.get(f"/api/v1/menus/canteens/{canteen.id}/items", params={"q": sqli_payload})
    assert r_menu.status_code == 200
    assert r_menu.json() == []

    r_audit = client.get("/api/v1/security/audit-logs", headers=admin_hdr, params={"search": sqli_payload})
    assert r_audit.status_code == 200
    assert r_audit.json() == []

    xss_payload = "<script>alert('xss')</script>"
    r_xss = client.get(f"/api/v1/menus/canteens/{canteen.id}/items", params={"q": xss_payload})
    assert r_xss.status_code == 200
    assert "text/html" not in r_xss.headers.get("content-type", "")


def test_idor_and_payment_tampering_blocked(client: TestClient, clean_db_and_seed):
    db_session = clean_db_and_seed
    canteen = db_session.scalar(select(Canteen))
    item = db_session.scalar(select(FoodItem).where(FoodItem.canteen_id == canteen.id))

    def _reg_student(tag: str) -> dict:
        r = client.post(
            "/api/v1/auth/register",
            json={
                "full_name": f"Student {tag}",
                "email": f"sec.{tag}@college.edu",
                "phone": f"+91987654{tag.zfill(4)}",
                "password": "StrongStudentPassword@1",
                "college_id_number": f"SEC-{tag}",
                "department": "CSE",
            },
        )
        assert r.status_code == 201, r.text
        return r.json()

    stu_a = _reg_student("1001")
    stu_b = _reg_student("1002")
    hdr_a = {"Authorization": f"Bearer {stu_a['access_token']}"}
    hdr_b = {"Authorization": f"Bearer {stu_b['access_token']}"}

    # Student A creates an order
    co = client.post(
        "/api/v1/orders/checkout",
        headers=hdr_a,
        json={
            "canteen_id": str(canteen.id),
            "order_type": "pickup",
            "payment_method": "razorpay",
            "use_cart": False,
            "direct_items": [{"food_item_id": str(item.id), "quantity": 1}],
            "accepted_policy": True,
        },
    )
    assert co.status_code == 201, co.text
    order_a_id = co.json()["id"]

    # Student B CANNOT read or cancel Student A's order (IDOR blocked)
    assert client.get(f"/api/v1/orders/{order_a_id}", headers=hdr_b).status_code in (403, 404)
    assert client.post(f"/api/v1/orders/{order_a_id}/cancel", headers=hdr_b, json={"reason": "hijack"}).status_code in (
        403,
        404,
    )

    # Student A CANNOT spoof Razorpay payment verification with invalid signature
    bad_verify = client.post(
        "/api/v1/payments/razorpay/verify",
        headers=hdr_a,
        json={
            "order_id": order_a_id,
            "razorpay_order_id": co.json().get("razorpay_order_id") or "order_fake_123",
            "razorpay_payment_id": "pay_fake_123",
            "razorpay_signature": "deadbeef" * 8,
        },
    )
    assert bad_verify.status_code in (400, 403, 422)

    # Student CANNOT mark payment collected at counter
    assert (
        client.post(
            "/api/v1/payments/counter/collect",
            headers=hdr_a,
            json={"order_id": order_a_id, "payment_method": "cash", "amount_received": 999},
        ).status_code
        == 403
    )

    # Invalid Razorpay webhook signature rejected
    r_wh = client.post(
        "/api/v1/payments/razorpay/webhook",
        content=b'{"event":"payment.captured","payload":{}}',
        headers={"X-Razorpay-Signature": "invalid_signature_value", "Content-Type": "application/json"},
    )
    assert r_wh.status_code in (400, 401, 403, 503)


def test_backup_encryption_integrity_and_schema_identifier_guard(client: TestClient, clean_db_and_seed):
    db_session = clean_db_and_seed
    admin_hdr = login_as(client, "superadmin@collegebites.edu", "Admin@12345")["headers"]
    student_tok = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Backup Check Student",
            "email": "bkp.stu@college.edu",
            "phone": "+919800009999",
            "password": "StudentPassword@1",
        },
    ).json()["access_token"]
    assert client.get("/api/v1/backups/dashboard", headers={"Authorization": f"Bearer {student_tok}"}).status_code == 403

    created = client.post("/api/v1/backups", headers=admin_hdr, json={"trigger_type": "manual"})
    assert created.status_code == 200, created.text
    bkp_id = created.json()["id"]
    assert created.json()["is_encrypted"] is True

    verified = client.post(f"/api/v1/backups/{bkp_id}/verify", headers=admin_hdr)
    assert verified.status_code == 200
    assert verified.json()["verified"] is True

    dry_restore = client.post(f"/api/v1/backups/{bkp_id}/restore", headers=admin_hdr, json={"dry_run": True})
    assert dry_restore.status_code == 200
    assert dry_restore.json()["verification_passed"] is True

    # Malicious target_schema identifier must be rejected before executing SQL
    from uuid import UUID

    rec = db_session.scalar(select(BackupRecord).where(BackupRecord.id == UUID(bkp_id)))
    assert rec is not None
    with pytest.raises(Exception) as exc_info:
        backup_service.restore_backup(
            db_session,
            rec.id,
            dry_run=False,
            target_engine=db_session.get_bind(),
            target_schema='public"; DROP TABLE users; --',
        )
    assert "Invalid target schema identifier" in str(exc_info.value)


def test_emergency_session_revocation_and_security_dashboard(client: TestClient, clean_db_and_seed):
    db_session = clean_db_and_seed
    admin_hdr = login_as(client, "superadmin@collegebites.edu", "Admin@12345")["headers"]
    college_admin_hdr = login_as(client, "admin@collegebites.edu", "Admin@12345")["headers"]
    cashier_hdr = login_as(client, "cashier@collegebites.edu", "Staff@12345")["headers"]

    # Dashboard includes enriched enterprise security metrics with zero secrets
    dash = client.get("/api/v1/security/dashboard", headers=admin_hdr)
    assert dash.status_code == 200
    d = dash.json()
    for key in (
        "active_sessions_count",
        "successful_logins_24h",
        "failed_logins_24h",
        "payment_errors_24h",
        "unauthorized_access_24h",
        "db_errors_24h",
        "privileged_changes_24h",
    ):
        assert key in d
    assert d["active_sessions_count"] >= 3

    # Non-super-admin roles strictly blocked from emergency global revocation
    assert (
        client.post(
            "/api/v1/security/emergency/revoke-all-sessions",
            headers=college_admin_hdr,
            json={"confirmation_phrase": "REVOKE ALL SESSIONS"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/security/emergency/revoke-all-sessions",
            headers=cashier_hdr,
            json={"confirmation_phrase": "REVOKE ALL SESSIONS"},
        ).status_code
        == 403
    )

    # Wrong confirmation phrase rejected
    assert (
        client.post(
            "/api/v1/security/emergency/revoke-all-sessions",
            headers=admin_hdr,
            json={"confirmation_phrase": "wrong phrase"},
        ).status_code
        == 400
    )

    # Super Admin revokes all other sessions while keeping own active session
    rev = client.post(
        "/api/v1/security/emergency/revoke-all-sessions",
        headers=admin_hdr,
        json={"confirmation_phrase": "REVOKE ALL SESSIONS", "keep_current_session": True, "reason": "Drill test"},
    )
    assert rev.status_code == 200, rev.text
    assert rev.json()["revoked_sessions"] >= 2

    # Caller's session still valid, other sessions immediately revoked
    assert client.get("/api/v1/auth/me", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/auth/me", headers=college_admin_hdr).status_code == 401
    assert client.get("/api/v1/auth/me", headers=cashier_hdr).status_code == 401

    # Audit log & critical security alert recorded
    assert db_session.scalar(select(AuditLog).where(AuditLog.action == "security.emergency_sessions_revoked")) is not None
    assert (
        db_session.scalar(
            select(SecurityAlert).where(
                SecurityAlert.alert_type == "emergency_session_revocation",
                SecurityAlert.severity == "critical",
            )
        )
        is not None
    )


def test_secret_redaction_in_logs():
    sample_text = (
        "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123456 "
        "rzp_live_ABC123DEF456 postgresql://admin:SuperSecretPass@db.neon.tech/app "
        "password=MyRawPassword123"
    )
    redacted = redact_secrets_in_text(sample_text)
    assert "eyJhbGciOi" not in redacted
    assert "rzp_live_ABC123DEF456" not in redacted
    assert "SuperSecretPass" not in redacted
    assert "MyRawPassword123" not in redacted

    scrubbed = scrub_sensitive_data(
        {
            "password": "secret",
            "mfa_secret": "BASE32SECRET",
            "recovery_code": "ABCD-EFGH",
            "totp_code": "123456",
            "failed_login_count": 3,
            "user_id": "abc-123",
        }
    )
    assert scrubbed["password"] == "[REDACTED]"
    assert scrubbed["mfa_secret"] == "[REDACTED]"
    assert scrubbed["recovery_code"] == "[REDACTED]"
    assert scrubbed["totp_code"] == "[REDACTED]"
    assert scrubbed["failed_login_count"] == 3
    assert scrubbed["user_id"] == "abc-123"
