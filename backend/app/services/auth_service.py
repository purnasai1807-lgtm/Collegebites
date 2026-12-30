import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import jwt
from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.mfa import (
    PRIVILEGED_MFA_ROLES,
    build_otpauth_uri,
    consume_recovery_code,
    create_mfa_challenge_token,
    decode_mfa_challenge_token,
    decrypt_mfa_secret,
    encrypt_mfa_secret,
    generate_recovery_codes,
    generate_totp_secret,
    verify_totp_code,
)
from app.core.permissions import (
    ALL_ROLES,
    OWNER_TOKEN_SCOPE,
    ROLE_COLLEGE_OWNER,
    ROLE_CUSTOMER,
    load_user_roles_and_permissions,
)
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_password_reset_token,
    hash_password,
    hash_password_reset_token,
    sha256_hex,
    verify_password,
)
from app.integrations.email_provider import resolve_email_provider, send_password_reset_email
from app.models.auth import (
    CustomerProfile,
    PasswordResetToken,
    Permission,
    RefreshToken,
    Role,
    RolePermission,
    SessionRecord,
    StaffProfile,
    User,
    UserRole,
)
from app.models.promotion import LoyaltyAccount, LoyaltyTransaction
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    OwnerCreateRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    PasswordResetRequestResponse,
    RegisterCustomerRequest,
    StaffCreateRequest,
    TokenResponse,
    UserOut,
    UserRoleAssignRequest,
)
from app.services.audit_service import record_audit_log


def recompute_loyalty_tier(acct: LoyaltyAccount) -> None:
    if acct.lifetime_points >= 1000:
        acct.tier_level = "PLATINUM"
    elif acct.lifetime_points >= 500:
        acct.tier_level = "GOLD"
    elif acct.lifetime_points >= 200:
        acct.tier_level = "SILVER"
    else:
        acct.tier_level = "BRONZE"


def _ensure_college_owner_role(db: Session) -> Role:
    role = db.scalar(select(Role).where(Role.name == ROLE_COLLEGE_OWNER))
    if not role:
        role = Role(
            name=ROLE_COLLEGE_OWNER,
            display_name="College Owner",
            description="Read-only executive cafeteria analytics role",
            is_system=True,
        )
        db.add(role)
        db.flush()
    perm = db.scalar(select(Permission).where(Permission.code == "owner_analytics:view"))
    if not perm:
        perm = Permission(
            code="owner_analytics:view",
            resource="owner_analytics",
            action="view",
            description="Read-only College Owner analytics access",
        )
        db.add(perm)
        db.flush()
    link = db.scalar(
        select(RolePermission).where(RolePermission.role_id == role.id, RolePermission.permission_id == perm.id)
    )
    if not link:
        db.add(RolePermission(role_id=role.id, permission_id=perm.id))
        db.flush()
    return role


def build_user_out(
    db: Session,
    user: User,
    *,
    preloaded_rbac: Optional[tuple[set[str], set[str], Optional[UUID]]] = None,
) -> UserOut:
    roles, perms, assigned_canteen_id = (
        preloaded_rbac if preloaded_rbac is not None else load_user_roles_and_permissions(db, user.id)
    )
    assigned_counter_id: Optional[UUID] = None
    if user.user_kind not in ("customer", "owner"):
        staff_prof = db.scalar(select(StaffProfile).where(StaffProfile.user_id == user.id))
        if staff_prof:
            assigned_counter_id = staff_prof.assigned_counter_id
    return UserOut(
        id=user.id,
        email=user.email,
        phone=user.phone,
        full_name=user.full_name,
        user_kind=user.user_kind,
        is_active=user.is_active,
        is_verified=user.is_verified,
        must_change_password=bool(getattr(user, "must_change_password", False)),
        password_changed_at=getattr(user, "password_changed_at", None),
        mfa_enabled=bool(getattr(user, "mfa_enabled", False)),
        mfa_required=bool(getattr(user, "mfa_required", False) or roles.intersection(PRIVILEGED_MFA_ROLES)),
        last_login_at=getattr(user, "last_login_at", None),
        roles=sorted(roles),
        permissions=sorted(perms),
        assigned_canteen_id=assigned_canteen_id,
        assigned_counter_id=assigned_counter_id,
        created_at=user.created_at,
    )


def _issue_session_tokens(
    db: Session,
    user: User,
    device_info: Optional[str] = None,
    ip_address: Optional[str] = None,
    token_scope: Optional[str] = None,
) -> TokenResponse:
    now = datetime.now(timezone.utc)
    session_rec = SessionRecord(
        user_id=user.id,
        device_info=device_info,
        ip_address=ip_address,
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )
    db.add(session_rec)
    db.flush()

    roles, perms, assigned_cid = load_user_roles_and_permissions(db, user.id)
    access_token = create_access_token(
        subject=str(user.id),
        session_id=str(session_rec.id),
        roles=sorted(roles),
        permissions=sorted(perms),
        token_scope=token_scope,
    )
    refresh_jwt, jti, refresh_exp = create_refresh_token(
        subject=str(user.id),
        session_id=str(session_rec.id),
        token_scope=token_scope,
    )
    db.add(
        RefreshToken(
            session_id=session_rec.id,
            user_id=user.id,
            jti=jti,
            token_hash=sha256_hex(refresh_jwt),
            expires_at=refresh_exp,
        )
    )
    user.last_login_at = now
    db.commit()
    db.refresh(user)
    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_jwt,
        expires_in_seconds=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=build_user_out(db, user, preloaded_rbac=(roles, perms, assigned_cid)),
    )


