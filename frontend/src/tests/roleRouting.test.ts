import { describe, expect, it } from "vitest";
import {
  EXCLUSIVE_ROLE_HOMES,
  getRoleHomePath,
  isNonCustomerRole,
  isPathAllowedForRole,
  resolveSafePostLoginPath,
} from "../utils/roleRouting";

describe("Strict 1-to-1 Role Isolation", () => {
  it("maps every role to its own exclusive dashboard", () => {
    expect(getRoleHomePath(["COLLEGE_OWNER"])).toBe("/owner");
    expect(getRoleHomePath(["super_admin"])).toBe("/admin");
    expect(getRoleHomePath(["college_admin"])).toBe("/admin");
    expect(getRoleHomePath(["canteen_manager"])).toBe("/command-center");
    expect(getRoleHomePath(["food_safety_inspector"])).toBe("/food-safety");
    expect(getRoleHomePath(["kitchen_staff"])).toBe("/kitchen");
    expect(getRoleHomePath(["cashier"])).toBe("/cashier");
    expect(getRoleHomePath(["pickup_staff"])).toBe("/pickup");
    expect(getRoleHomePath(["inventory_manager"])).toBe("/inventory");
    expect(getRoleHomePath(["customer"])).toBe("/student/dashboard");
  });

  it("blocks every non-customer role from all other dashboards and customer pages", () => {
    const restrictedRoles = Object.keys(EXCLUSIVE_ROLE_HOMES).filter((r) => r !== "customer");
    const customerPaths = ["/", "/checkout", "/wallet", "/orders", "/profile", "/student/dashboard"];

    for (const role of restrictedRoles) {
      expect(isNonCustomerRole([role])).toBe(true);
      const ownHome = EXCLUSIVE_ROLE_HOMES[role];
      expect(isPathAllowedForRole(ownHome, [role])).toBe(true);

      for (const cp of customerPaths) {
        expect(isPathAllowedForRole(cp, [role])).toBe(false);
      }

      for (const otherRole of restrictedRoles) {
        const otherHome = EXCLUSIVE_ROLE_HOMES[otherRole];
        if (otherHome === ownHome) continue;
        expect(isPathAllowedForRole(otherHome, [role])).toBe(false);
      }

      // Cross-role redirects are always forced back to the user's own home
      expect(resolveSafePostLoginPath([role], "/checkout")).toBe(ownHome);
      expect(resolveSafePostLoginPath([role], otherHomeFor(role))).toBe(ownHome);
    }
  });

  it("blocks customers from every staff, admin, and owner dashboard", () => {
    expect(isNonCustomerRole(["customer"])).toBe(false);
    expect(isPathAllowedForRole("/", ["customer"])).toBe(true);
    expect(isPathAllowedForRole("/checkout", ["customer"])).toBe(true);
    expect(isPathAllowedForRole("/wallet", ["customer"])).toBe(true);

    const staffPaths = [
      "/owner",
      "/admin",
      "/command-center",
      "/food-safety",
      "/kitchen",
      "/cashier",
      "/pickup",
      "/inventory",
      "/staff",
      "/token-board",
      "/assistant",
    ];
    for (const sp of staffPaths) {
      expect(isPathAllowedForRole(sp, ["customer"])).toBe(false);
    }
    expect(resolveSafePostLoginPath(["customer"], "/admin")).toBe("/student/dashboard");
  });
});

function otherHomeFor(role: string): string {
  return role === "kitchen_staff" ? "/cashier" : "/kitchen";
}
