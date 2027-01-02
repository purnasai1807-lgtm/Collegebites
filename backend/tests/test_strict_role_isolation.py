from fastapi.testclient import TestClient

from tests.conftest import login_as


def test_strict_role_isolation_blocks_cross_role_and_customer_apis(client: TestClient):
    kitchen = login_as(client, "kitchen@collegebites.edu", "Staff@12345")["headers"]
    cashier = login_as(client, "cashier@collegebites.edu", "Staff@12345")["headers"]
    pickup = login_as(client, "pickup@collegebites.edu", "Staff@12345")["headers"]
    inventory = login_as(client, "inventory@collegebites.edu", "Staff@12345")["headers"]
    manager = login_as(client, "manager@collegebites.edu", "Staff@12345")["headers"]
    admin = login_as(client, "admin@collegebites.edu", "Admin@12345")["headers"]
    owner = login_as(client, "owner@collegebites.edu", "Owner@12345")["headers"]
    student = login_as(client, "student@collegebites.edu", "Student@12345")["headers"]

    # Own workspace allowed
    assert client.get("/api/v1/kitchen/orders", headers=kitchen).status_code == 200
    assert client.get("/api/v1/pos/shifts/current", headers=cashier).status_code == 200
    assert client.get("/api/v1/command-center/unified-status", headers=manager).status_code == 200
    assert client.get("/api/v1/admin/users", headers=admin).status_code == 200
    assert client.get("/api/owner/analytics/overview", headers=owner).status_code == 200
    assert client.get("/api/v1/wallet", headers=student).status_code == 200

    # Cross-role workspace calls strictly forbidden (403)
    assert client.get("/api/v1/pos/shifts/current", headers=kitchen).status_code == 403
    assert client.get("/api/v1/admin/users", headers=kitchen).status_code == 403
    assert client.get("/api/v1/wallet", headers=kitchen).status_code == 403

    assert client.get("/api/v1/kitchen/orders", headers=cashier).status_code == 403
    assert client.get("/api/v1/admin/users", headers=cashier).status_code == 403
    assert client.get("/api/v1/wallet", headers=cashier).status_code == 403

    assert client.get("/api/v1/kitchen/orders", headers=pickup).status_code == 403
    assert client.get("/api/v1/pos/shifts/current", headers=pickup).status_code == 403
    assert client.get("/api/v1/wallet", headers=pickup).status_code == 403

    assert client.get("/api/v1/kitchen/orders", headers=inventory).status_code == 403
    assert client.get("/api/v1/admin/users", headers=inventory).status_code == 403
    assert client.get("/api/v1/wallet", headers=inventory).status_code == 403

    # Manager locked out of Admin Console users & customer wallet
    assert client.get("/api/v1/admin/users", headers=manager).status_code == 403
    assert client.get("/api/v1/pos/shifts/current", headers=manager).status_code == 403
    assert client.get("/api/v1/wallet", headers=manager).status_code == 403

    # Admin locked out of Manager Command Center, Cashier POS, Owner Analytics & Student Wallet
    assert client.get("/api/v1/command-center/unified-status", headers=admin).status_code == 403
    assert client.get("/api/v1/pos/shifts/current", headers=admin).status_code == 403
    assert client.get("/api/v1/wallet", headers=admin).status_code == 403
    assert client.get("/api/owner/analytics/overview", headers=admin).status_code == 403

    # Student locked out of every staff/admin/owner API
    for path in (
        "/api/v1/admin/users",
        "/api/v1/command-center/unified-status",
        "/api/v1/kitchen/orders",
        "/api/v1/pos/shifts/current",
        "/api/v1/food-safety/dashboard",
        "/api/owner/analytics/overview",
        "/api/v1/realtime/staff/orders/stream",
    ):
        assert client.get(path, headers=student).status_code == 403, f"Expected 403 for student on {path}"

    # Owner locked out of everything outside /api/owner/*
    assert client.get("/api/v1/admin/users", headers=owner).status_code == 403
    assert client.get("/api/v1/wallet", headers=owner).status_code == 403
    assert client.get("/api/v1/kitchen/orders", headers=owner).status_code == 403

    # Shared auth lifecycle still works for everyone
    for hdrs in (kitchen, cashier, pickup, inventory, manager, admin, owner, student):
        assert client.get("/api/v1/auth/me", headers=hdrs).status_code == 200