def register_customer(
    db: Session, data: RegisterCustomerRequest, ip_address: Optional[str] = None
) -> TokenResponse:
    conditions = []
    if data.email:
        conditions.append(User.email == data.email.lower())
    if data.phone:
        conditions.append(User.phone == data.phone.strip())

    existing = db.scalar(select(User).where(or_(*conditions))) if conditions else None
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email or phone already exists",
        )

    customer_role = db.scalar(select(Role).where(Role.name == ROLE_CUSTOMER))
    if not customer_role:
        raise HTTPException(status_code=500, detail="System roles not initialized")

    is_email_verified = True
    if data.email and data.email_verification_token:
        from app.services.email_otp_service import consume_registration_verification_token

        if not consume_registration_verification_token(
            db, email=data.email.lower(), raw_token=data.email_verification_token
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or expired email verification token. Please verify your email again.",
            )
        is_email_verified = True

    user = User(
        email=data.email.lower() if data.email else None,
        phone=data.phone.strip() if data.phone else None,
        full_name=data.full_name.strip(),
        password_hash=hash_password(data.password),
        user_kind="customer",
        is_active=True,
        is_verified=is_email_verified,
    )
    db.add(user)
    db.flush()

    db.add(UserRole(user_id=user.id, role_id=customer_role.id))
    db.add(
        CustomerProfile(
            user_id=user.id,
            college_id_number=data.college_id_number,
            department=data.department,
            dietary_preference=data.dietary_preference,
        )
    )
    my_loyalty = LoyaltyAccount(
        user_id=user.id,
        referral_code=f"CB{secrets.token_hex(4).upper()}",
        points_balance=0,
        lifetime_points=0,
    )
    if data.referral_code:
        ref_code = data.referral_code.strip().upper()
        referrer = db.scalar(
            select(LoyaltyAccount).where(LoyaltyAccount.referral_code == ref_code).with_for_update()
        )
        if referrer and referrer.user_id != user.id:
            my_loyalty.referred_by_user_id = referrer.user_id
            my_loyalty.points_balance += 50
            my_loyalty.lifetime_points += 50
            recompute_loyalty_tier(my_loyalty)
            referrer.points_balance += 50
            referrer.lifetime_points += 50
            recompute_loyalty_tier(referrer)
            db.add(my_loyalty)
            db.flush()
            db.add_all([
                LoyaltyTransaction(
                    loyalty_account_id=my_loyalty.id,
                    points_delta=50,
                    transaction_type="referral_bonus",
                    description=f"Welcome referral bonus ({ref_code})",
                ),
                LoyaltyTransaction(
                    loyalty_account_id=referrer.id,
                    points_delta=50,
                    transaction_type="referral_bonus",
                    description=f"Referred {user.full_name}",
                ),
            ])
        else:
            db.add(my_loyalty)
    else:
        db.add(my_loyalty)
    record_audit_log(
        db,
        action="customer.registered",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        actor_role=ROLE_CUSTOMER,
        ip_address=ip_address,
        details={"email": user.email, "phone": user.phone},
    )
    return _issue_session_tokens(db, user, ip_address=ip_address)


_STAFF_PORTAL_ROLES = frozenset(
    {
        "super_admin",
        "college_admin",
        "canteen_manager",
        "cashier",
        "kitchen_staff",
        "inventory_manager",
        "pickup_staff",
        "food_safety_inspector",
    }
)
_ADMIN_PORTAL_ROLES = frozenset({"COLLEGE_OWNER", "super_admin", "college_admin"})


def _enforce_portal_access(
    db: Session,
    user: User,
    roles: set[str],
    portal: Optional[str],
    ip_address: Optional[str],
) -> None:
    if not portal:
        return
    p = portal.strip().lower()
    if p == "student":
        if roles.intersection(_STAFF_PORTAL_ROLES) or ROLE_COLLEGE_OWNER in roles:
            record_audit_log(
                db,
                action="user.portal_access_denied",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
                actor_role=next(iter(roles), "unknown"),
                ip_address=ip_address,
                details={"portal": p, "reason": "privileged_account_on_student_portal"},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Please sign in through your private access portal.",
            )
    elif p == "staff":
        if not roles.intersection(_STAFF_PORTAL_ROLES):
            record_audit_log(
                db,
                action="user.portal_access_denied",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
                actor_role=next(iter(roles), "unknown"),
                ip_address=ip_address,
                details={"portal": p, "reason": "non_staff_account_on_staff_portal"},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This login portal is restricted to authorized campus staff.",
            )
    elif p == "admin":
        if not roles.intersection(_ADMIN_PORTAL_ROLES):
            record_audit_log(
                db,
                action="user.portal_access_denied",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
                actor_role=next(iter(roles), "unknown"),
                ip_address=ip_address,
                details={"portal": p, "reason": "non_admin_account_on_admin_portal"},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This login portal is restricted to authorized administrators and College Owner.",
            )
    elif p == "owner":
        if roles != {ROLE_COLLEGE_OWNER}:
            record_audit_log(
                db,
                action="user.portal_access_denied",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
                actor_role=next(iter(roles), "unknown"),
                ip_address=ip_address,
                details={"portal": p, "reason": "non_owner_on_owner_portal"},
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This login is restricted to authorized College Owner accounts.",
            )


