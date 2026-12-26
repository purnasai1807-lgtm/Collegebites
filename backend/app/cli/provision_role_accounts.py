"""One-time secure provisioning CLI for role-wise accounts.

Reads account definitions strictly from stdin or an environment variable (`ROLE_ACCOUNTS_JSON`)
so that NO plaintext credentials are ever committed to Git or logged to stdout.

Usage:
    # Pipe JSON array on stdin:
    # [{"role": "super_admin", "email": "...", "password": "...", "full_name": "Super Admin"}]
    python -m app.cli.provision_role_accounts [--db-url postgresql+psycopg2://...] [--no-force-change]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import create_engine, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.permissions import ROLE_COLLEGE_OWNER, ROLE_SUPER_ADMIN
from app.core.security import hash_password
from app.models.auth import RefreshToken, Role, SessionRecord, StaffProfile, User, UserRole
from app.models.college import Canteen
from app.services.audit_service import record_audit_log

ROLE_META: dict[str, tuple[str, str, str]] = {
    "COLLEGE_OWNER": ("owner", "College Owner", "College Owner"),
    "super_admin": ("admin", "Super Admin", "Super Administrator"),
    "college_admin": ("admin", "Canteen Admin", "College Canteen Admin"),
    "canteen_manager": ("staff", "Main Canteen Manager", "Canteen Manager"),
    "cashier": ("staff", "Counter Cashier", "Counter Cashier"),
    "kitchen_staff": ("staff", "Head Chef", "Kitchen Staff"),
    "pickup_staff": ("staff", "Pickup Counter Staff", "Pickup Staff"),
    "inventory_manager": ("staff", "Inventory Lead", "Inventory Manager"),
    "food_safety_inspector": ("staff", "Food Safety Inspector", "Food Safety Inspector"),
}


def provision_accounts(
    db: Session,
    entries: list[dict[str, Any]],
    *,
    force_password_change: bool = True,
) -> list[dict[str, str]]:
    """Atomically update existing role accounts (preserving IDs & relations) or create if missing."""
    now = datetime.now(timezone.utc)
    default_canteen = db.scalar(select(Canteen).where(Canteen.slug == "main-canteen"))
    if not default_canteen:
        default_canteen = db.scalar(select(Canteen).order_by(Canteen.created_at.asc()))
    results: list[dict[str, str]] = []

    for item in entries:
        role_name = str(item["role"]).strip()
        email = str(item["email"]).strip().lower()
        password = str(item["password"])
        if not role_name or not email or not password:
            raise ValueError(f"Invalid account entry for role={role_name!r}")
        if role_name not in ROLE_META:
            raise ValueError(f"Unsupported role: {role_name}")

        user_kind, default_name, designation = ROLE_META[role_name]
        role = db.scalar(select(Role).where(Role.name == role_name))
        if not role:
            raise RuntimeError(f"Role '{role_name}' does not exist in database.")

        # Prefer matching existing account holding this role to preserve user.id and FK references.
        existing = db.scalar(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .where(UserRole.role_id == role.id)
            .order_by(User.created_at.asc())
        )
        if not existing:
            existing = db.scalar(select(User).where(User.email == email))

        collision = db.scalar(
            select(User).where(User.email == email, User.id != (existing.id if existing else None))
        )
        if collision:
            raise RuntimeError(f"Email collision for role '{role_name}': '{email}' belongs to another user ({collision.id}).")

        if existing:
            prev_email = existing.email
            existing.email = email
            existing.password_hash = hash_password(password)
            existing.is_active = True
            existing.is_verified = True
            existing.failed_login_attempts = 0
            existing.locked_until = None
            existing.must_change_password = bool(force_password_change)
            existing.password_changed_at = now

            # Revoke all prior active sessions so old credentials immediately stop working
            for sess in db.scalars(
                select(SessionRecord).where(SessionRecord.user_id == existing.id, SessionRecord.revoked_at.is_(None))
            ).all():
                sess.revoked_at = now
            for tok in db.scalars(
                select(RefreshToken).where(RefreshToken.user_id == existing.id, RefreshToken.revoked_at.is_(None))
            ).all():
                tok.revoked_at = now

            has_link = db.scalar(
                select(UserRole).where(UserRole.user_id == existing.id, UserRole.role_id == role.id)
            )
            if not has_link:
                canteen_scope = (
                    None
                    if role_name in (ROLE_COLLEGE_OWNER, ROLE_SUPER_ADMIN, "college_admin", "food_safety_inspector")
                    else (default_canteen.id if default_canteen else None)
                )
                db.add(UserRole(user_id=existing.id, role_id=role.id, canteen_id=canteen_scope))

            record_audit_log(
                db,
                action="user.role_credentials_provisioned",
                entity_type="user",
                entity_id=str(existing.id),
                actor_role="provisioning_cli",
                details={
                    "role": role_name,
                    "previous_email": prev_email,
                    "email": email,
                    "must_change_password": bool(force_password_change),
                    "mode": "updated",
                },
            )
            results.append({"role": role_name, "email": email, "user_id": str(existing.id), "action": "UPDATED"})
        else:
            user = User(
                email=email,
                full_name=str(item.get("full_name") or default_name).strip(),
                password_hash=hash_password(password),
                user_kind=user_kind,
                is_active=True,
                is_verified=True,
                must_change_password=bool(force_password_change),
                password_changed_at=now,
            )
            db.add(user)
            db.flush()
            canteen_scope = (
                None
                if role_name in (ROLE_COLLEGE_OWNER, ROLE_SUPER_ADMIN, "college_admin", "food_safety_inspector")
                else (default_canteen.id if default_canteen else None)
            )
            db.add(UserRole(user_id=user.id, role_id=role.id, canteen_id=canteen_scope))
            if user_kind != "owner":
                db.add(
                    StaffProfile(
                        user_id=user.id,
                        employee_code=f"EMP-{role_name[:6].upper()}-{str(user.id)[:4].upper()}",
                        designation=designation,
                        assigned_canteen_id=canteen_scope,
                    )
                )
            record_audit_log(
                db,
                action="user.role_credentials_provisioned",
                entity_type="user",
                entity_id=str(user.id),
                actor_role="provisioning_cli",
                details={
                    "role": role_name,
                    "email": email,
                    "must_change_password": bool(force_password_change),
                    "mode": "created",
                },
            )
            results.append({"role": role_name, "email": email, "user_id": str(user.id), "action": "CREATED"})

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision role accounts securely without hardcoded passwords.")
    parser.add_argument("--db-url", default="", help="Override SQLAlchemy database URL.")
    parser.add_argument("--no-force-change", action="store_true", help="Do not set must_change_password=true.")
    args = parser.parse_args()

    raw_json = os.environ.get("ROLE_ACCOUNTS_JSON", "").strip()
    if not raw_json:
        raw_json = sys.stdin.read().strip()
    if not raw_json:
        print("ERROR: Provide account JSON via ROLE_ACCOUNTS_JSON env var or stdin.", file=sys.stderr)
        return 1

    entries = json.loads(raw_json)
    if not isinstance(entries, list) or not entries:
        print("ERROR: Account payload must be a non-empty JSON array.", file=sys.stderr)
        return 1

    db_url = (args.db_url or os.environ.get("DATABASE_URL_UNPOOLED") or settings.DATABASE_URL).strip()
    eng = create_engine(db_url, pool_pre_ping=True)
    SessionCls = sessionmaker(bind=eng, autocommit=False, autoflush=False, expire_on_commit=False)

    with SessionCls() as db:
        try:
            summary = provision_accounts(db, entries, force_password_change=not args.no_force_change)
            db.commit()
        except Exception:
            db.rollback()
            raise

    print(json.dumps({"provisioned": summary}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
