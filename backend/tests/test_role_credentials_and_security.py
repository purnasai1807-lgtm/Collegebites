"""Automated authentication, RBAC, provisioning, and first-login password security tests for all 9 roles.

Uses synthetic test-only passwords — real production credentials are NEVER committed to Git.
"""

from __future__ import annotations

from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.cli.provision_role_accounts import provision_accounts
from app.models.auth import Role, SessionRecord, User, UserRole
from app.models.system import AuditLog

SYNTHETIC_ROLE_ACCOUNTS = [
    ("COLLEGE_OWNER", "owner-test@example.org", "Own#9001", "/api/owner/analytics/overview", "/api/v1/admin/users"),
    ("super_admin", "super-test@example.org", "Sup#9002", "/api/v1/admin/health", None),
    ("college_admin", "cadmin-test@example.org", "Cad#9003", "/api/v1/admin/users", None),
    ("canteen_manager", "mgr-test@example.org", "Mgr#9004", "/api/v1/admin/users", "/api/v1/admin/audit-logs"),
    ("cashier", "cash-test@example.org", "1234@", "/api/v1/payments", "/api/v1/admin/users"),
    ("kitchen_staff", "kit-test@example.org", "5678@", "/api/v1/auth/me", "/api/v1/admin/users"),
    ("pickup_staff", "pick-test@example.org", "9012@", "/api/v1/auth/me", "/api/v1/admin/users"),
    ("inventory_manager", "inv-test@example.org", "Inv#9008", "/api/v1/auth/me", "/api/v1/admin/users"),
    ("food_safety_inspector", "fsi-test@example.org", "Fsi#9009", "/api/v1/food-safety/dashboard", "/api/v1/admin/users"),
]