def _should_require_mfa(user: User, roles: set[str]) -> bool:
    if bool(getattr(user, "mfa_enabled", False)):
        return True
    if bool(getattr(user, "mfa_required", False)):
        return True
    if settings.PRIVILEGED_MFA_REQUIRED and roles.intersection(PRIVILEGED_MFA_ROLES):
        return True
    return False


def _issue_mfa_challenge_response(
    db: Session,
    user: User,
    roles: set[str],
    *,
    portal: Optional[str],
    token_scope: Optional[str],
    device_info: Optional[str],
    ip_address: Optional[str],
) -> TokenResponse:
    setup_required = not bool(getattr(user, "mfa_enabled", False) and getattr(user, "mfa_secret_encrypted", None))
    purpose = "enroll" if setup_required else "verify"
    challenge = create_mfa_challenge_token(
        user_id=str(user.id),
        purpose=purpose,
        portal=portal,
        token_scope=token_scope,
        device_info=device_info,
    )
    record_audit_log(
        db,
        action="user.mfa_challenge_issued",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        actor_role=next(iter(roles), user.user_kind),
        ip_address=ip_address,
        details={"purpose": purpose, "portal": portal or "default"},
    )
    db.commit()
    return TokenResponse(
        mfa_required=True,
        mfa_setup_required=setup_required,
        mfa_challenge_token=challenge,
    )


