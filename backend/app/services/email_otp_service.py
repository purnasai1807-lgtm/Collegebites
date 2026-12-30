"""Secure Brevo Transactional Email OTP Service.

Guarantees:
- Cryptographically secure 6-digit OTPs via `secrets.randbelow`
- HMAC-SHA256 hashed storage only (bound to purpose + normalized email)
- 5-minute expiry, max 5 attempts, 60-second resend cooldown
- Invalidation of prior unused OTPs on re-issue
- Strict single-use consumption with row-level locking on PostgreSQL
- Per-email and per-IP rate limiting + account-enumeration protection
- Zero logging of raw OTP codes or Brevo API keys
"""

from __future__ import annotations

import hmac
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.redis_client import safe_redis
from app.core.security import hash_password, hmac_sha256_hex
from app.integrations.email_provider import (
    configured_email_providers,
    resolve_email_provider,
    send_password_reset_otp_email,
    send_security_notification_email,
    send_verification_otp_email,
)
from app.models.auth import EmailOtpCode, RefreshToken, SessionRecord, User
from app.services.audit_service import record_audit_log

logger = logging.getLogger("collegebites.email_otp")

VALID_PURPOSES = frozenset({"register_verify", "password_reset"})
_VERIFICATION_TOKEN_EXPIRY_MINUTES = 15


def _max_per_email_per_hour() -> int:
    return max(1, int(settings.OTP_MAX_PER_EMAIL_PER_HOUR or 6))


def _max_per_ip_per_hour() -> int:
    return max(10, int(settings.OTP_MAX_PER_IP_PER_HOUR or 150))


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _is_pg(db: Session) -> bool:
    try:
        b = db.get_bind()
        return b is not None and b.dialect.name == "postgresql"
    except Exception:
        return False


def _normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def _hash_otp(email: str, purpose: str, otp_code: str) -> str:
    secret = settings.effective_otp_secret
    return hmac_sha256_hex(secret, f"email_otp:{purpose}:{_normalize_email(email)}:{otp_code.strip()}")


def _hash_ver_token(raw_token: str) -> str:
    secret = settings.effective_otp_secret
    return hmac_sha256_hex(secret, f"email_otp_tok:{raw_token.strip()}")


def _generate_six_digit_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def get_email_otp_status() -> dict:
    providers = configured_email_providers()
    return {
        "configured": bool(providers),
        "provider": providers[0] if providers else None,
        "backup_providers_count": max(0, len(providers) - 1),
        "expiry_minutes": max(1, int(settings.OTP_EXPIRY_MINUTES or 5)),
        "max_attempts": max(1, int(settings.OTP_MAX_ATTEMPTS or 5)),
        "resend_cooldown_seconds": max(10, int(settings.OTP_RESEND_COOLDOWN_SECONDS or 60)),
    }


def _cooldown_redis_key(purpose: str, email: str) -> str:
    return f"cb:email_otp:cd:{purpose}:{_normalize_email(email)}"


def _set_redis_cooldown(purpose: str, email: str, cooldown_seconds: int) -> None:
    safe_redis(lambda r: r.setex(_cooldown_redis_key(purpose, email), max(10, int(cooldown_seconds)), "1"))


def _get_redis_cooldown_ttl(purpose: str, email: str) -> int:
    ttl = safe_redis(lambda r: int(r.ttl(_cooldown_redis_key(purpose, email)) or 0), default=0)
    return max(0, int(ttl or 0))


