/**
 * Format a pickup token for concise human display by removing the `CB-YYYYMMDD-` date prefix.
 * Preserves the full token internally for database uniqueness and API lookups.
 *
 * Examples:
 * - "CB-20261230-0001"  -> "0001"
 * - "CB-20261230-001"   -> "0001"
 * - "CB-20261230-9999"  -> "9999"
 * - "CB-20261230-10000" -> "10000"
 * - "A001"              -> "A001"
 */
export function shortToken(value?: string | null): string {
  const raw = (value || "").trim();
  if (!raw) return "";
  const match = raw.match(/^CB-\d{8}-(\d+)$/i);
  if (match) {
    const num = Number(match[1]);
    return Number.isFinite(num) ? String(num).padStart(4, "0") : match[1];
  }
  if (/^\d+$/.test(raw)) {
    const num = Number(raw);
    return Number.isFinite(num) ? String(num).padStart(4, "0") : raw;
  }
  return raw;
}