def start_mfa_enrollment(db: Session, challenge_token: str, ip_address: Optional[str] = None) -> dict:
    try:
        payload = decode_mfa_challenge_token(challenge_token)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired MFA challenge token") from exc
    if payload.get("purpose") != "enroll":
        raise HTTPException(status_code=400, detail="MFA challenge token is not valid for enrollment")
    user = db.get(User, UUID(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status_code=403, detail="Account unavailable or deactivated")
    secret = generate_totp_secret()
    user.mfa_pending_secret_encrypted = encrypt_mfa_secret(secret)
    record_audit_log(
        db,
        action="user.mfa_enrollment_started",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        ip_address=ip_address,
    )
    db.commit()
    account_label = user.email or user.phone or str(user.id)
    return {
        "secret": secret,
        "otpauth_uri": build_otpauth_uri(secret, account_label, issuer=settings.MFA_ISSUER),
        "issuer": settings.MFA_ISSUER,
        "account_email": account_label,
    }


def confirm_mfa_enrollment(
    db: Session,
    challenge_token: str,
    code: str,
    ip_address: Optional[str] = None,
) -> TokenResponse:
    try:
        payload = decode_mfa_challenge_token(challenge_token)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired MFA challenge token") from exc
    if payload.get("purpose") != "enroll":
        raise HTTPException(status_code=400, detail="MFA challenge token is not valid for enrollment")
    user = db.get(User, UUID(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status_code=403, detail="Account unavailable or deactivated")
    if not user.mfa_pending_secret_encrypted:
        raise HTTPException(status_code=400, detail="Start MFA enrollment before confirming a code")
    plain_secret = decrypt_mfa_secret(user.mfa_pending_secret_encrypted)
    if not verify_totp_code(plain_secret, code, valid_window=1):
        record_audit_log(
            db,
            action="user.mfa_enroll_failed",
            entity_type="user",
            entity_id=str(user.id),
            actor_user_id=user.id,
            ip_address=ip_address,
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid 6-digit authenticator code. Please try again.")

    plain_recovery, hashed_recovery = generate_recovery_codes(8)
    now = datetime.now(timezone.utc)
    user.mfa_secret_encrypted = user.mfa_pending_secret_encrypted
    user.mfa_pending_secret_encrypted = None
    user.mfa_recovery_codes_hashes = hashed_recovery
    user.mfa_enabled = True
    user.mfa_required = True
    user.mfa_verified_at = now
    roles, _, _ = load_user_roles_and_permissions(db, user.id)
    token_scope = OWNER_TOKEN_SCOPE if roles == {ROLE_COLLEGE_OWNER} else None
    record_audit_log(
        db,
        action="user.mfa_enrolled",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        actor_role=next(iter(roles), user.user_kind),
        ip_address=ip_address,
    )
    tok = _issue_session_tokens(
        db,
        user,
        device_info=payload.get("dev"),
        ip_address=ip_address,
        token_scope=token_scope,
    )
    tok.recovery_codes = plain_recovery
    return tok


def verify_mfa_challenge(
    db: Session,
    challenge_token: str,
    *,
    code: Optional[str] = None,
    recovery_code: Optional[str] = None,
    ip_address: Optional[str] = None,
) -> TokenResponse:
    try:
        payload = decode_mfa_challenge_token(challenge_token)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired MFA challenge token") from exc
    if payload.get("purpose") != "verify":
        raise HTTPException(status_code=400, detail="MFA challenge token requires enrollment first")
    user = db.get(User, UUID(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status_code=403, detail="Account unavailable or deactivated")
    if not user.mfa_secret_encrypted:
        raise HTTPException(status_code=400, detail="MFA secret is not configured; contact Super Admin to reset MFA")

    used_recovery = False
    verified = False
    if code and code.strip():
        plain_secret = decrypt_mfa_secret(user.mfa_secret_encrypted)
        verified = verify_totp_code(plain_secret, code, valid_window=1)
    elif recovery_code and recovery_code.strip():
        ok, remaining = consume_recovery_code(user.mfa_recovery_codes_hashes, recovery_code)
        if ok:
            verified = True
            used_recovery = True
            user.mfa_recovery_codes_hashes = remaining

    if not verified:
        record_audit_log(
            db,
            action="user.mfa_failed",
            entity_type="user",
            entity_id=str(user.id),
            actor_user_id=user.id,
            ip_address=ip_address,
            details={"method": "recovery_code" if recovery_code else "totp"},
        )
        db.commit()
        raise HTTPException(status_code=401, detail="Invalid authenticator code or recovery code")

    user.mfa_verified_at = datetime.now(timezone.utc)
    roles, _, _ = load_user_roles_and_permissions(db, user.id)
    token_scope = OWNER_TOKEN_SCOPE if roles == {ROLE_COLLEGE_OWNER} else None
    record_audit_log(
        db,
        action="user.mfa_verified",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        actor_role=next(iter(roles), user.user_kind),
        ip_address=ip_address,
        details={"used_recovery_code": used_recovery},
    )
    return _issue_session_tokens(
        db,
        user,
        device_info=payload.get("dev"),
        ip_address=ip_address,
        token_scope=token_scope,
    )


def admin_reset_user_mfa(
    db: Session,
    target_user_id: UUID,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> UserOut:
    """Super Admin MFA reset: clears secret/recovery codes and revokes all active sessions."""
    user = db.get(User, target_user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    roles, _, _ = load_user_roles_and_permissions(db, user.id)
    now = datetime.now(timezone.utc)
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_pending_secret_encrypted = None
    user.mfa_recovery_codes_hashes = None
    user.mfa_verified_at = None
    user.mfa_required = bool(roles.intersection(PRIVILEGED_MFA_ROLES))
    revoked_sessions = list(
        db.scalars(
            select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
        ).all()
    )
    for sess in revoked_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        tok.revoked_at = now
    record_audit_log(
        db,
        action="user.mfa_reset_by_admin",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"revoked_sessions": len(revoked_sessions), "mfa_still_required": user.mfa_required},
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)
    db.refresh(user)
    return build_user_out(db, user)


def login_user(db: Session, data: LoginRequest, ip_address: Optional[str] = None) -> TokenResponse:
    ident = data.identifier.strip()
    digits = "".join(ch for ch in ident if ch.isdigit())
    phone_candidates = {ident}
    if len(digits) == 10:
        phone_candidates.add(digits)
        phone_candidates.add(f"+91{digits}")
        phone_candidates.add(f"91{digits}")
    elif len(digits) == 12 and digits.startswith("91"):
        phone_candidates.add(f"+{digits}")
        phone_candidates.add(digits[-10:])
    user = db.scalar(
        select(User).where(or_(User.email == ident.lower(), User.phone.in_(phone_candidates)))
    )
    pw_ok = bool(
        user
        and user.password_hash
        and (
            verify_password(data.password, user.password_hash)
            or (data.password != data.password.strip() and verify_password(data.password.strip(), user.password_hash))
        )
    )
    if not user or not pw_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")

    roles, _, _ = load_user_roles_and_permissions(db, user.id)
    _enforce_portal_access(db, user, roles, data.portal, ip_address)
    if ROLE_COLLEGE_OWNER in roles:
        if roles != {ROLE_COLLEGE_OWNER}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="College Owner accounts cannot hold operational roles.",
            )
        if _should_require_mfa(user, roles):
            return _issue_mfa_challenge_response(
                db,
                user,
                roles,
                portal=data.portal or "admin",
                token_scope=OWNER_TOKEN_SCOPE,
                device_info=data.device_info,
                ip_address=ip_address,
            )
        record_audit_log(
            db,
            action="owner.login",
            entity_type="user",
            entity_id=str(user.id),
            actor_user_id=user.id,
            actor_role=ROLE_COLLEGE_OWNER,
            ip_address=ip_address,
        )
        return _issue_session_tokens(
            db,
            user,
            device_info=data.device_info,
            ip_address=ip_address,
            token_scope=OWNER_TOKEN_SCOPE,
        )

    if _should_require_mfa(user, roles):
        return _issue_mfa_challenge_response(
            db,
            user,
            roles,
            portal=data.portal,
            token_scope=None,
            device_info=data.device_info,
            ip_address=ip_address,
        )

    record_audit_log(
        db,
        action="user.login",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        actor_role=user.user_kind,
        ip_address=ip_address,
    )
    return _issue_session_tokens(db, user, device_info=data.device_info, ip_address=ip_address)


def login_college_owner(db: Session, data: LoginRequest, ip_address: Optional[str] = None) -> TokenResponse:
    """Dedicated authentication flow strictly for authorized COLLEGE_OWNER accounts."""
    ident = data.identifier.strip()
    digits = "".join(ch for ch in ident if ch.isdigit())
    phone_candidates = {ident}
    if len(digits) == 10:
        phone_candidates.add(digits)
        phone_candidates.add(f"+91{digits}")
        phone_candidates.add(f"91{digits}")
    elif len(digits) == 12 and digits.startswith("91"):
        phone_candidates.add(f"+{digits}")
        phone_candidates.add(digits[-10:])
    user = db.scalar(
        select(User).where(or_(User.email == ident.lower(), User.phone.in_(phone_candidates)))
    )
    pw_ok = bool(
        user
        and user.password_hash
        and (
            verify_password(data.password, user.password_hash)
            or (data.password != data.password.strip() and verify_password(data.password.strip(), user.password_hash))
        )
    )
    if not user or not pw_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is deactivated")

    roles, _, _ = load_user_roles_and_permissions(db, user.id)
    if roles != {ROLE_COLLEGE_OWNER}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This login is restricted to authorized College Owner accounts.",
        )

    if _should_require_mfa(user, roles):
        return _issue_mfa_challenge_response(
            db,
            user,
            roles,
            portal=data.portal or "owner",
            token_scope=OWNER_TOKEN_SCOPE,
            device_info=data.device_info,
            ip_address=ip_address,
        )

    record_audit_log(
        db,
        action="owner.login",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        actor_role=ROLE_COLLEGE_OWNER,
        ip_address=ip_address,
    )
    return _issue_session_tokens(
        db,
        user,
        device_info=data.device_info,
        ip_address=ip_address,
        token_scope=OWNER_TOKEN_SCOPE,
    )


def refresh_user_session(
    db: Session,
    raw_refresh_token: str,
    ip_address: Optional[str] = None,
    *,
    require_owner_only: bool = False,
) -> TokenResponse:
    try:
        payload = decode_token(raw_refresh_token)
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token") from exc

    if payload.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token type")

    token_hash = sha256_hex(raw_refresh_token)
    token_rec = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash).with_for_update())
    if not token_rec:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token not recognized")

    now = datetime.now(timezone.utc)
    if token_rec.revoked_at is not None:
        # Refresh token reuse detected -> revoke entire session family & invalidate cache immediately
        session_rec = db.get(SessionRecord, token_rec.session_id)
        if session_rec and session_rec.revoked_at is None:
            session_rec.revoked_at = now
        for sibling in db.scalars(
            select(RefreshToken).where(
                RefreshToken.session_id == token_rec.session_id,
                RefreshToken.revoked_at.is_(None),
            )
        ).all():
            sibling.revoked_at = now
        record_audit_log(
            db,
            action="user.refresh_token_reuse_detected",
            entity_type="session",
            entity_id=str(token_rec.session_id),
            actor_user_id=token_rec.user_id,
            ip_address=ip_address,
        )
        db.commit()
        from app.core.cache import invalidate_auth_session

        invalidate_auth_session(token_rec.session_id)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token reuse detected; session revoked")

    if (_as_utc(token_rec.expires_at) or now) <= now:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Refresh token expired")

    session_rec = db.get(SessionRecord, token_rec.session_id)
    user = db.get(User, token_rec.user_id)
    if not session_rec or session_rec.revoked_at is not None or not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session invalid")

    incoming_scope = payload.get("scope") if isinstance(payload.get("scope"), str) else None
    roles, perms, assigned_cid = load_user_roles_and_permissions(db, user.id)
    if ROLE_COLLEGE_OWNER in roles:
        if roles != {ROLE_COLLEGE_OWNER} or incoming_scope != OWNER_TOKEN_SCOPE:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Owner session invalid")
        next_scope: Optional[str] = OWNER_TOKEN_SCOPE
    elif incoming_scope == OWNER_TOKEN_SCOPE:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Owner session no longer valid")
    else:
        if require_owner_only:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="College Owner credentials required")
        next_scope = None

    new_refresh_jwt, new_jti, new_exp = create_refresh_token(
        subject=str(user.id),
        session_id=str(session_rec.id),
        token_scope=next_scope,
    )
    token_rec.revoked_at = now
    token_rec.replaced_by_jti = new_jti
    db.add(
        RefreshToken(
            session_id=session_rec.id,
            user_id=user.id,
            jti=new_jti,
            token_hash=sha256_hex(new_refresh_jwt),
            expires_at=new_exp,
        )
    )
    access_token = create_access_token(
        subject=str(user.id),
        session_id=str(session_rec.id),
        roles=sorted(roles),
        permissions=sorted(perms),
        token_scope=next_scope,
    )
    db.commit()
    return TokenResponse(
        access_token=access_token,
        refresh_token=new_refresh_jwt,
        expires_in_seconds=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=build_user_out(db, user, preloaded_rbac=(roles, perms, assigned_cid)),
    )


