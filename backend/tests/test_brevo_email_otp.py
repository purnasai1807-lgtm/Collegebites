"""Automated tests for Forgot-Password-only Brevo transactional Email OTP integration."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.logging import _JsonLogFormatter, scrub_sensitive_data
from app.models.auth import EmailOtpCode
from app.services.email_otp_service import _hash_otp
from tests.conftest import TestingSessionLocal as SessionLocal


def _extract_six_digit_otp(payload: dict) -> str:
    text = payload.get("textContent") or ""
    m = re.search(r"\b(\d{6})\b", text)
    assert m, f"Expected 6-digit OTP in email textContent, got: {text!r}"
    return m.group(1)


def _register_user(client, email: str, password: str = "StrongPassword@123", name: str = "Campus Student") -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={"full_name": name, "email": email, "password": password},
    )
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture
def brevo_configured(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "brevo")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "xkeysib-test-fake-key-1234567890abcdef")
    monkeypatch.setattr(settings, "BREVO_SENDER_EMAIL", "noreply@example-campus.edu")
    monkeypatch.setattr(settings, "BREVO_SENDER_NAME", "CollegeBites")
    monkeypatch.setattr(settings, "OTP_SECRET", "test-otp-hmac-secret-at-least-32-chars!!")
    monkeypatch.setattr(settings, "OTP_EXPIRY_MINUTES", 5)
    monkeypatch.setattr(settings, "OTP_MAX_ATTEMPTS", 5)
    monkeypatch.setattr(settings, "OTP_RESEND_COOLDOWN_SECONDS", 60)

    captured: list[dict] = []

    def _fake_post(url: str, *, headers=None, json=None, timeout=None):
        captured.append({"url": url, "headers": headers or {}, "json": json or {}})
        resp = MagicMock()
        resp.status_code = 201
        resp.raise_for_status = lambda: None
        return resp

    monkeypatch.setattr(httpx, "post", _fake_post)
    return captured


def _clear_email_otps(email: str | None = None):
    db = SessionLocal()
    try:
        rows = (
            db.scalars(select(EmailOtpCode).where(EmailOtpCode.email == email.lower())).all()
            if email
            else db.scalars(select(EmailOtpCode)).all()
        )
        for r in rows:
            db.delete(r)
        db.commit()
    finally:
        db.close()


def test_registration_otp_disabled_and_signup_works_without_otp(client, brevo_configured):
    email = "direct.signup@campus.edu"
    # Registration OTP send & verify must both be rejected (422) — OTP is strictly for forgot password only
    r_send = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "register_verify"})
    assert r_send.status_code == 422
    r_ver = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "register_verify", "otp_code": "123456"},
    )
    assert r_ver.status_code == 422
    assert len(brevo_configured) == 0

    # Normal account registration succeeds directly without any OTP
    reg = _register_user(client, email)
    assert reg["user"]["email"] == email
    assert reg["user"]["is_verified"] is True


def test_email_otp_status_unconfigured_and_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "")
    monkeypatch.setattr(settings, "BREVO_API_KEY", "")
    monkeypatch.setattr(settings, "BREVO_SENDER_EMAIL", "")
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SENDGRID_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "")

    r = client.get("/api/v1/auth/email-otp/status")
    assert r.status_code == 200
    data = r.json()
    assert data["configured"] is False
    assert data["provider"] is None
    assert "api_key" not in str(data).lower()
    assert "secret" not in str(data).lower()

    rs = client.post(
        "/api/v1/auth/email-otp/send",
        json={"email": "newstudent@campus.edu", "purpose": "password_reset"},
    )
    assert rs.status_code == 200
    assert rs.json()["sent"] is False
    assert rs.json()["configured"] is False

    monkeypatch.setattr(settings, "BREVO_API_KEY", "xkeysib-secret-should-never-leak-123456")
    monkeypatch.setattr(settings, "BREVO_SENDER_EMAIL", "verify@example-campus.edu")
    r2 = client.get("/api/v1/auth/email-otp/status")
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["configured"] is True
    assert d2["provider"] == "brevo"
    assert "xkeysib" not in str(d2)


def test_invalid_otp_max_attempts_and_expiry_and_reuse(client, brevo_configured):
    email = "brevo.attempts@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)

    r = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r.status_code == 200
    req = brevo_configured[-1]
    assert req["url"] == "https://api.brevo.com/v3/smtp/email"
    assert req["headers"]["api-key"] == settings.BREVO_API_KEY
    assert "CollegeBites" in req["json"]["htmlContent"]
    real_otp = _extract_six_digit_otp(req["json"])
    wrong_otp = "000000" if real_otp != "000000" else "111111"

    # DB stores only hash, never plaintext OTP
    db = SessionLocal()
    try:
        rec = db.scalar(select(EmailOtpCode).where(EmailOtpCode.email == email))
        assert rec is not None
        assert rec.otp_hash != real_otp
        assert rec.otp_hash == _hash_otp(email, "password_reset", real_otp)
    finally:
        db.close()

    for i in range(4):
        rv = client.post(
            "/api/v1/auth/email-otp/verify",
            json={"email": email, "purpose": "password_reset", "otp_code": wrong_otp},
        )
        assert rv.status_code == 400
        assert f"{4 - i} attempt" in rv.json()["detail"]

    rv5 = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "password_reset", "otp_code": wrong_otp},
    )
    assert rv5.status_code == 429

    rv_real = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "password_reset", "otp_code": real_otp},
    )
    assert rv_real.status_code == 400

    # Expired OTP rejection
    _clear_email_otps(email)
    db = SessionLocal()
    try:
        db.add(
            EmailOtpCode(
                email=email,
                purpose="password_reset",
                otp_hash=_hash_otp(email, "password_reset", "654321"),
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                attempts=0,
                max_attempts=5,
            )
        )
        db.commit()
    finally:
        db.close()

    r_exp = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "password_reset", "otp_code": "654321"},
    )
    assert r_exp.status_code == 400
    assert "expired" in r_exp.json()["detail"].lower()


def test_resend_cooldown_and_prior_otp_invalidation(client, brevo_configured):
    email = "brevo.cooldown@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)

    r1 = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r1.status_code == 200
    otp1 = _extract_six_digit_otp(brevo_configured[-1]["json"])

    r2 = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r2.status_code == 429
    assert "retry-after" in {k.lower() for k in r2.headers.keys()}

    from app.core.redis_client import get_redis

    get_redis().delete(f"cb:email_otp:cd:password_reset:{email}")
    db = SessionLocal()
    try:
        row = db.scalar(select(EmailOtpCode).where(EmailOtpCode.email == email))
        row.created_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        db.commit()
    finally:
        db.close()

    r3 = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r3.status_code == 200
    otp2 = _extract_six_digit_otp(brevo_configured[-1]["json"])

    if otp1 != otp2:
        rv1 = client.post(
            "/api/v1/auth/email-otp/verify",
            json={"email": email, "purpose": "password_reset", "otp_code": otp1},
        )
        assert rv1.status_code == 400

    rv2 = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "password_reset", "otp_code": otp2},
    )
    assert rv2.status_code == 200
    assert rv2.json()["verified"] is True


def test_password_reset_enumeration_safety_and_session_revocation(client, brevo_configured):
    unknown_email = "nobody.exists.here@campus.edu"
    _clear_email_otps(unknown_email)

    ru = client.post("/api/v1/auth/email-otp/send", json={"email": unknown_email, "purpose": "password_reset"})
    assert ru.status_code == 200
    assert ru.json()["sent"] is True
    assert len(brevo_configured) == 0

    email = "brevo.reset.user@campus.edu"
    _clear_email_otps(email)
    reg = _register_user(client, email, password="OldPassword@123", name="Reset Student")
    old_access = reg["access_token"]
    old_refresh = reg["refresh_token"]

    rs = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert rs.status_code == 200
    assert rs.json()["message"] == ru.json()["message"]
    assert len(brevo_configured) == 1
    otp = _extract_six_digit_otp(brevo_configured[0]["json"])

    rv = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "password_reset", "otp_code": otp},
    )
    assert rv.status_code == 200
    tok = rv.json()["verification_token"]

    rc = client.post(
        "/api/v1/auth/email-otp/password-reset/confirm",
        json={"email": email, "verification_token": tok, "new_password": "NewPassword@456"},
    )
    assert rc.status_code == 200

    rc_reuse = client.post(
        "/api/v1/auth/email-otp/password-reset/confirm",
        json={"email": email, "verification_token": tok, "new_password": "AnotherPassword@789"},
    )
    assert rc_reuse.status_code == 400

    assert client.post("/api/v1/auth/login", json={"identifier": email, "password": "OldPassword@123"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"identifier": email, "password": "NewPassword@456"}).status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401

    # EMAIL_OTP_ONLY=True ensures only the single OTP email is sent (no receipt/token/security notice emails)
    assert len(brevo_configured) == 1
    from app.integrations.email_provider import send_security_notification_email
    from app.services.notification_service import _safe_send_email

    assert send_security_notification_email(email, "Test", "Should skip") == (False, "email_otp_only_mode")
    assert _safe_send_email(email, "Order Confirmed", "Token 0001") == ("skipped", "email_otp_only_mode")


def test_brevo_api_failure_returns_502_and_invalidates_otp(client, brevo_configured, monkeypatch):
    email = "brevo.fail@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)

    def _failing_post(url: str, *, headers=None, json=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 500
        return resp

    monkeypatch.setattr(httpx, "post", _failing_post)
    r = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r.status_code == 502
    assert "xkeysib" not in r.text

    db = SessionLocal()
    try:
        rec = db.scalar(select(EmailOtpCode).where(EmailOtpCode.email == email))
        assert rec is not None and rec.invalidated_at is not None
    finally:
        db.close()

    _clear_email_otps(email)

    def _timeout_post(url: str, *, headers=None, json=None, timeout=None):
        raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(httpx, "post", _timeout_post)
    rt = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert rt.status_code == 502


def test_per_email_hourly_rate_limit(client, brevo_configured):
    email = "brevo.ratelimit@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)

    db = SessionLocal()
    try:
        for i in range(6):
            db.add(
                EmailOtpCode(
                    email=email,
                    purpose="password_reset",
                    otp_hash=_hash_otp(email, "password_reset", f"10000{i}"),
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=10 + i),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                    attempts=0,
                    max_attempts=5,
                )
            )
        db.commit()
    finally:
        db.close()

    r = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r.status_code == 429


def test_concurrent_password_reset_token_single_use(client, brevo_configured):
    email = "brevo.concurrent@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email, password="InitPassword@123", name="Race User")

    client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    otp = _extract_six_digit_otp(brevo_configured[-1]["json"])
    rv = client.post(
        "/api/v1/auth/email-otp/verify",
        json={"email": email, "purpose": "password_reset", "otp_code": otp},
    )
    assert rv.status_code == 200
    tok = rv.json()["verification_token"]

    from app.services.email_otp_service import confirm_password_reset_via_otp

    def _attempt(idx: int) -> int:
        db = SessionLocal()
        try:
            confirm_password_reset_via_otp(
                db, email=email, verification_token=tok, new_password=f"RacePass@{idx}999"
            )
            return 200
        except Exception:
            return 400
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_attempt, range(4)))
    assert results.count(200) == 1


def test_brevo_api_key_redacted_in_logs():
    fmt = _JsonLogFormatter()
    rec = logging.LogRecord(
        name="collegebites.email",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed with key xkeysib-abcdef1234567890XYZ987654321 and otp_code=123456",
        args=(),
        exc_info=None,
    )
    out = fmt.format(rec)
    assert "xkeysib-abcdef1234567890" not in out
    assert "[REDACTED_BREVO_KEY]" in out
    scrubbed = scrub_sensitive_data({"brevo_api_key": "xkeysib-abc123", "otp_code": "482910", "purpose": "login"})
    assert scrubbed["brevo_api_key"] == "[REDACTED]"
    assert scrubbed["otp_code"] == "[REDACTED]"
    assert scrubbed["purpose"] == "login"


def test_automatic_failover_brevo_quota_to_resend(client, brevo_configured, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "")
    monkeypatch.setattr(settings, "EMAIL_FAILOVER_ENABLED", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_backup_key_123456")

    status_res = client.get("/api/v1/auth/email-otp/status")
    assert status_res.status_code == 200
    assert status_res.json()["provider"] == "brevo"
    assert status_res.json()["backup_providers_count"] == 1

    calls: list[str] = []

    def _failover_post(url: str, *, headers=None, json=None, timeout=None):
        calls.append(url)
        resp = MagicMock()
        if "api.brevo.com" in url:
            resp.status_code = 429
            resp.text = '{"message":"daily credit limit exceeded"}'
        else:
            resp.status_code = 200
            resp.text = '{"id":"re_msg_123"}'
        return resp

    monkeypatch.setattr(httpx, "post", _failover_post)
    email = "brevo.failover@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)

    r = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r.status_code == 200
    assert r.json()["sent"] is True
    assert any("api.brevo.com" in u for u in calls)
    assert any("api.resend.com" in u for u in calls)

    from app.models import AuditLog

    db = SessionLocal()
    try:
        log = db.scalar(
            select(AuditLog).where(AuditLog.action == "email_otp.sent").order_by(AuditLog.created_at.desc()).limit(1)
        )
        assert log is not None
        assert log.details["provider"] == "resend"
        assert log.details["failover_used"] is True
    finally:
        db.close()


def test_all_providers_quota_exhausted_returns_503_guidance(client, brevo_configured, monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "brevo")
    monkeypatch.setattr(settings, "EMAIL_FAILOVER_ENABLED", False)

    def _quota_post(url: str, *, headers=None, json=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 429
        resp.text = '{"message":"Not enough credits"}'
        return resp

    monkeypatch.setattr(httpx, "post", _quota_post)
    email = "brevo.quota@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)

    r_rst = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r_rst.status_code == 503
    assert "canteen admin" in r_rst.json()["detail"].lower()


def test_configurable_campus_ip_hourly_limit(client, brevo_configured, monkeypatch):
    monkeypatch.setattr(settings, "OTP_MAX_PER_IP_PER_HOUR", 25)
    email_ok = "campus24@campus.edu"
    email_blk = "campus25@campus.edu"
    _register_user(client, email_ok)
    _register_user(client, email_blk)

    db = SessionLocal()
    try:
        for i in range(24):
            db.add(
                EmailOtpCode(
                    email=f"campus{i}@campus.edu",
                    purpose="password_reset",
                    otp_hash=_hash_otp(f"campus{i}@campus.edu", "password_reset", "123456"),
                    ip_address="testclient",
                    created_at=datetime.now(timezone.utc) - timedelta(minutes=5),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                    attempts=0,
                    max_attempts=5,
                )
            )
        db.commit()
    finally:
        db.close()

    r_ok = client.post("/api/v1/auth/email-otp/send", json={"email": email_ok, "purpose": "password_reset"})
    assert r_ok.status_code == 200

    r_blocked = client.post("/api/v1/auth/email-otp/send", json={"email": email_blk, "purpose": "password_reset"})
    assert r_blocked.status_code == 429


def test_redis_cooldown_accelerates_and_fails_open(client, brevo_configured, monkeypatch):
    from app.core.redis_client import get_redis

    email = "brevo.redis@campus.edu"
    _clear_email_otps(email)
    _register_user(client, email)
    cd_key = f"cb:email_otp:cd:password_reset:{email}"
    get_redis().delete(cd_key)

    r1 = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r1.status_code == 200
    assert get_redis().ttl(cd_key) > 0

    r2 = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r2.status_code == 429
    assert int(r2.headers.get("retry-after", "0")) > 0

    import app.services.email_otp_service as svc

    monkeypatch.setattr(svc, "_get_redis_cooldown_ttl", lambda purpose, em: 0)
    monkeypatch.setattr(svc, "_set_redis_cooldown", lambda purpose, em, s: None)
    r3 = client.post("/api/v1/auth/email-otp/send", json={"email": email, "purpose": "password_reset"})
    assert r3.status_code == 429
