import type { User } from "../../types";

export const NO_DATA_LABEL = "No data available";

export function isCollegeOwnerUser(user: User | null | undefined): boolean {
  return Boolean(user?.roles?.includes("COLLEGE_OWNER"));
}

export function formatINR(amount: number | null | undefined, symbol = "₹"): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return NO_DATA_LABEL;
  }
  const hasDecimals = Math.abs(amount - Math.round(amount)) >= 0.01;
  const formatted = new Intl.NumberFormat("en-IN", {
    minimumFractionDigits: hasDecimals ? 2 : 0,
    maximumFractionDigits: hasDecimals ? 2 : 0,
  }).format(amount);
  return `${symbol}${formatted}`;
}

/** Whole-rupee format used on the Overview screen so every amount reads the same way. */
export function formatRupees(amount: number | null | undefined, symbol = "₹"): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return NO_DATA_LABEL;
  }
  return `${symbol}${new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 }).format(amount)}`;
}

export function formatCompactINR(amount: number, symbol = "₹"): string {
  if (!Number.isFinite(amount)) return `${symbol}0`;
  const abs = Math.abs(amount);
  const sign = amount < 0 ? "-" : "";
  if (abs >= 100000) return `${sign}${symbol}${(abs / 100000).toFixed(1)}L`;
  if (abs >= 1000) return `${sign}${symbol}${(abs / 1000).toFixed(abs >= 10000 ? 0 : 1)}k`;
  return `${sign}${symbol}${Math.round(abs)}`;
}

export function formatCount(count: number | null | undefined): string {
  if (count === null || count === undefined || Number.isNaN(count)) {
    return NO_DATA_LABEL;
  }
  return new Intl.NumberFormat("en-IN").format(count);
}

export function formatPercent(value: number | null | undefined, showPlus = false): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return NO_DATA_LABEL;
  }
  const sign = showPlus && value > 0 ? "+" : "";
  return `${sign}${value.toFixed(1)}%`;
}

export function formatMinutes(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return NO_DATA_LABEL;
  }
  return `${value.toFixed(1)} min`;
}

export function formatIstDateLabel(isoDate: string): string {
  try {
    const [y, m, d] = isoDate.split("-").map(Number);
    const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
    return new Intl.DateTimeFormat("en-IN", {
      weekday: "short",
      day: "numeric",
      month: "short",
      year: "numeric",
      timeZone: "UTC",
    }).format(dt);
  } catch {
    return isoDate;
  }
}

export function formatIstTimeLabel(isoTimestamp: string): string {
  try {
    return new Intl.DateTimeFormat("en-IN", {
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
      timeZone: "Asia/Kolkata",
    }).format(new Date(isoTimestamp));
  } catch {
    return "";
  }
}