def _check_cooldown_and_quotas(
    db: Session,
    *,
    email: str,
    purpose: str,
    ip_address: Optional[str],
    now: datetime,
    raise_on_cooldown: bool = True,
) -> int:
    """Return remaining cooldown seconds (0 if allowed). Raises 429 on cooldown/quota abuse."""
    cooldown_s = max(10, int(settings.OTP_RESEND_COOLDOWN_SECONDS or 60))
    redis_ttl = _get_redis_cooldown_ttl(purpose, email)
    if redis_ttl > 0:
        if raise_on_cooldown:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Please wait {redis_ttl} seconds before requesting another verification code.",
                headers={"Retry-After": str(redis_ttl)},
            )
        return redis_ttl
    latest = db.scalar(
        select(EmailOtpCode)
        .where(EmailOtpCode.email == email, EmailOtpCode.purpose == purpose)
        .order_by(EmailOtpCode.created_at.desc())
        .limit(1)
    )
    if latest is not None and latest.created_at is not None:
        elapsed = (now - (_as_utc(latest.created_at) or now)).total_seconds()
        if elapsed < cooldown_s:
            remaining = max(1, int(cooldown_s - elapsed + 0.999))
            if raise_on_cooldown:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Please wait {remaining} seconds before requesting another verification code.",
                    headers={"Retry-After": str(remaining)},
                )
            return remaining

    one_hour_ago = now - timedelta(hours=1)
    email_cnt = int(
        db.scalar(
            select(func.count(EmailOtpCode.id)).where(
                EmailOtpCode.email == email,
                EmailOtpCode.created_at >= one_hour_ago,
            )
        )
        or 0
    )
    if email_cnt >= _max_per_email_per_hour():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many verification codes requested for this email. Please try again later.",
        )
    if ip_address:
        ip_cnt = int(
            db.scalar(
                select(func.count(EmailOtpCode.id)).where(
                    EmailOtpCode.ip_address == ip_address,
                    EmailOtpCode.created_at >= one_hour_ago,
                )
            )
            or 0
        )
        if ip_cnt >= _max_per_ip_per_hour():
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many verification requests from this network. Please try again later.",
            )
    return 0


