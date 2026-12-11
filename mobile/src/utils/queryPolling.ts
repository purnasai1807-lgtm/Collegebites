const ACTIVE_ORDER_STATUSES = new Set([
  "PAYMENT_PENDING",
  "PAYMENT_CONFIRMED",
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "READY",
]);

export const MOBILE_POLLING_INTERVALS = {
  canteens: 60_000,
  categories: 300_000,
  menu: 120_000,
  activeOrders: 15_000,
} as const;

export function hasActiveOrder(data: unknown): boolean {
  if (!Array.isArray(data)) return false;
  return data.some((order) => {
    if (!order || typeof order !== "object" || !("status" in order)) return false;
    return typeof order.status === "string" && ACTIVE_ORDER_STATUSES.has(order.status);
  });
}

export function getActiveOrdersPollingInterval(data: unknown, isOnline: boolean): number | false {
  return isOnline && hasActiveOrder(data) ? MOBILE_POLLING_INTERVALS.activeOrders : false;
}
