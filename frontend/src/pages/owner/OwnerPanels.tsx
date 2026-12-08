import React from "react";
import { cn } from "../../components/ui/Primitives";
import { NO_DATA_LABEL } from "./OwnerFormatters";

export const FOCUS =
  "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600";

/** One panel style for every block: same padding, radius and hairline border. */
export const Panel: React.FC<{ className?: string; children: React.ReactNode }> = ({ className, children }) => (
  <div className={cn("min-w-0 rounded-xl border border-neutral-200 bg-white p-5", className)}>{children}</div>
);

export const PanelHeader: React.FC<{
  id: string;
  title: string;
  description?: string;
  aside?: React.ReactNode;
}> = ({ id, title, description, aside }) => (
  <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
    <div>
      <h2 id={id} className="text-base font-medium text-neutral-900">
        {title}
      </h2>
      {description ? <p className="mt-1 text-sm text-neutral-500">{description}</p> : null}
    </div>
    {aside}
  </div>
);

/** Compact stat: label, one number, one supporting line. */
export const Stat: React.FC<{
  label: string;
  value: string;
  sublabel?: string;
  hasData: boolean;
}> = ({ label, value, sublabel, hasData }) => (
  <div className="min-w-0">
    <div className="text-sm text-neutral-600">{label}</div>
    <div
      className={cn(
        "mt-1 truncate font-medium tabular-nums",
        hasData ? "text-xl text-neutral-900" : "text-base text-neutral-500"
      )}
    >
      {hasData ? value : NO_DATA_LABEL}
    </div>
    {sublabel ? <div className="mt-1 truncate text-xs tabular-nums text-neutral-500">{sublabel}</div> : null}
  </div>
);

/** One row of a metric list. All rows share one height and padding. */
export const MetricRow: React.FC<{
  label: string;
  value: string;
  sublabel?: string;
  hasData: boolean;
}> = ({ label, value, sublabel, hasData }) => (
  <div className="flex min-h-[64px] items-center justify-between gap-4 py-3">
    <dt className="min-w-0">
      <div className="text-sm text-neutral-600">{label}</div>
      {sublabel ? <div className="mt-1 truncate text-xs tabular-nums text-neutral-500">{sublabel}</div> : null}
    </dt>
    <dd
      className={cn(
        "shrink-0 text-right font-medium tabular-nums",
        hasData ? "text-base text-neutral-900" : "text-sm text-neutral-500"
      )}
    >
      {hasData ? value : NO_DATA_LABEL}
    </dd>
  </div>
);

/** Ranked list row with a thin bar. Only the leader takes the accent. */
export const RankedRow: React.FC<{
  rank?: number;
  title: string;
  subtitle?: string;
  value: string;
  valueSub?: string;
  pct?: number;
  highlight?: boolean;
}> = ({ rank, title, subtitle, value, valueSub, pct, highlight }) => (
  <li className="py-3">
    <div className="flex items-start justify-between gap-4">
      <div className="flex min-w-0 items-start gap-3">
        {rank !== undefined ? (
          <span className="w-4 shrink-0 text-sm tabular-nums text-neutral-500">{rank}</span>
        ) : null}
        <div className="min-w-0">
          <div className="truncate text-sm font-medium text-neutral-900">{title}</div>
          {subtitle ? <div className="mt-1 truncate text-xs tabular-nums text-neutral-500">{subtitle}</div> : null}
        </div>
      </div>
      <div className="shrink-0 text-right tabular-nums">
        <div className="text-sm text-neutral-900">{value}</div>
        {valueSub ? <div className="mt-1 text-xs text-neutral-500">{valueSub}</div> : null}
      </div>
    </div>
    {pct !== undefined ? (
      <div className="mt-2 h-1 w-full rounded bg-neutral-100">
        <div
          className={cn("h-full rounded", highlight ? "bg-brand-600" : "bg-neutral-400")}
          style={{ width: `${Math.max(4, Math.min(100, pct))}%` }}
        />
      </div>
    ) : null}
  </li>
);

export const EmptyState: React.FC<{ message?: string; className?: string; showHint?: boolean }> = ({
  message = NO_DATA_LABEL,
  className = "h-48",
  showHint = true,
}) => (
  <div
    className={cn(
      "flex w-full flex-col items-center justify-center rounded border border-dashed border-neutral-200 px-4 text-center",
      className
    )}
  >
    <p className="text-sm text-neutral-600">{message}</p>
    {showHint ? <p className="mt-1 text-xs text-neutral-500">No verified records for this date range.</p> : null}
  </div>
);

export const SkeletonBlock: React.FC<{ className?: string }> = ({ className }) => (
  <div className={cn("rounded bg-neutral-200", className)} />
);

const ACRONYMS = new Set(["upi", "pos", "qr"]);

/** PAYMENT_FAILED becomes "Payment failed"; mixed-case names such as "XGBoost" are left alone. */
export function sentenceCase(raw: string): string {
  if (raw !== raw.toUpperCase() && !raw.includes("_")) return raw;
  const words = raw.replace(/_/g, " ").trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return raw;
  return words
    .map((w, i) => (ACRONYMS.has(w) ? w.toUpperCase() : i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(" ");
}