def send_email_otp(
    db: Session,
    *,
    email: str,
    purpose: str,
    ip_address: Optional[str] = None,
) -> dict:
    """Issue and dispatch a 6-digit OTP via Brevo (or configured email provider)."""
    if purpose not in VALID_PURPOSES:
        raise HTTPException(status_code=400, detail="Unsupported OTP purpose")
    norm_email = _normalize_email(email)
    if not norm_email or "@" not in norm_email:
        raise HTTPException(status_code=400, detail="Please enter a valid email address")

    provider = resolve_email_provider()
    expiry_minutes = max(1, int(settings.OTP_EXPIRY_MINUTES or 5))
    max_attempts = max(1, int(settings.OTP_MAX_ATTEMPTS or 5))
    cooldown_seconds = max(10, int(settings.OTP_RESEND_COOLDOWN_SECONDS or 60))
    now = _utcnow()

    if not provider:
        return {
            "sent": False,
            "configured": False,
            "message": "Email OTP delivery is not configured on this server yet. Set BREVO_API_KEY and BREVO_SENDER_EMAIL.",
            "expires_in_minutes": expiry_minutes,
            "resend_cooldown_seconds": cooldown_seconds,
        }

    # Check IP hourly limit up front even on unknown emails
    if ip_address:
        one_hour_ago = now - timedelta(hours=1)
        ip_cnt = int(
            db.scalar(
                select(func.count(EmailOtpCode.id)).where(
                    EmailOtpCode.ip_address == ip_address,
                    EmailOtpCode.created_at >= one_hour_ago,
                )
            )
            or 0
        )
        if ip_cnt >= _max_per_ip_per_hour():
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many verification requests from this network. Please try again later.",
            )

    user = db.scalar(select(User).where(User.email == norm_email))

    # Account-enumeration protection for password reset: never disclose whether email exists!
    if purpose == "password_reset" and (user is None or not user.is_active):
        return {
            "sent": True,
            "configured": True,
            "message": "If an active account matches this email, a 6-digit verification code has been sent.",
            "expires_in_minutes": expiry_minutes,
            "resend_cooldown_seconds": cooldown_seconds,
        }

    if purpose == "register_verify" and user is not None and user.is_verified:
        # Don't leak account state aggressively; still enforce cooldown cleanly
        _check_cooldown_and_quotas(db, email=norm_email, purpose=purpose, ip_address=ip_address, now=now)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email is already registered and verified. Please sign in.",
        )

    _check_cooldown_and_quotas(db, email=norm_email, purpose=purpose, ip_address=ip_address, now=now)

    # Invalidate any previously issued unused OTPs for (email, purpose)
    for prev in db.scalars(
        select(EmailOtpCode).where(
            EmailOtpCode.email == norm_email,
            EmailOtpCode.purpose == purpose,
            EmailOtpCode.used_at.is_(None),
            EmailOtpCode.invalidated_at.is_(None),
        )
    ).all():
        prev.invalidated_at = now

    otp_code = _generate_six_digit_otp()
    otp_hash = _hash_otp(norm_email, purpose, otp_code)
    rec = EmailOtpCode(
        email=norm_email,
        user_id=user.id if user else None,
        purpose=purpose,
        otp_hash=otp_hash,
        attempts=0,
        max_attempts=max_attempts,
        ip_address=ip_address,
        expires_at=now + timedelta(minutes=expiry_minutes),
    )
    db.add(rec)
    db.flush()

    if purpose == "register_verify":
        delivered, detail = send_verification_otp_email(norm_email, otp_code, expiry_minutes)
    else:
        delivered, detail = send_password_reset_otp_email(norm_email, otp_code, expiry_minutes)

    if not delivered:
        rec.invalidated_at = now
        is_quota = "quota_exceeded" in (detail or "")
        record_audit_log(
            db,
            action="email_otp.quota_exceeded" if is_quota else "email_otp.delivery_failed",
            entity_type="email_otp",
            entity_id=str(rec.id),
            actor_user_id=user.id if user else None,
            ip_address=ip_address,
            details={"purpose": purpose, "provider": provider, "reason": detail},
        )
        db.commit()
        if is_quota:
            msg = (
                "Daily email verification limit reached. You can still create your account now without OTP and verify your email later."
                if purpose == "register_verify"
                else "Daily email sending limit reached. Please try again later or ask your Canteen Admin to reset your password."
            )
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=msg)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to deliver verification email right now. Please try again shortly.",
        )

    delivered_provider = detail if detail in ("brevo", "resend", "sendgrid", "smtp") else provider
    record_audit_log(
        db,
        action="email_otp.sent",
        entity_type="email_otp",
        entity_id=str(rec.id),
        actor_user_id=user.id if user else None,
        ip_address=ip_address,
        details={"purpose": purpose, "provider": delivered_provider, "failover_used": delivered_provider != provider},
    )
    db.commit()
    _set_redis_cooldown(purpose, norm_email, cooldown_seconds)
    return {
        "sent": True,
        "configured": True,
        "message": (
            "If an active account matches this email, a 6-digit verification code has been sent."
            if purpose == "password_reset"
            else "A 6-digit verification code has been sent to your email."
        ),
        "expires_in_minutes": expiry_minutes,
        "resend_cooldown_seconds": cooldown_seconds,
    }