def test_provision_preserves_ids_argon2_hashes_and_all_9_roles_authenticate(client: TestClient, clean_db_and_seed):
    # Capture original seeded user IDs per role
    original_ids: dict[str, UUID] = {}
    for role_name, *_ in SYNTHETIC_ROLE_ACCOUNTS:
        role = clean_db_and_seed.scalar(select(Role).where(Role.name == role_name))
        assert role is not None
        ur = clean_db_and_seed.scalar(select(UserRole).where(UserRole.role_id == role.id))
        assert ur is not None
        original_ids[role_name] = ur.user_id

    payload = [
        {"role": r, "email": email, "password": pw}
        for r, email, pw, *_ in SYNTHETIC_ROLE_ACCOUNTS
    ]
    res = provision_accounts(clean_db_and_seed, payload, force_password_change=True)
    clean_db_and_seed.commit()
    assert len(res) == 9
    assert all(row["action"] == "UPDATED" for row in res)

    # Confirm original IDs preserved, Argon2id hashes stored (no plaintext), must_change_password set
    for role_name, email, pw, *_ in SYNTHETIC_ROLE_ACCOUNTS:
        u = clean_db_and_seed.get(User, original_ids[role_name])
        assert u is not None
        assert u.email == email
        assert u.password_hash is not None
        assert u.password_hash.startswith("$argon2")
        assert pw not in u.password_hash
        assert u.must_change_password is True

    # Verify unrelated student account remains untouched
    student = clean_db_and_seed.scalar(select(User).where(User.email == "student@collegebites.edu"))
    assert student is not None

    # Test login, wrong password, wrong email, RBAC, allowed route, blocked route, and logout for every role
    for role_name, email, pw, allowed_path, blocked_path in SYNTHETIC_ROLE_ACCOUNTS:
        # Wrong email fails
        assert client.post("/api/v1/auth/login", json={"identifier": "nobody@example.org", "password": pw}).status_code == 401
        # Wrong password fails
        assert client.post("/api/v1/auth/login", json={"identifier": email, "password": "wrong-password"}).status_code == 401

        login_url = "/api/owner/auth/login" if role_name == "COLLEGE_OWNER" else "/api/v1/auth/login"
        resp = client.post(login_url, json={"identifier": email, "password": pw})
        assert resp.status_code == 200, f"{role_name} login failed: {resp.text}"
        data = resp.json()
        assert data["user"]["email"] == email
        assert role_name in data["user"]["roles"]
        assert data["user"]["must_change_password"] is True
        assert "password_hash" not in data["user"]
        headers = {"Authorization": f"Bearer {data['access_token']}"}

        # Allowed endpoint succeeds
        target_path = allowed_path
        if allowed_path == "/api/v1/food-safety/dashboard":
            canteen_id = client.get("/api/v1/canteens").json()[0]["id"]
            target_path = f"{allowed_path}?canteen_id={canteen_id}"
        ok_resp = client.get(target_path, headers=headers)
        assert ok_resp.status_code == 200, f"{role_name} denied on {target_path}: {ok_resp.status_code} {ok_resp.text}"

        # Blocked endpoint returns 403
        if blocked_path:
            blk_resp = client.get(blocked_path, headers=headers)
            assert blk_resp.status_code == 403, f"{role_name} unexpectedly allowed on {blocked_path}: {blk_resp.status_code}"

        # Logout revokes session
        logout_url = "/api/owner/auth/logout" if role_name == "COLLEGE_OWNER" else "/api/v1/auth/logout"
        assert client.post(logout_url, headers=headers).status_code == 200
        assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_first_login_password_change_owner_and_super_admin_user_mgmt(client: TestClient, clean_db_and_seed):
    payload = [
        {"role": "COLLEGE_OWNER", "email": "owner2@example.org", "password": "OldOwner@1"},
        {"role": "super_admin", "email": "super2@example.org", "password": "OldSuper@1"},
        {"role": "cashier", "email": "cash2@example.org", "password": "1234@"},
        {"role": "college_admin", "email": "cad2@example.org", "password": "OldAdmin@1"},
    ]
    provision_accounts(clean_db_and_seed, payload, force_password_change=True)
    clean_db_and_seed.commit()

    # 1. College Owner can change password on first login (and must_change_password clears!)
    o_login1 = client.post("/api/owner/auth/login", json={"identifier": "owner2@example.org", "password": "OldOwner@1"}).json()
    o_login2 = client.post("/api/owner/auth/login", json={"identifier": "owner2@example.org", "password": "OldOwner@1"}).json()
    o_hdr1 = {"Authorization": f"Bearer {o_login1['access_token']}"}
    o_hdr2 = {"Authorization": f"Bearer {o_login2['access_token']}"}

    chg = client.post(
        "/api/v1/auth/change-password",
        headers=o_hdr1,
        json={"current_password": "OldOwner@1", "new_password": "NewOwner@2026"},
    )
    assert chg.status_code == 200, chg.text
    # Other session invalidated
    assert client.get("/api/owner/auth/me", headers=o_hdr2).status_code == 401
    # Current session shows must_change_password=False
    me = client.get("/api/owner/auth/me", headers=o_hdr1).json()
    assert me["must_change_password"] is False
    # Old password rejected, new password accepted
    assert client.post("/api/owner/auth/login", json={"identifier": "owner2@example.org", "password": "OldOwner@1"}).status_code == 401
    assert client.post("/api/owner/auth/login", json={"identifier": "owner2@example.org", "password": "NewOwner@2026"}).status_code == 200

    # 2. Super Admin user management APIs work and block non-super-admin roles
    s_login = client.post("/api/v1/auth/login", json={"identifier": "super2@example.org", "password": "OldSuper@1"}).json()
    s_hdr = {"Authorization": f"Bearer {s_login['access_token']}"}
    ca_login = client.post("/api/v1/auth/login", json={"identifier": "cad2@example.org", "password": "OldAdmin@1"}).json()
    ca_hdr = {"Authorization": f"Bearer {ca_login['access_token']}"}

    cash_user = clean_db_and_seed.scalar(select(User).where(User.email == "cash2@example.org"))
    assert cash_user is not None

    # Non-super-admin cannot invoke super-admin-only reset/email/activity/session-revoke
    assert client.patch(f"/api/v1/admin/users/{cash_user.id}/email", headers=ca_hdr, json={"email": "x@example.org"}).status_code == 403
    assert client.post(f"/api/v1/admin/users/{cash_user.id}/reset-password", headers=ca_hdr, json={"new_password": "ResetPass@1"}).status_code == 403

    # Super Admin updates email, resets password, checks activity, revokes sessions, disables account
    upd_email = client.patch(f"/api/v1/admin/users/{cash_user.id}/email", headers=s_hdr, json={"email": "cashier-new@example.org"})
    assert upd_email.status_code == 200 and upd_email.json()["email"] == "cashier-new@example.org"

    rst = client.post(
        f"/api/v1/admin/users/{cash_user.id}/reset-password",
        headers=s_hdr,
        json={"new_password": "NewCashier@2026", "must_change_password": True},
    )
    assert rst.status_code == 200
    assert rst.json()["must_change_password"] is True

    # Ensure audit logs never store plaintext passwords
    audits = clean_db_and_seed.scalars(select(AuditLog).where(AuditLog.entity_id == str(cash_user.id))).all()
    assert all("NewCashier@2026" not in str(a.details) for a in audits)

    # New password works; activity recorded
    c_tok = client.post("/api/v1/auth/login", json={"identifier": "cashier-new@example.org", "password": "NewCashier@2026"}).json()
    act = client.get(f"/api/v1/admin/users/{cash_user.id}/login-activity", headers=s_hdr)
    assert act.status_code == 200 and len(act.json()) >= 1

    # Revoke all sessions invalidates cashier token
    rev = client.post(f"/api/v1/admin/users/{cash_user.id}/sessions/revoke-all", headers=s_hdr)
    assert rev.status_code == 200 and rev.json()["revoked_sessions"] >= 1
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {c_tok['access_token']}"}).status_code == 401

    # Deactivated account cannot log in
    assert client.patch(f"/api/v1/admin/users/{cash_user.id}/status", headers=s_hdr, json={"is_active": False}).status_code == 200
    assert client.post("/api/v1/auth/login", json={"identifier": "cashier-new@example.org", "password": "NewCashier@2026"}).status_code == 403