def logout_session(db: Session, session_id: UUID, user_id: UUID, ip_address: Optional[str] = None) -> None:
    now = datetime.now(timezone.utc)
    session_rec = db.get(SessionRecord, session_id)
    if session_rec and session_rec.revoked_at is None:
        session_rec.revoked_at = now
    tokens = db.scalars(
        select(RefreshToken).where(RefreshToken.session_id == session_id, RefreshToken.revoked_at.is_(None))
    ).all()
    for t in tokens:
        t.revoked_at = now
    record_audit_log(
        db,
        action="user.logout",
        entity_type="session",
        entity_id=str(session_id),
        actor_user_id=user_id,
        ip_address=ip_address,
    )
    db.commit()
    from app.core.cache import invalidate_auth_session

    invalidate_auth_session(session_id)


_EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _find_user_by_identifier(db: Session, target: str) -> Optional[User]:
    ident = target.strip()
    if "@" in ident:
        return db.scalar(select(User).where(User.email == ident.lower()))
    digits = "".join(ch for ch in ident if ch.isdigit())
    candidates = {ident}
    if len(digits) == 10:
        candidates.update({digits, f"+91{digits}", f"91{digits}"})
    elif len(digits) == 12 and digits.startswith("91"):
        candidates.update({f"+{digits}", digits, digits[-10:]})
    elif digits:
        candidates.update({digits, f"+{digits}"})
    return db.scalar(select(User).where(User.phone.in_(candidates)))