def verify_email_otp(
    db: Session,
    *,
    email: str,
    purpose: str,
    otp_code: str,
    ip_address: Optional[str] = None,
) -> dict:
    """Atomically verify a 6-digit OTP and return a short-lived verification/reset token."""
    if purpose not in VALID_PURPOSES:
        raise HTTPException(status_code=400, detail="Unsupported OTP purpose")
    norm_email = _normalize_email(email)
    clean_otp = "".join(ch for ch in (otp_code or "") if ch.isdigit())
    if len(clean_otp) != 6:
        raise HTTPException(status_code=400, detail="Please enter a valid 6-digit verification code.")

    now = _utcnow()
    stmt = (
        select(EmailOtpCode)
        .where(
            EmailOtpCode.email == norm_email,
            EmailOtpCode.purpose == purpose,
            EmailOtpCode.used_at.is_(None),
            EmailOtpCode.invalidated_at.is_(None),
        )
        .order_by(EmailOtpCode.created_at.desc())
        .limit(1)
    )
    if _is_pg(db):
        stmt = stmt.with_for_update()
    rec = db.scalar(stmt)
    if rec is None:
        raise HTTPException(status_code=400, detail="Invalid or expired verification code.")

    exp_at = _as_utc(rec.expires_at)
    if exp_at is not None and exp_at <= now:
        rec.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=400, detail="Verification code has expired. Please request a new one.")

    if int(rec.attempts or 0) >= int(rec.max_attempts or 5):
        rec.invalidated_at = now
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Maximum verification attempts exceeded. Please request a new code.",
        )

    expected_hash = _hash_otp(norm_email, purpose, clean_otp)
    if not hmac.compare_digest(rec.otp_hash, expected_hash):
        rec.attempts = int(rec.attempts or 0) + 1
        remaining = max(0, int(rec.max_attempts or 5) - rec.attempts)
        if remaining == 0:
            rec.invalidated_at = now
        record_audit_log(
            db,
            action="email_otp.verify_failed",
            entity_type="email_otp",
            entity_id=str(rec.id),
            actor_user_id=rec.user_id,
            ip_address=ip_address,
            details={"purpose": purpose, "attempts": rec.attempts},
        )
        db.commit()
        if remaining == 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum verification attempts exceeded. Please request a new code.",
            )
        raise HTTPException(
            status_code=400,
            detail=f"Invalid verification code. {remaining} attempt(s) remaining.",
        )

    raw_token = secrets.token_urlsafe(32)
    rec.verified_at = now
    rec.verification_token_hash = _hash_ver_token(raw_token)
    rec.verification_token_expires_at = now + timedelta(minutes=_VERIFICATION_TOKEN_EXPIRY_MINUTES)

    # For existing unverified accounts verifying email, activate immediately and mark OTP used!
    account_activated = False
    if purpose == "register_verify" and rec.user_id is not None:
        user = db.get(User, rec.user_id)
        if user is not None and not user.is_verified:
            user.is_verified = True
            rec.used_at = now
            account_activated = True
            try:
                send_security_notification_email(
                    norm_email,
                    "Email Verified",
                    "Your email address has been successfully verified on CollegeBites.",
                    [f"Verified at: {now.strftime('%Y-%m-%d %H:%M UTC')}"],
                )
            except Exception:
                pass

    record_audit_log(
        db,
        action="email_otp.verified",
        entity_type="email_otp",
        entity_id=str(rec.id),
        actor_user_id=rec.user_id,
        ip_address=ip_address,
        details={"purpose": purpose, "account_activated": account_activated},
    )
    db.commit()
    return {
        "verified": True,
        "purpose": purpose,
        "account_activated": account_activated,
        "verification_token": raw_token,
        "message": (
            "Email verified successfully!"
            if purpose == "register_verify"
            else "Verification code confirmed. You may now set your new password."
        ),
    }


def consume_registration_verification_token(db: Session, *, email: str, raw_token: str) -> bool:
    """Atomically consume a pre-verified registration email token. Returns True iff valid."""
    if not email or not raw_token:
        return False
    norm_email = _normalize_email(email)
    tok_hash = _hash_ver_token(raw_token)
    now = _utcnow()
    stmt = select(EmailOtpCode).where(
        EmailOtpCode.verification_token_hash == tok_hash,
        EmailOtpCode.email == norm_email,
        EmailOtpCode.purpose == "register_verify",
        EmailOtpCode.used_at.is_(None),
        EmailOtpCode.invalidated_at.is_(None),
    )
    if _is_pg(db):
        stmt = stmt.with_for_update()
    rec = db.scalar(stmt)
    if rec is None or rec.verified_at is None:
        return False
    tok_exp = _as_utc(rec.verification_token_expires_at)
    if tok_exp is None or tok_exp <= now:
        rec.invalidated_at = now
        return False
    claim = db.execute(
        update(EmailOtpCode)
        .where(
            EmailOtpCode.id == rec.id,
            EmailOtpCode.used_at.is_(None),
            EmailOtpCode.invalidated_at.is_(None),
        )
        .values(used_at=now)
    )
    if (claim.rowcount or 0) != 1:
        return False
    rec.used_at = now
    return True


