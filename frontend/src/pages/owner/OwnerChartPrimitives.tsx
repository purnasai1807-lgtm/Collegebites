import React from "react";

/** Chart tokens for single-series charts: neutral steps, one accent. */
export const CHART_ACCENT = "#76010d";
export const CHART_NEUTRAL = "#a3a3a3"; // neutral-400
export const CHART_GRID = "#e5e5e5"; // neutral-200
export const CHART_TICK = "#737373"; // neutral-500
export const CHART_NEUTRAL_LIGHT = "#d4d4d4"; // neutral-300, for secondary bars
export const CHART_CURSOR = "#f5f5f5"; // neutral-100, hover band behind bars
/** Neutral steps for extra series. The accent is reserved for the one series that matters. */
export const CHART_NEUTRAL_STEPS = ["#a3a3a3", "#737373", "#d4d4d4", "#525252", "#404040"];

export interface TooltipRow {
  label: string;
  value: string;
  color?: string;
}

export const OwnerChartTooltipCard: React.FC<{
  title: string;
  subtitle?: string;
  rows: TooltipRow[];
}> = ({ title, subtitle, rows }) => (
  <div className="min-w-[148px] max-w-[232px] rounded-lg border border-neutral-200 bg-white px-3 py-2 shadow-sm">
    <div className="text-xs font-medium leading-4 text-neutral-900">{title}</div>
    {subtitle ? <div className="mt-1 text-xs text-neutral-500">{subtitle}</div> : null}
    <div className="mt-2 space-y-1 border-t border-neutral-200 pt-2">
      {rows.map((r) => (
        <div key={r.label} className="flex items-center justify-between gap-3 text-xs">
          <span className="flex min-w-0 items-center gap-2 text-neutral-600">
            {r.color ? (
              <span className="h-2 w-2 shrink-0 rounded-sm" style={{ backgroundColor: r.color }} />
            ) : null}
            <span className="truncate">{r.label}</span>
          </span>
          <span className="shrink-0 font-medium tabular-nums text-neutral-900">{r.value}</span>
        </div>
      ))}
    </div>
  </div>
);

export const ChartLegendInline: React.FC<{
  items: { label: string; color: string; dashed?: boolean }[];
}> = ({ items }) => (
  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-neutral-500">
    {items.map((item) => (
      <span key={item.label} className="inline-flex items-center gap-2">
        {item.dashed ? (
          <span
            className="inline-block w-4 border-t border-dashed"
            style={{ borderColor: item.color }}
          />
        ) : (
          <span className="h-2 w-2 shrink-0 rounded-sm" style={{ backgroundColor: item.color }} />
        )}
        <span className="tabular-nums">{item.label}</span>
      </span>
    ))}
  </div>
);