def request_password_reset(
    db: Session,
    data: PasswordResetRequest,
    *,
    ip_address: Optional[str] = None,
) -> PasswordResetRequestResponse:
    """
    Issue a cryptographically secure, single-use non-OTP password reset link via email.
    Always returns a non-enumerating response and never exposes the raw token in API responses or logs.
    """
    expiry_minutes = max(5, int(settings.PASSWORD_RESET_TOKEN_EXPIRY_MINUTES or 30))
    provider = resolve_email_provider()
    now = datetime.now(timezone.utc)
    user = _find_user_by_identifier(db, data.identifier)

    if user and user.is_active and user.email and provider:
        # Invalidate any prior unused tokens for this user
        for prev in db.scalars(
            select(PasswordResetToken).where(
                PasswordResetToken.user_id == user.id,
                PasswordResetToken.used_at.is_(None),
                PasswordResetToken.invalidated_at.is_(None),
            )
        ).all():
            prev.invalidated_at = now

        raw_token, token_hash = generate_password_reset_token()
        reset_url = f"{settings.public_frontend_url}/reset-password?token={raw_token}"
        delivered, detail = send_password_reset_email(user.email, reset_url, expiry_minutes)
        if delivered:
            db.add(
                PasswordResetToken(
                    user_id=user.id,
                    token_hash=token_hash,
                    ip_address=ip_address,
                    expires_at=now + timedelta(minutes=expiry_minutes),
                )
            )
            record_audit_log(
                db,
                action="user.password_reset_requested",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
                ip_address=ip_address,
                details={"provider": provider},
            )
            db.commit()
        else:
            record_audit_log(
                db,
                action="user.password_reset_delivery_failed",
                entity_type="user",
                entity_id=str(user.id),
                actor_user_id=user.id,
                ip_address=ip_address,
                details={"reason": detail},
            )
            db.commit()

    return PasswordResetRequestResponse(
        message=(
            "If an active account with a registered email matches this identifier, "
            "a single-use password reset link has been sent."
            if provider
            else "Email delivery is not configured on this server. Contact a campus administrator for password recovery."
        ),
        email_delivery_configured=bool(provider),
        expires_in_minutes=expiry_minutes,
    )