def confirm_password_reset_via_otp(
    db: Session,
    *,
    email: str,
    new_password: str,
    otp_code: Optional[str] = None,
    verification_token: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> None:
    """Atomically consume a verified OTP or verification token to reset password & revoke all active sessions."""
    norm_email = _normalize_email(email)
    now = _utcnow()

    if verification_token and verification_token.strip():
        tok_hash = _hash_ver_token(verification_token)
        stmt = select(EmailOtpCode).where(
            EmailOtpCode.verification_token_hash == tok_hash,
            EmailOtpCode.email == norm_email,
            EmailOtpCode.purpose == "password_reset",
            EmailOtpCode.used_at.is_(None),
            EmailOtpCode.invalidated_at.is_(None),
        )
        if _is_pg(db):
            stmt = stmt.with_for_update()
        rec = db.scalar(stmt)
        if rec is None or rec.verified_at is None:
            raise HTTPException(status_code=400, detail="Invalid or already-used password reset verification token.")
        tok_exp = _as_utc(rec.verification_token_expires_at)
        if tok_exp is None or tok_exp <= now:
            rec.invalidated_at = now
            db.commit()
            raise HTTPException(status_code=400, detail="Password reset session has expired. Please request a new code.")
    elif otp_code and otp_code.strip():
        # Verify OTP directly inside the same flow
        verify_email_otp(db, email=norm_email, purpose="password_reset", otp_code=otp_code, ip_address=ip_address)
        rec = db.scalar(
            select(EmailOtpCode)
            .where(
                EmailOtpCode.email == norm_email,
                EmailOtpCode.purpose == "password_reset",
                EmailOtpCode.used_at.is_(None),
                EmailOtpCode.invalidated_at.is_(None),
                EmailOtpCode.verified_at.is_not(None),
            )
            .order_by(EmailOtpCode.verified_at.desc())
            .limit(1)
        )
        if rec is None:
            raise HTTPException(status_code=400, detail="Invalid or expired verification code.")
    else:
        raise HTTPException(status_code=400, detail="Verification code or token is required.")

    user = db.get(User, rec.user_id) if rec.user_id else db.scalar(select(User).where(User.email == norm_email))
    if user is None or not user.is_active:
        rec.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=400, detail="Unable to complete password reset for this account.")

    # Single-use atomic claim (prevents concurrent double-use on both PostgreSQL and SQLite)
    claim = db.execute(
        update(EmailOtpCode)
        .where(
            EmailOtpCode.id == rec.id,
            EmailOtpCode.used_at.is_(None),
            EmailOtpCode.invalidated_at.is_(None),
        )
        .values(used_at=now)
    )
    if (claim.rowcount or 0) != 1:
        db.rollback()
        raise HTTPException(status_code=400, detail="Invalid or already-used password reset verification token.")
    rec.used_at = now
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    user.password_changed_at = now
    user.locked_until = None
    user.failed_login_attempts = 0
    if not user.is_verified:
        user.is_verified = True

    revoked_sessions = db.scalars(
        select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
    ).all()
    for sess in revoked_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        tok.revoked_at = now

    # Invalidate any other outstanding password-reset OTPs for this email
    for other in db.scalars(
        select(EmailOtpCode).where(
            EmailOtpCode.email == norm_email,
            EmailOtpCode.purpose == "password_reset",
            EmailOtpCode.id != rec.id,
            EmailOtpCode.used_at.is_(None),
            EmailOtpCode.invalidated_at.is_(None),
        )
    ).all():
        other.invalidated_at = now

    record_audit_log(
        db,
        action="user.password_reset_via_email_otp",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        ip_address=ip_address,
        details={"revoked_sessions": len(revoked_sessions)},
    )
    db.commit()

    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)

    try:
        send_security_notification_email(
            norm_email,
            "Password Changed",
            "Your CollegeBites password was successfully reset using email OTP verification.",
            [
                f"Time: {now.strftime('%Y-%m-%d %H:%M UTC')}",
                f"Active sessions signed out: {len(revoked_sessions)}",
            ],
        )
    except Exception as exc:
        logger.warning("Post-reset security email notification failed: %s", type(exc).__name__)


def cleanup_expired_email_otps(db: Session, *, retention_hours: int = 24) -> int:
    cutoff = _utcnow() - timedelta(hours=retention_hours)
    res = db.execute(delete(EmailOtpCode).where(EmailOtpCode.expires_at < cutoff))
    return int(res.rowcount or 0)
