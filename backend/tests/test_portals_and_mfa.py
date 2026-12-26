"""Automated tests for public student vs private staff/admin portals and privileged TOTP MFA."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.config import settings
from app.core.mfa import current_totp_code
from app.models.auth import User
from tests.conftest import login_as


def test_public_student_registration_never_creates_privileged_role_and_portal_isolation(
    client: TestClient, clean_db_and_seed
):
    # Even if attacker sends role_names / is_admin / user_kind in body, only customer role is granted
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Campus Student",
            "email": "fresh.student@college.edu",
            "phone": "+919800001122",
            "password": "StudentPassword@1",
            "college_id_number": "25CS001",
            "department": "CSE",
            "role_names": ["super_admin"],
            "user_kind": "admin",
        },
    )
    assert reg.status_code == 201, reg.text
    student_data = reg.json()
    assert student_data["user"]["roles"] == ["customer"]
    assert student_data["user"]["user_kind"] == "customer"
    s_hdr = {"Authorization": f"Bearer {student_data['access_token']}"}

    # Student can access student profile & own orders, but is strictly blocked from staff/admin/owner APIs
    assert client.get("/api/v1/customers/profile", headers=s_hdr).status_code == 200
    assert client.get("/api/v1/orders/my-orders", headers=s_hdr).status_code == 200
    assert client.get("/api/v1/admin/users", headers=s_hdr).status_code == 403
    assert client.get("/api/v1/admin/health", headers=s_hdr).status_code == 403
    assert client.get("/api/v1/staff", headers=s_hdr).status_code == 403
    assert client.get("/api/v1/payments", headers=s_hdr).status_code == 403
    assert client.get("/api/owner/analytics/overview", headers=s_hdr).status_code == 403

    # Student succeeds on student portal, blocked on staff & admin portals
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"identifier": "fresh.student@college.edu", "password": "StudentPassword@1", "portal": "student"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"identifier": "fresh.student@college.edu", "password": "StudentPassword@1", "portal": "staff"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"identifier": "fresh.student@college.edu", "password": "StudentPassword@1", "portal": "admin"},
        ).status_code
        == 403
    )

    # Staff & Admin & Owner blocked from public student login portal
    for ident, pw in [
        ("cashier@collegebites.edu", "Staff@12345"),
        ("kitchen@collegebites.edu", "Staff@12345"),
        ("admin@collegebites.edu", "Admin@12345"),
        ("superadmin@collegebites.edu", "Admin@12345"),
        ("owner@collegebites.edu", "Owner@12345"),
    ]:
        r = client.post("/api/v1/auth/login", json={"identifier": ident, "password": pw, "portal": "student"})
        assert r.status_code == 403, f"Expected 403 on student portal for {ident}, got {r.status_code}"

    # Operational staff blocked from admin portal, allowed on staff portal
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"identifier": "cashier@collegebites.edu", "password": "Staff@12345", "portal": "admin"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"identifier": "cashier@collegebites.edu", "password": "Staff@12345", "portal": "staff"},
        ).status_code
        == 200
    )

    # Public APIs never expose staff directory
    assert client.get("/api/v1/staff").status_code == 401
    assert client.get("/api/v1/admin/users").status_code == 401


def test_privileged_mfa_enrollment_totp_verify_recovery_code_and_admin_reset(
    client: TestClient, clean_db_and_seed
):
    prev_mfa = settings.PRIVILEGED_MFA_REQUIRED
    settings.PRIVILEGED_MFA_REQUIRED = True
    try:
        # 1. Super Admin login returns MFA setup challenge (NO access token issued yet!)
        ch_resp = client.post(
            "/api/v1/auth/login",
            json={"identifier": "superadmin@collegebites.edu", "password": "Admin@12345", "portal": "admin"},
        )
        assert ch_resp.status_code == 200, ch_resp.text
        ch = ch_resp.json()
        assert ch["mfa_required"] is True
        assert ch["mfa_setup_required"] is True
        assert ch["access_token"] is None
        assert ch["mfa_challenge_token"]

        # 2. Start enrollment -> receive Base32 secret & otpauth URI (secret NOT exposed on /users)
        enr = client.post("/api/v1/auth/mfa/enroll", json={"mfa_challenge_token": ch["mfa_challenge_token"]})
        assert enr.status_code == 200, enr.text
        secret = enr.json()["secret"]
        assert enr.json()["otpauth_uri"].startswith("otpauth://totp/")

        # 3. Wrong TOTP code rejected
        bad_conf = client.post(
            "/api/v1/auth/mfa/enroll/confirm",
            json={"mfa_challenge_token": ch["mfa_challenge_token"], "code": "000000"},
        )
        assert bad_conf.status_code == 401

        # 4. Valid TOTP code activates MFA & returns tokens + 8 single-use recovery codes
        valid_code = current_totp_code(secret)
        conf = client.post(
            "/api/v1/auth/mfa/enroll/confirm",
            json={"mfa_challenge_token": ch["mfa_challenge_token"], "code": valid_code},
        )
        assert conf.status_code == 200, conf.text
        conf_data = conf.json()
        assert conf_data["access_token"]
        assert conf_data["user"]["mfa_enabled"] is True
        assert "mfa_secret_encrypted" not in conf_data["user"]
        recovery_codes = conf_data["recovery_codes"]
        assert len(recovery_codes) == 8

        # 5. Next login requires MFA verification (not enrollment)
        ch2 = client.post(
            "/api/v1/auth/login",
            json={"identifier": "superadmin@collegebites.edu", "password": "Admin@12345", "portal": "admin"},
        ).json()
        assert ch2["mfa_required"] is True
        assert ch2["mfa_setup_required"] is False
        assert ch2["access_token"] is None

        # Wrong verify code rejected
        assert (
            client.post(
                "/api/v1/auth/mfa/verify",
                json={"mfa_challenge_token": ch2["mfa_challenge_token"], "code": "999999"},
            ).status_code
            == 401
        )

        # Single-use recovery code works once, then fails on replay
        rec_code = recovery_codes[0]
        rec_ok = client.post(
            "/api/v1/auth/mfa/verify",
            json={"mfa_challenge_token": ch2["mfa_challenge_token"], "recovery_code": rec_code},
        )
        assert rec_ok.status_code == 200 and rec_ok.json()["access_token"]
        s_hdr = {"Authorization": f"Bearer {rec_ok.json()['access_token']}"}
        assert (
            client.post(
                "/api/v1/auth/mfa/verify",
                json={"mfa_challenge_token": ch2["mfa_challenge_token"], "recovery_code": rec_code},
            ).status_code
            == 401
        )

        # 6. College Owner ALSO requires MFA on /api/owner/auth/login and /secure-admin-access
        ow_ch = client.post(
            "/api/owner/auth/login",
            json={"identifier": "owner@collegebites.edu", "password": "Owner@12345", "portal": "owner"},
        ).json()
        assert ow_ch["mfa_required"] is True
        assert ow_ch["mfa_setup_required"] is True
        assert ow_ch["access_token"] is None

        # 7. Super Admin can reset MFA for owner (or self) and re-enrollment is enforced
        owner_row = clean_db_and_seed.scalar(select(User).where(User.email == "owner@collegebites.edu"))
        assert owner_row is not None
        rst = client.post(f"/api/v1/admin/users/{owner_row.id}/mfa/reset", headers=s_hdr)
        assert rst.status_code == 200 and rst.json()["mfa_enabled"] is False
    finally:
        settings.PRIVILEGED_MFA_REQUIRED = prev_mfa