def change_user_password(
    db: Session,
    user: User,
    current_session_id: UUID,
    data: ChangePasswordRequest,
    ip_address: Optional[str] = None,
) -> None:
    if not user.password_hash or not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if data.new_password == data.current_password:
        raise HTTPException(status_code=400, detail="New password must differ from current password")
    user.password_hash = hash_password(data.new_password)
    now = datetime.now(timezone.utc)
    user.must_change_password = False
    user.password_changed_at = now
    other_sessions = db.scalars(
        select(SessionRecord).where(
            SessionRecord.user_id == user.id,
            SessionRecord.id != current_session_id,
            SessionRecord.revoked_at.is_(None),
        )
    ).all()
    for sess in other_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(
            RefreshToken.user_id == user.id,
            RefreshToken.session_id != current_session_id,
            RefreshToken.revoked_at.is_(None),
        )
    ).all():
        tok.revoked_at = now
    record_audit_log(
        db,
        action="user.password_changed",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        ip_address=ip_address,
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in other_sessions:
        invalidate_auth_session(sess.id)


def confirm_password_reset(db: Session, data: PasswordResetConfirmRequest, ip_address: Optional[str] = None) -> None:
    now = datetime.now(timezone.utc)
    token_hash = hash_password_reset_token(data.token)
    rec = db.scalar(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == token_hash)
        .with_for_update()
    )
    if not rec or rec.used_at is not None or rec.invalidated_at is not None:
        raise HTTPException(status_code=400, detail="Invalid or already-used password reset token")
    exp_at = _as_utc(rec.expires_at)
    if exp_at is not None and exp_at <= now:
        rec.invalidated_at = now
        db.commit()
        raise HTTPException(status_code=400, detail="Password reset token has expired")

    user = db.get(User, rec.user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=403, detail="Account is unavailable or deactivated")

    rec.used_at = now
    user.password_hash = hash_password(data.new_password)
    user.must_change_password = False
    user.password_changed_at = now
    user.locked_until = None
    user.failed_login_attempts = 0
    revoked_sessions = db.scalars(
        select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
    ).all()
    for sess in revoked_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        tok.revoked_at = now
    record_audit_log(
        db,
        action="user.password_reset",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=user.id,
        ip_address=ip_address,
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)


def create_college_owner_user(
    db: Session,
    data: OwnerCreateRequest,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> UserOut:
    """Create a dedicated read-only COLLEGE_OWNER account (Super Admin / College Admin only)."""
    clean_phone = data.phone.strip() if data.phone and data.phone.strip() else None
    conditions = [User.email == data.email.lower()]
    if clean_phone:
        conditions.append(User.phone == clean_phone)
    existing = db.scalar(select(User).where(or_(*conditions)))
    if existing:
        raise HTTPException(status_code=409, detail="User with this email or phone already exists")

    owner_role = _ensure_college_owner_role(db)
    user = User(
        email=data.email.lower(),
        phone=clean_phone,
        full_name=data.full_name.strip(),
        password_hash=hash_password(data.password),
        user_kind="owner",
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=owner_role.id, canteen_id=None))

    record_audit_log(
        db,
        action="owner.created",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"email": user.email, "role": ROLE_COLLEGE_OWNER},
    )
    db.commit()
    db.refresh(user)
    return build_user_out(db, user)


def create_staff_user(
    db: Session,
    data: StaffCreateRequest,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> UserOut:
    for r in data.role_names:
        if r not in ALL_ROLES:
            raise HTTPException(status_code=400, detail=f"Invalid role: {r}")
    if ROLE_COLLEGE_OWNER in data.role_names and len(set(data.role_names)) > 1:
        raise HTTPException(
            status_code=400,
            detail="COLLEGE_OWNER role must be assigned exclusively and cannot be combined with other roles",
        )

    existing = db.scalar(
        select(User).where(
            or_(User.email == data.email.lower(), User.phone == (data.phone.strip() if data.phone else "__none__"))
        )
    )
    if existing:
        raise HTTPException(status_code=409, detail="User with email or phone already exists")

    existing_emp = db.scalar(select(StaffProfile).where(StaffProfile.employee_code == data.employee_code))
    if existing_emp:
        raise HTTPException(status_code=409, detail="Employee code already exists")

    if ROLE_COLLEGE_OWNER in data.role_names:
        user_kind = "owner"
        _ensure_college_owner_role(db)
    elif any(r in {"super_admin", "college_admin"} for r in data.role_names):
        user_kind = "admin"
    else:
        user_kind = "staff"
    user = User(
        email=data.email.lower(),
        phone=data.phone.strip() if data.phone else None,
        full_name=data.full_name.strip(),
        password_hash=hash_password(data.password),
        user_kind=user_kind,
        is_active=True,
        is_verified=True,
    )
    db.add(user)
    db.flush()

    if user_kind != "owner":
        db.add(
            StaffProfile(
                user_id=user.id,
                employee_code=data.employee_code,
                designation=data.designation,
                assigned_canteen_id=data.assigned_canteen_id,
                assigned_counter_id=data.assigned_counter_id,
                assigned_kitchen_id=data.assigned_kitchen_id,
            )
        )
    for role_name in data.role_names:
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role:
            canteen_scope = None if role_name == ROLE_COLLEGE_OWNER else data.assigned_canteen_id
            db.add(UserRole(user_id=user.id, role_id=role.id, canteen_id=canteen_scope))

    record_audit_log(
        db,
        action="staff.created",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"roles": data.role_names, "employee_code": data.employee_code},
    )
    db.commit()
    db.refresh(user)
    return build_user_out(db, user)


