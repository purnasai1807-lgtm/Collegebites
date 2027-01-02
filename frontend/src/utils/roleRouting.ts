/**
 * Strict 1-to-1 role isolation rules for CollegeBites.
 * Every login ID belongs to one workspace and can only access its own dashboard.
 */

export const ROLE_PRIORITY: readonly string[] = [
  "COLLEGE_OWNER",
  "super_admin",
  "college_admin",
  "canteen_manager",
  "food_safety_inspector",
  "kitchen_staff",
  "cashier",
  "pickup_staff",
  "inventory_manager",
  "customer",
];

export const EXCLUSIVE_ROLE_HOMES: Record<string, string> = {
  COLLEGE_OWNER: "/owner",
  super_admin: "/admin",
  college_admin: "/admin",
  canteen_manager: "/command-center",
  food_safety_inspector: "/food-safety",
  kitchen_staff: "/kitchen",
  cashier: "/cashier",
  pickup_staff: "/pickup",
  inventory_manager: "/inventory",
  customer: "/student/dashboard",
};

export const EXCLUSIVE_ROLE_ALLOWED_PREFIXES: Record<string, readonly string[]> = {
  COLLEGE_OWNER: ["/owner"],
  super_admin: ["/admin"],
  college_admin: ["/admin"],
  canteen_manager: ["/command-center"],
  food_safety_inspector: ["/food-safety"],
  kitchen_staff: ["/kitchen"],
  cashier: ["/cashier"],
  pickup_staff: ["/pickup"],
  inventory_manager: ["/inventory"],
};

export const EXCLUSIVE_ROLE_LABELS: Record<string, string> = {
  COLLEGE_OWNER: "College Owner",
  super_admin: "Super Admin",
  college_admin: "Canteen Admin",
  canteen_manager: "Manager",
  food_safety_inspector: "Food Safety Inspector",
  kitchen_staff: "Kitchen",
  cashier: "Cashier",
  pickup_staff: "Pickup",
  inventory_manager: "Inventory",
  customer: "Student",
};

export const STAFF_ONLY_PREFIXES: readonly string[] = [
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

export function getPrimaryRole(roles?: readonly string[] | null): string {
  const list = Array.isArray(roles) ? roles : [];
  for (const role of ROLE_PRIORITY) {
    if (list.includes(role)) return role;
  }
  return "customer";
}

export function isNonCustomerRole(roles?: readonly string[] | null): boolean {
  return getPrimaryRole(roles) !== "customer";
}

export function getRoleHomePath(roles?: readonly string[] | null): string {
  return EXCLUSIVE_ROLE_HOMES[getPrimaryRole(roles)] || "/";
}

export function getRoleLabel(roles?: readonly string[] | null): string {
  return EXCLUSIVE_ROLE_LABELS[getPrimaryRole(roles)] || "Student";
}

export function pathMatchesPrefix(pathname: string, prefix: string): boolean {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

export function isPathAllowedForRole(pathname: string, roles?: readonly string[] | null): boolean {
  const primary = getPrimaryRole(roles);
  if (primary === "customer") {
    // Allow auth login/register pages or customer/public pages, block all staff/admin/owner workspaces
    return !STAFF_ONLY_PREFIXES.some((prefix) => pathMatchesPrefix(pathname, prefix));
  }
  const allowed = EXCLUSIVE_ROLE_ALLOWED_PREFIXES[primary] || [];
  return allowed.some((prefix) => pathMatchesPrefix(pathname, prefix));
}

export function resolveSafePostLoginPath(roles?: readonly string[] | null, redirectPath?: string): string {
  const primary = getPrimaryRole(roles);
  const home = EXCLUSIVE_ROLE_HOMES[primary] || "/";
  if (
    redirectPath &&
    redirectPath.startsWith("/") &&
    !redirectPath.startsWith("//") &&
    isPathAllowedForRole(redirectPath.split("?")[0].split("#")[0], roles)
  ) {
    if (primary !== "customer" || !redirectPath.startsWith("/login")) {
      return redirectPath;
    }
  }
  return home;
}