def assign_user_roles(
    db: Session,
    target_user_id: UUID,
    data: UserRoleAssignRequest,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> UserOut:
    user = db.get(User, target_user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    for r in data.role_names:
        if r not in ALL_ROLES:
            raise HTTPException(status_code=400, detail=f"Invalid role: {r}")
    if ROLE_COLLEGE_OWNER in data.role_names and len(set(data.role_names)) > 1:
        raise HTTPException(
            status_code=400,
            detail="COLLEGE_OWNER role must be assigned exclusively and cannot be combined with other roles",
        )

    prev_roles, _, _ = load_user_roles_and_permissions(db, user.id)
    switching_owner_boundary = (ROLE_COLLEGE_OWNER in prev_roles) != (ROLE_COLLEGE_OWNER in data.role_names)
    if ROLE_COLLEGE_OWNER in data.role_names:
        _ensure_college_owner_role(db)
        user.user_kind = "owner"
    elif ROLE_COLLEGE_OWNER in prev_roles:
        user.user_kind = "admin" if any(r in {"super_admin", "college_admin"} for r in data.role_names) else (
            "customer" if set(data.role_names) == {ROLE_CUSTOMER} else "staff"
        )

    existing_links = db.scalars(select(UserRole).where(UserRole.user_id == user.id)).all()
    for link in existing_links:
        db.delete(link)
    db.flush()

    for role_name in data.role_names:
        role = db.scalar(select(Role).where(Role.name == role_name))
        if role:
            canteen_scope = None if role_name == ROLE_COLLEGE_OWNER else data.canteen_id
            db.add(UserRole(user_id=user.id, role_id=role.id, canteen_id=canteen_scope))

    revoked_sessions: list[SessionRecord] = []
    if data.is_active is not None:
        user.is_active = data.is_active
    if (data.is_active is False) or switching_owner_boundary:
        now = datetime.now(timezone.utc)
        revoked_sessions = list(
            db.scalars(
                select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
            ).all()
        )
        for sess in revoked_sessions:
            sess.revoked_at = now
        for tok in db.scalars(
            select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        ).all():
            tok.revoked_at = now

    staff_prof = db.scalar(select(StaffProfile).where(StaffProfile.user_id == user.id))
    if staff_prof and data.canteen_id is not None:
        staff_prof.assigned_canteen_id = data.canteen_id

    record_audit_log(
        db,
        action="user.roles_updated",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"roles": data.role_names, "canteen_id": str(data.canteen_id) if data.canteen_id else None},
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)
    db.refresh(user)
    return build_user_out(db, user)


def admin_update_user_email(
    db: Session,
    target_user_id: UUID,
    new_email: str,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> UserOut:
    """Super Admin email update with normalization, collision check, and audit log."""
    user = db.get(User, target_user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    clean_email = new_email.strip().lower()
    if not clean_email or "@" not in clean_email:
        raise HTTPException(status_code=400, detail="Valid email address required")
    dup = db.scalar(select(User).where(User.email == clean_email, User.id != user.id))
    if dup:
        raise HTTPException(status_code=409, detail="Another account already uses this email address")
    prev_email = user.email
    user.email = clean_email
    now = datetime.now(timezone.utc)
    revoked_sessions = list(
        db.scalars(
            select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
        ).all()
    )
    for sess in revoked_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        tok.revoked_at = now
    record_audit_log(
        db,
        action="user.email_updated",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"previous_email": prev_email, "new_email": clean_email},
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)
    db.refresh(user)
    return build_user_out(db, user)


def admin_reset_user_password(
    db: Session,
    target_user_id: UUID,
    new_password: str,
    must_change_password: bool,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> UserOut:
    """Super Admin password reset: Argon2id hash, full session revocation, zero plaintext logs."""
    user = db.get(User, target_user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(new_password)
    user.must_change_password = bool(must_change_password)
    user.password_changed_at = now
    user.failed_login_attempts = 0
    user.locked_until = None
    revoked_sessions = list(
        db.scalars(
            select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
        ).all()
    )
    for sess in revoked_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        tok.revoked_at = now
    record_audit_log(
        db,
        action="user.admin_password_reset",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"must_change_password": bool(must_change_password), "revoked_sessions": len(revoked_sessions)},
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)
    db.refresh(user)
    return build_user_out(db, user)


def admin_revoke_all_user_sessions(
    db: Session,
    target_user_id: UUID,
    actor_user_id: UUID,
    ip_address: Optional[str] = None,
) -> int:
    user = db.get(User, target_user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    now = datetime.now(timezone.utc)
    revoked_sessions = list(
        db.scalars(
            select(SessionRecord).where(SessionRecord.user_id == user.id, SessionRecord.revoked_at.is_(None))
        ).all()
    )
    for sess in revoked_sessions:
        sess.revoked_at = now
    for tok in db.scalars(
        select(RefreshToken).where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
    ).all():
        tok.revoked_at = now
    record_audit_log(
        db,
        action="user.sessions_revoked_by_admin",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=actor_user_id,
        ip_address=ip_address,
        details={"revoked_sessions": len(revoked_sessions)},
    )
    db.commit()
    from app.core.cache import invalidate_auth_session, invalidate_auth_user

    invalidate_auth_user(user.id)
    for sess in revoked_sessions:
        invalidate_auth_session(sess.id)
    return len(revoked_sessions)
