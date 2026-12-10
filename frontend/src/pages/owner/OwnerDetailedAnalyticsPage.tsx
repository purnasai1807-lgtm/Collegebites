import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CreditCard,
  Download,
  FileSpreadsheet,
  Package,
  ShoppingBag,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getApiError, ownerApi } from "../../api/client";
import { cn } from "../../components/ui/Primitives";
import type {
  OwnerAdvancedResponse,
  OwnerDatePreset,
  OwnerOperationsResponse,
  OwnerOrdersResponse,
  OwnerPaymentsResponse,
  OwnerProductsResponse,
  OwnerSalesResponse,
} from "../../types/owner";
import {
  CHART_ACCENT,
  CHART_CURSOR,
  CHART_GRID,
  CHART_NEUTRAL,
  CHART_NEUTRAL_LIGHT,
  CHART_NEUTRAL_STEPS,
  CHART_TICK,
  ChartLegendInline,
  OwnerChartTooltipCard,
} from "./OwnerChartPrimitives";
import {
  NO_DATA_LABEL,
  formatCompactINR,
  formatCount,
  formatMinutes,
  formatPercent,
  formatRupees,
  formatIstDateLabel,
} from "./OwnerFormatters";
import { OwnerLayout } from "./OwnerLayout";
import {
  EmptyState,
  FOCUS,
  MetricRow,
  Panel,
  PanelHeader,
  RankedRow,
  SkeletonBlock,
  Stat,
  sentenceCase,
} from "./OwnerPanels";

type AnalyticsSection = "revenue" | "products" | "orders" | "payments" | "operations" | "advanced";
type RevenueGranularity = "daily" | "weekly" | "monthly";

const DATE_PRESETS: { id: OwnerDatePreset; label: string }[] = [
  { id: "today", label: "Today" },
  { id: "yesterday", label: "Yesterday" },
  { id: "last_7_days", label: "Last 7 days" },
  { id: "last_30_days", label: "Last 30 days" },
  { id: "this_month", label: "This month" },
  { id: "custom", label: "Custom" },
];

const SECTIONS: { id: AnalyticsSection; label: string; icon: LucideIcon }[] = [
  { id: "revenue", label: "Revenue", icon: BarChart3 },
  { id: "products", label: "Products", icon: Package },
  { id: "orders", label: "Orders", icon: ShoppingBag },
  { id: "payments", label: "Payments", icon: CreditCard },
  { id: "operations", label: "Operations", icon: Activity },
  { id: "advanced", label: "Advanced", icon: SlidersHorizontal },
];

const GRANULARITIES: { id: RevenueGranularity; label: string }[] = [
  { id: "daily", label: "Daily" },
  { id: "weekly", label: "Weekly" },
  { id: "monthly", label: "Monthly" },
];

const AXIS_TICK = { fontSize: 12, fill: CHART_TICK };
const CHART_MARGIN = { top: 8, right: 8, left: 0, bottom: 0 };

/** Summary layout shared by every section: one number that matters, then compact stats. */
const SummaryGrid: React.FC<{ lead: React.ReactNode; children: React.ReactNode; statsClass?: string }> = ({
  lead,
  children,
  statsClass = "min-[480px]:grid-cols-3",
}) => (
  <div className="mt-4 grid gap-6 lg:grid-cols-12">
    <div className="min-w-0 lg:col-span-5">{lead}</div>
    <div
      className={cn(
        "grid grid-cols-1 gap-4 border-t border-neutral-200 pt-6 lg:col-span-7 lg:border-l lg:border-t-0 lg:pl-6 lg:pt-0",
        statsClass
      )}
    >
      {children}
    </div>
  </div>
);

const LeadNumber: React.FC<{ label: string; value: string; sublabel?: string; hasData: boolean }> = ({
  label,
  value,
  sublabel,
  hasData,
}) => (
  <div>
    <div className="text-sm text-neutral-600">{label}</div>
    <div
      className={cn(
        "mt-1 truncate font-medium tabular-nums",
        hasData ? "text-3xl text-brand-600" : "text-base text-neutral-500"
      )}
    >
      {hasData ? value : NO_DATA_LABEL}
    </div>
    {sublabel ? <div className="mt-1 text-xs tabular-nums text-neutral-500">{sublabel}</div> : null}
  </div>
);

const TableHead: React.FC<{ cols: { label: string; align?: "left" | "right" }[] }> = ({ cols }) => (
  <thead>
    <tr className="border-b border-neutral-200 text-xs text-neutral-500">
      {cols.map((c) => (
        <th
          key={c.label}
          scope="col"
          className={cn(
            "sticky top-0 h-8 bg-white font-normal",
            c.align === "right" ? "text-right" : "text-left"
          )}
        >
          {c.label}
        </th>
      ))}
    </tr>
  </thead>
);

/* ------------------------------------------------------------------ */
/* Revenue                                                             */
/* ------------------------------------------------------------------ */

const RevenueSection: React.FC<{
  data: OwnerSalesResponse;
  granularity: RevenueGranularity;
  onGranularityChange: (g: RevenueGranularity) => void;
}> = ({ data, granularity, onGranularityChange }) => {
  const series = useMemo(
    () =>
      granularity === "daily" ? data.daily_revenue : granularity === "weekly" ? data.weekly_revenue : data.monthly_revenue,
    [data, granularity]
  );
  const avg = useMemo(() => {
    if (!series.length) return 0;
    return series.reduce((s, r) => s + r.revenue, 0) / series.length;
  }, [series]);

  const cmp = data.period_comparison;
  const change = cmp.revenue_change_amount;
  const maxDay = data.peak_sales_days[0]?.revenue || 1;

  return (
    <div className="space-y-6">
      <section aria-labelledby="rev-summary-heading">
        <Panel>
          <PanelHeader id="rev-summary-heading" title="Revenue" />
          <SummaryGrid
            lead={
              <LeadNumber
                label="Verified revenue"
                value={formatRupees(data.summary.total_revenue)}
                sublabel={
                  data.has_data
                    ? `${formatCount(data.summary.total_verified_orders)} verified paid orders`
                    : "Selected date range"
                }
                hasData={data.has_data}
              />
            }
          >
            <Stat
              label="Average order value"
              value={formatRupees(data.summary.average_order_value)}
              hasData={data.summary.average_order_value !== null}
            />
            <Stat
              label="Previous period"
              value={formatRupees(cmp.previous_revenue)}
              sublabel={`${formatIstDateLabel(data.period.previous_start_date)} – ${formatIstDateLabel(
                data.period.previous_end_date
              )}`}
              hasData={cmp.has_comparison_data}
            />
            <Stat
              label="Revenue change"
              value={formatPercent(cmp.revenue_change_percent, true)}
              sublabel={
                cmp.revenue_change_percent !== null && change !== null
                  ? `${change >= 0 ? "+" : "-"}${formatRupees(Math.abs(change))} vs previous period`
                  : "Needs sales in the previous period"
              }
              hasData={cmp.revenue_change_percent !== null}
            />
          </SummaryGrid>
        </Panel>
      </section>

      <section aria-labelledby="rev-trend-heading">
        <Panel>
          <PanelHeader
            id="rev-trend-heading"
            title="Revenue and order trend"
            description="Verified sales with order volume, IST"
            aside={
              <div className="flex rounded-lg bg-neutral-100 p-1" role="group" aria-label="Group revenue by">
                {GRANULARITIES.map((g) => (
                  <button
                    key={g.id}
                    type="button"
                    aria-pressed={granularity === g.id}
                    onClick={() => onGranularityChange(g.id)}
                    className={cn(
                      "h-8 rounded px-3 text-xs transition-colors",
                      FOCUS,
                      granularity === g.id
                        ? "bg-white font-medium text-neutral-900"
                        : "text-neutral-600 hover:text-neutral-900"
                    )}
                  >
                    {g.label}
                  </button>
                ))}
              </div>
            }
          />

          {data.has_data && series.length > 0 ? (
            <>
              <div className="mt-4 h-72 w-full min-w-0">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={series} margin={CHART_MARGIN}>
                    <CartesianGrid stroke={CHART_GRID} vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={AXIS_TICK}
                      tickLine={false}
                      axisLine={{ stroke: CHART_GRID }}
                      interval="preserveStartEnd"
                    />
                    <YAxis
                      yAxisId="rev"
                      tick={AXIS_TICK}
                      tickLine={false}
                      axisLine={false}
                      tickFormatter={(v: number) => formatCompactINR(v)}
                      width={52}
                    />
                    <YAxis yAxisId="ord" orientation="right" hide allowDecimals={false} />
                    {avg > 0 && (
                      <ReferenceLine yAxisId="rev" y={avg} stroke={CHART_NEUTRAL} strokeDasharray="4 4" />
                    )}
                    <Tooltip
                      cursor={{ fill: CHART_CURSOR }}
                      content={({ active, payload }) => {
                        if (!active || !payload?.length) return null;
                        const pt = payload[0].payload;
                        return (
                          <OwnerChartTooltipCard
                            title={pt.weekday ? `${pt.weekday}, ${pt.label}` : pt.label}
                            subtitle={`Verified ${granularity} sales`}
                            rows={[
                              { label: "Revenue", value: formatRupees(pt.revenue), color: CHART_ACCENT },
                              { label: "Paid orders", value: formatCount(pt.orders_count), color: CHART_NEUTRAL_LIGHT },
                              ...(pt.average_order_value != null
                                ? [{ label: "Average order", value: formatRupees(pt.average_order_value) }]
                                : []),
                            ]}
                          />
                        );
                      }}
                    />
                    <Bar
                      yAxisId="ord"
                      dataKey="orders_count"
                      fill={CHART_NEUTRAL_LIGHT}
                      radius={[4, 4, 0, 0]}
                      maxBarSize={24}
                      isAnimationActive={false}
                    />
                    <Area
                      yAxisId="rev"
                      type="monotone"
                      dataKey="revenue"
                      stroke={CHART_ACCENT}
                      strokeWidth={2}
                      fill={CHART_ACCENT}
                      fillOpacity={0.08}
                      dot={false}
                      activeDot={{ r: 4, fill: CHART_ACCENT, stroke: "#ffffff", strokeWidth: 2 }}
                      isAnimationActive={false}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
              <div className="mt-4 border-t border-neutral-200 pt-4">
                <ChartLegendInline
                  items={[
                    { label: "Revenue", color: CHART_ACCENT },
                    { label: "Paid orders", color: CHART_NEUTRAL_LIGHT },
                    ...(avg > 0
                      ? [{ label: `Average: ${formatRupees(avg)}`, color: CHART_NEUTRAL, dashed: true }]
                      : []),
                  ]}
                />
              </div>
            </>
          ) : (
            <div className="mt-4">
              <EmptyState className="h-72" />
            </div>
          )}
        </Panel>
      </section>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="peak-days-heading" className="lg:col-span-7">
          <Panel className="h-full">
            <PanelHeader id="peak-days-heading" title="Peak sales days" description="Ranked by verified revenue" />
            {data.peak_sales_days.length > 0 ? (
              <ol className="mt-2 divide-y divide-neutral-200">
                {data.peak_sales_days.map((d, idx) => (
                  <RankedRow
                    key={d.date}
                    rank={idx + 1}
                    title={`${d.weekday}, ${d.label}`}
                    value={formatRupees(d.revenue)}
                    valueSub={`${formatCount(d.orders_count)} orders`}
                    pct={Math.round((d.revenue / maxDay) * 100)}
                    highlight={idx === 0}
                  />
                ))}
              </ol>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="peak-hours-heading" className="lg:col-span-5">
          <Panel className="h-full">
            <PanelHeader id="peak-hours-heading" title="Peak sales hours" description="IST" />
            {data.peak_sales_hours.length > 0 ? (
              <div className="mt-4 overflow-x-auto">
                <table className="w-full text-sm tabular-nums">
                  <TableHead
                    cols={[
                      { label: "#" },
                      { label: "Hour" },
                      { label: "Orders", align: "right" },
                      { label: "Revenue", align: "right" },
                    ]}
                  />
                  <tbody className="divide-y divide-neutral-200">
                    {data.peak_sales_hours.map((h, idx) => (
                      <tr key={h.hour} className="h-10">
                        <td className="w-8 text-neutral-500">{idx + 1}</td>
                        <th
                          scope="row"
                          className={cn("text-left font-normal", idx === 0 ? "font-medium text-brand-600" : "text-neutral-900")}
                        >
                          {h.label}
                        </th>
                        <td className="text-right text-neutral-600">{formatCount(h.orders_count)}</td>
                        <td className={cn("text-right", idx === 0 ? "font-medium text-brand-600" : "text-neutral-900")}>
                          {formatRupees(h.revenue)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Products                                                            */
/* ------------------------------------------------------------------ */

const ProductsSection: React.FC<{
  data: OwnerProductsResponse;
  focusedProduct: string | null;
  onFocusProduct: (name: string | null) => void;
}> = ({ data, focusedProduct, onFocusProduct }) => {
  const trends = data.product_demand_trends;
  const maxCategory = Math.max(0, ...data.category_sales.map((c) => c.revenue_share_percent));

  /** The best seller takes the accent until the owner picks another item; everything else is neutral. */
  const lineColor = (name: string, idx: number) => {
    const neutral = CHART_NEUTRAL_STEPS[idx % CHART_NEUTRAL_STEPS.length];
    if (focusedProduct) return focusedProduct === name ? CHART_ACCENT : neutral;
    return idx === 0 ? CHART_ACCENT : neutral;
  };

  return (
    <div className="space-y-6">
      <section aria-labelledby="prod-summary-heading">
        <Panel>
          <PanelHeader id="prod-summary-heading" title="Products" />
          <SummaryGrid
            lead={
              <LeadNumber
                label="Item sales revenue"
                value={formatRupees(data.summary.total_item_revenue)}
                hasData={data.has_data}
              />
            }
          >
            <Stat
              label="Items sold"
              value={formatCount(data.summary.total_items_sold)}
              hasData={data.has_data}
            />
            <Stat
              label="Distinct items sold"
              value={formatCount(data.summary.distinct_items_sold)}
              hasData={data.summary.distinct_items_sold > 0}
            />
            <Stat
              label="Menu items with no sales"
              value={formatCount(data.summary.zero_sale_active_items_count)}
              sublabel="Active items at 0 sold"
              hasData
            />
          </SummaryGrid>
        </Panel>
      </section>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="demand-heading" className="lg:col-span-8">
          <Panel className="h-full">
            <PanelHeader
              id="demand-heading"
              title="Product demand trends"
              description="Daily units sold for the top 5 items"
              aside={
                focusedProduct ? (
                  <button
                    type="button"
                    onClick={() => onFocusProduct(null)}
                    className={cn(
                      "h-8 rounded-lg border border-neutral-200 bg-white px-3 text-xs text-neutral-900 transition-colors hover:bg-neutral-100",
                      FOCUS
                    )}
                  >
                    Show all
                  </button>
                ) : null
              }
            />

            {trends.has_data && trends.points.length > 0 ? (
              <>
                <div className="mt-4 h-72 w-full min-w-0">
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={trends.points} margin={CHART_MARGIN}>
                      <CartesianGrid stroke={CHART_GRID} vertical={false} />
                      <XAxis
                        dataKey="label"
                        tick={AXIS_TICK}
                        tickLine={false}
                        axisLine={{ stroke: CHART_GRID }}
                        interval="preserveStartEnd"
                      />
                      <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                      <Tooltip
                        cursor={{ stroke: CHART_NEUTRAL, strokeWidth: 1 }}
                        content={({ active, payload, label }) => {
                          if (!active || !payload?.length) return null;
                          const sorted = [...payload].sort((a, b) => Number(b.value || 0) - Number(a.value || 0));
                          return (
                            <OwnerChartTooltipCard
                              title={String(label || "")}
                              subtitle="Units sold"
                              rows={sorted.map((p) => ({
                                label: String(p.name || ""),
                                value: `${formatCount(Number(p.value || 0))} sold`,
                                color: String(p.color || CHART_ACCENT),
                              }))}
                            />
                          );
                        }}
                      />
                      {trends.series_names.map((name, idx) => {
                        const color = lineColor(name, idx);
                        const dimmed = Boolean(focusedProduct && focusedProduct !== name);
                        return (
                          <Line
                            key={name}
                            type="monotone"
                            dataKey={name}
                            stroke={color}
                            strokeWidth={focusedProduct === name || (!focusedProduct && idx === 0) ? 2 : 1.5}
                            strokeOpacity={dimmed ? 0.4 : 1}
                            dot={false}
                            activeDot={{ r: 4, fill: color, stroke: "#ffffff", strokeWidth: 2 }}
                            isAnimationActive={false}
                          />
                        );
                      })}
                    </LineChart>
                  </ResponsiveContainer>
                </div>
                <div
                  className="mt-4 flex flex-wrap gap-2 border-t border-neutral-200 pt-4"
                  role="group"
                  aria-label="Highlight an item"
                >
                  {trends.series_names.map((name, idx) => {
                    const isFocused = focusedProduct === name;
                    return (
                      <button
                        key={name}
                        type="button"
                        aria-pressed={isFocused}
                        onClick={() => onFocusProduct(isFocused ? null : name)}
                        className={cn(
                          "inline-flex h-8 items-center gap-2 rounded-lg border px-3 text-xs transition-colors",
                          FOCUS,
                          isFocused
                            ? "border-neutral-400 bg-neutral-100 font-medium text-neutral-900"
                            : "border-neutral-200 bg-white text-neutral-600 hover:bg-neutral-100"
                        )}
                      >
                        <span
                          className="h-2 w-2 shrink-0 rounded-sm"
                          style={{ backgroundColor: lineColor(name, idx) }}
                        />
                        <span className="max-w-[160px] truncate">{name}</span>
                      </button>
                    );
                  })}
                </div>
              </>
            ) : (
              <div className="mt-4">
                <EmptyState className="h-72" />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="category-heading" className="lg:col-span-4">
          <Panel className="h-full">
            <PanelHeader
              id="category-heading"
              title="Category sales"
              description="Revenue share by category"
              aside={
                data.category_sales.length > 0 ? (
                  <p className="text-sm tabular-nums text-neutral-600">
                    Total {formatRupees(data.summary.total_item_revenue || 0)}
                  </p>
                ) : null
              }
            />
            {data.category_sales.length > 0 ? (
              <ul className="mt-2 divide-y divide-neutral-200">
                {data.category_sales.map((c) => (
                  <RankedRow
                    key={c.category_name}
                    title={c.category_name}
                    value={formatRupees(c.revenue)}
                    valueSub={`${c.revenue_share_percent}% of sales`}
                    pct={c.revenue_share_percent}
                    highlight={c.revenue_share_percent === maxCategory}
                  />
                ))}
              </ul>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="best-heading" className="lg:col-span-7">
          <Panel className="h-full">
            <PanelHeader id="best-heading" title="Best-selling items" />
            {data.best_selling_items.length > 0 ? (
              <ol className="mt-2 divide-y divide-neutral-200">
                {data.best_selling_items.map((it, idx) => (
                  <RankedRow
                    key={it.item_name}
                    rank={idx + 1}
                    title={it.item_name}
                    subtitle={it.category_name}
                    value={formatRupees(it.revenue)}
                    valueSub={`${formatCount(it.quantity_sold)} sold`}
                  />
                ))}
              </ol>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="lowest-heading" className="lg:col-span-5">
          <Panel className="h-full">
            <PanelHeader id="lowest-heading" title="Lowest-selling items" />
            {data.lowest_selling_available && data.lowest_selling_items.length > 0 ? (
              <ul className="mt-2 divide-y divide-neutral-200">
                {data.lowest_selling_items.map((it) => (
                  <RankedRow
                    key={it.item_name}
                    title={it.item_name}
                    subtitle={it.category_name}
                    value={formatRupees(it.revenue)}
                    valueSub={`${formatCount(it.quantity_sold)} sold`}
                  />
                ))}
              </ul>
            ) : (
              <div className="mt-4">
                <EmptyState message="Needs at least 2 distinct items sold" showHint={false} />
              </div>
            )}
          </Panel>
        </section>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Orders                                                              */
/* ------------------------------------------------------------------ */

const OrdersSection: React.FC<{ data: OwnerOrdersResponse }> = ({ data }) => {
  const s = data.summary;
  const hourly = data.orders_by_hour.filter((h) => (h.hour >= 7 && h.hour <= 22) || h.total_orders > 0);
  const maxStatus = Math.max(0, ...data.status_breakdown.map((st) => st.count));

  return (
    <div className="space-y-6">
      <section aria-labelledby="orders-summary-heading">
        <Panel>
          <PanelHeader id="orders-summary-heading" title="Orders" />
          <SummaryGrid
            lead={
              <LeadNumber
                label="Total orders"
                value={formatCount(s.total_orders)}
                sublabel={data.has_data ? `${formatCount(s.verified_paid_orders)} verified paid` : undefined}
                hasData={data.has_data}
              />
            }
          >
            <Stat
              label="Completed orders"
              value={formatCount(s.completed_orders)}
              sublabel={
                s.completion_rate_percent !== null
                  ? `${formatPercent(s.completion_rate_percent)} of paid orders`
                  : undefined
              }
              hasData={data.has_data}
            />
            <Stat
              label="Average order value"
              value={formatRupees(s.average_order_value)}
              hasData={s.average_order_value !== null}
            />
            <Stat
              label="In progress and pending"
              value={formatCount(s.in_progress_orders + s.pending_payment_orders)}
              sublabel={`${formatCount(s.in_progress_orders)} in kitchen, ${formatCount(s.pending_payment_orders)} unpaid`}
              hasData={data.has_data}
            />
            <Stat
              label="Cancelled orders"
              value={formatCount(s.cancelled_orders)}
              sublabel="Excluded from sales"
              hasData={data.has_data}
            />
            <Stat
              label="Failed orders"
              value={formatCount(s.failed_orders)}
              sublabel="Payment failed"
              hasData={data.has_data}
            />
          </SummaryGrid>
        </Panel>
      </section>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="orders-hour-heading" className="lg:col-span-8">
          <Panel className="h-full">
            <PanelHeader
              id="orders-hour-heading"
              title="Orders by hour"
              description="All orders and completed orders, IST"
            />
            {data.has_data ? (
              <>
                <div className="mt-4 h-72 w-full min-w-0">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={hourly} margin={CHART_MARGIN}>
                      <CartesianGrid stroke={CHART_GRID} vertical={false} />
                      <XAxis
                        dataKey="short_label"
                        tick={AXIS_TICK}
                        tickLine={false}
                        axisLine={{ stroke: CHART_GRID }}
                        interval="preserveStartEnd"
                      />
                      <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                      <Tooltip
                        cursor={{ fill: CHART_CURSOR }}
                        content={({ active, payload }) => {
                          if (!active || !payload?.length) return null;
                          const pt = payload[0].payload;
                          return (
                            <OwnerChartTooltipCard
                              title={pt.label}
                              subtitle="Hourly volume (IST)"
                              rows={[
                                { label: "All orders", value: formatCount(pt.total_orders), color: CHART_NEUTRAL_LIGHT },
                                { label: "Completed", value: formatCount(pt.completed_orders), color: CHART_ACCENT },
                                { label: "Revenue", value: formatRupees(pt.revenue) },
                              ]}
                            />
                          );
                        }}
                      />
                      <Bar
                        dataKey="total_orders"
                        fill={CHART_NEUTRAL_LIGHT}
                        radius={[4, 4, 0, 0]}
                        maxBarSize={20}
                        isAnimationActive={false}
                      />
                      <Bar
                        dataKey="completed_orders"
                        fill={CHART_ACCENT}
                        radius={[4, 4, 0, 0]}
                        maxBarSize={20}
                        isAnimationActive={false}
                      />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
                <div className="mt-4 border-t border-neutral-200 pt-4">
                  <ChartLegendInline
                    items={[
                      { label: "All orders", color: CHART_NEUTRAL_LIGHT },
                      { label: "Completed", color: CHART_ACCENT },
                    ]}
                  />
                </div>
              </>
            ) : (
              <div className="mt-4">
                <EmptyState className="h-72" />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="orders-status-heading" className="lg:col-span-4">
          <Panel className="h-full">
            <PanelHeader id="orders-status-heading" title="Order status" description="Orders by lifecycle state" />
            {data.status_breakdown.length > 0 ? (
              <ul className="mt-2 divide-y divide-neutral-200">
                {data.status_breakdown.map((st) => (
                  <RankedRow
                    key={st.status}
                    title={sentenceCase(st.status)}
                    value={formatCount(st.count)}
                    pct={maxStatus > 0 ? Math.round((st.count / maxStatus) * 100) : 0}
                    highlight={st.count === maxStatus}
                  />
                ))}
              </ul>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>
      </div>

      <section aria-labelledby="orders-day-heading">
        <Panel>
          <PanelHeader id="orders-day-heading" title="Orders by day" description="Completed, cancelled and failed" />
          {data.has_data && data.orders_by_day.length > 0 ? (
            <div className="mt-4 max-h-80 overflow-auto">
              <table className="w-full text-sm tabular-nums">
                <TableHead
                  cols={[
                    { label: "Day" },
                    { label: "Completed", align: "right" },
                    { label: "Cancelled", align: "right" },
                    { label: "Failed", align: "right" },
                    { label: "Total", align: "right" },
                  ]}
                />
                <tbody className="divide-y divide-neutral-200">
                  {data.orders_by_day.map((d) => (
                    <tr key={d.date} className="h-10">
                      <th scope="row" className="text-left font-normal text-neutral-900">
                        {d.weekday}, {d.label}
                      </th>
                      <td className="text-right text-neutral-600">{formatCount(d.completed_orders)}</td>
                      <td className="text-right text-neutral-600">{formatCount(d.cancelled_orders)}</td>
                      <td className="text-right text-neutral-600">{formatCount(d.failed_orders)}</td>
                      <td className="text-right font-medium text-neutral-900">{formatCount(d.total_orders)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="mt-4">
              <EmptyState />
            </div>
          )}
        </Panel>
      </section>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Payments                                                            */
/* ------------------------------------------------------------------ */

const PaymentsSection: React.FC<{ data: OwnerPaymentsResponse }> = ({ data }) => {
  const s = data.summary;
  const r = data.reconciliation;
  const pendingFailed = r.pending_count + r.failed_count;
  const recTotal = r.matched_count + r.discrepancy_count + pendingFailed + r.unreconciled_count;
  const methodTotal = data.method_breakdown.reduce((sum, m) => sum + m.amount, 0) || 1;
  const maxMethod = Math.max(0, ...data.method_breakdown.map((m) => m.amount));

  /** Reconciliation segments: the accent marks discrepancies, the rest are neutral steps. */
  const segments = [
    { key: "matched", label: "Matched", count: r.matched_count, color: CHART_NEUTRAL },
    { key: "discrepancy", label: "Discrepancies", count: r.discrepancy_count, color: CHART_ACCENT },
    { key: "pending", label: "Pending or failed", count: pendingFailed, color: "#525252" },
    { key: "unreconciled", label: "Unreconciled", count: r.unreconciled_count, color: CHART_NEUTRAL_LIGHT },
  ];

  return (
    <div className="space-y-6">
      <section aria-labelledby="pay-summary-heading">
        <Panel>
          <PanelHeader id="pay-summary-heading" title="Payments" />
          <SummaryGrid
            statsClass="min-[480px]:grid-cols-2"
            lead={
              <LeadNumber
                label="Verified payment amount"
                value={formatRupees(s.total_verified_payment_amount)}
                sublabel={
                  s.total_successful_payments_count > 0
                    ? `${formatCount(s.total_successful_payments_count)} verified payments`
                    : "Deduplicated verified sales"
                }
                hasData={s.total_successful_payments_count > 0}
              />
            }
          >
            <Stat
              label="Successful Razorpay payments"
              value={formatCount(s.successful_razorpay_count)}
              sublabel={
                s.successful_razorpay_amount !== null
                  ? formatRupees(s.successful_razorpay_amount)
                  : "Online Razorpay captures"
              }
              hasData={s.successful_razorpay_count > 0}
            />
            <Stat
              label="Payment success rate"
              value={formatPercent(s.success_rate_percent)}
              sublabel="Confirmed vs failed attempts"
              hasData={s.success_rate_percent !== null}
            />
            <Stat
              label="Failed payments"
              value={formatCount(s.failed_payments_count)}
              sublabel={
                s.failed_payments_amount !== null
                  ? `${formatRupees(s.failed_payments_amount)}, not in revenue`
                  : "Not in revenue"
              }
              hasData={s.failed_payments_count > 0}
            />
            <Stat
              label="Pending payments"
              value={formatCount(s.pending_payments_count)}
              sublabel={
                s.pending_payments_amount !== null
                  ? `${formatRupees(s.pending_payments_amount)}, not in revenue`
                  : "Awaiting confirmation"
              }
              hasData={s.pending_payments_count > 0}
            />
          </SummaryGrid>
        </Panel>
      </section>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="recon-heading" className="lg:col-span-7">
          <Panel className="h-full">
            <PanelHeader
              id="recon-heading"
              title="Payment reconciliation"
              aside={
                s.duplicate_confirmed_records_excluded > 0 ? (
                  <p className="text-sm tabular-nums text-neutral-600">
                    {formatCount(s.duplicate_confirmed_records_excluded)} duplicate records excluded
                  </p>
                ) : null
              }
            />
            {data.has_data ? (
              <>
                {recTotal > 0 && (
                  <div className="mt-4 flex h-2 w-full overflow-hidden rounded bg-neutral-100">
                    {segments
                      .filter((seg) => seg.count > 0)
                      .map((seg) => (
                        <div
                          key={seg.key}
                          className="h-full border-r border-white last:border-r-0"
                          style={{ width: `${(seg.count / recTotal) * 100}%`, backgroundColor: seg.color }}
                          title={`${seg.label}: ${seg.count}`}
                        />
                      ))}
                  </div>
                )}
                <dl className="mt-6 grid grid-cols-2 gap-4">
                  {segments.map((seg) => (
                    <div key={seg.key} className="min-w-0">
                      <dt className="flex items-center gap-2 text-sm text-neutral-600">
                        <span className="h-2 w-2 shrink-0 rounded-sm" style={{ backgroundColor: seg.color }} />
                        <span className="truncate">{seg.label}</span>
                      </dt>
                      <dd className="mt-1 text-xl font-medium tabular-nums text-neutral-900">
                        {formatCount(seg.count)}
                      </dd>
                    </div>
                  ))}
                </dl>
              </>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="methods-heading" className="lg:col-span-5">
          <Panel className="h-full">
            <PanelHeader id="methods-heading" title="Verified payment methods" description="Share of verified amount" />
            {data.method_breakdown.length > 0 ? (
              <ul className="mt-2 divide-y divide-neutral-200">
                {data.method_breakdown.map((m) => {
                  const share = Math.round((m.amount / methodTotal) * 100);
                  return (
                    <RankedRow
                      key={m.method}
                      title={sentenceCase(m.method)}
                      value={formatRupees(m.amount)}
                      valueSub={`${formatCount(m.count)} payments, ${share}%`}
                      pct={share}
                      highlight={m.amount === maxMethod}
                    />
                  );
                })}
              </ul>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Operations                                                          */
/* ------------------------------------------------------------------ */

const OperationsSection: React.FC<{ data: OwnerOperationsResponse }> = ({ data }) => {
  const pt = data.processing_time;
  const peak = data.peak_hour_demand;
  const counterColor = (idx: number) => (idx === 0 ? CHART_ACCENT : CHART_NEUTRAL_STEPS[(idx - 1) % CHART_NEUTRAL_STEPS.length]);

  return (
    <div className="space-y-6">
      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="peak-demand-heading" className="lg:col-span-8">
          <Panel className="h-full">
            <PanelHeader
              id="peak-demand-heading"
              title="Peak-hour demand"
              description="Paid orders per hour, IST"
              aside={
                peak.peak_hour_label ? (
                  <p className="text-sm tabular-nums text-neutral-600">Peak {peak.peak_hour_label}</p>
                ) : null
              }
            />
            {peak.has_data ? (
              <div className="mt-4 h-72 w-full min-w-0">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={peak.hourly_demand} margin={CHART_MARGIN}>
                    <CartesianGrid stroke={CHART_GRID} vertical={false} />
                    <XAxis
                      dataKey="short_label"
                      tick={AXIS_TICK}
                      tickLine={false}
                      axisLine={{ stroke: CHART_GRID }}
                      interval="preserveStartEnd"
                    />
                    <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                    <Tooltip
                      cursor={{ fill: CHART_CURSOR }}
                      content={({ active, payload }) => {
                        if (!active || !payload?.length) return null;
                        const p = payload[0].payload;
                        const isPeak = p.label === peak.peak_hour_label;
                        return (
                          <OwnerChartTooltipCard
                            title={p.label}
                            subtitle={isPeak ? "Peak hour" : "Hourly demand (IST)"}
                            rows={[
                              {
                                label: "Paid orders",
                                value: formatCount(p.orders_count),
                                color: isPeak ? CHART_ACCENT : CHART_NEUTRAL_LIGHT,
                              },
                            ]}
                          />
                        );
                      }}
                    />
                    <Bar dataKey="orders_count" radius={[4, 4, 0, 0]} maxBarSize={24} isAnimationActive={false}>
                      {peak.hourly_demand.map((entry) => (
                        <Cell
                          key={entry.hour}
                          fill={entry.label === peak.peak_hour_label ? CHART_ACCENT : CHART_NEUTRAL_LIGHT}
                        />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="mt-4">
                <EmptyState className="h-72" />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="timing-heading" className="lg:col-span-4">
          <Panel className="h-full">
            <PanelHeader id="timing-heading" title="Timing and peaks" />
            <dl className="mt-2 divide-y divide-neutral-200">
              <MetricRow
                label="Average kitchen prep time"
                value={formatMinutes(pt.avg_prep_minutes)}
                sublabel={
                  pt.prep_sample_size > 0
                    ? `From ${formatCount(pt.prep_sample_size)} timed orders`
                    : "Needs confirmed and ready timestamps"
                }
                hasData={pt.avg_prep_minutes !== null}
              />
              <MetricRow
                label="Average full pickup time"
                value={formatMinutes(pt.avg_fulfillment_minutes)}
                sublabel={
                  pt.fulfillment_sample_size > 0
                    ? `From ${formatCount(pt.fulfillment_sample_size)} completed orders`
                    : "Needs confirmed and collected timestamps"
                }
                hasData={pt.avg_fulfillment_minutes !== null}
              />
              <MetricRow
                label="Peak hour"
                value={peak.peak_hour_label || NO_DATA_LABEL}
                sublabel={peak.has_data ? `${formatCount(peak.peak_hour_orders)} orders` : undefined}
                hasData={peak.has_data}
              />
              <MetricRow
                label="Busiest 2-hour window"
                value={peak.busiest_window_label || NO_DATA_LABEL}
                hasData={Boolean(peak.busiest_window_label)}
              />
            </dl>
          </Panel>
        </section>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="counters-heading" className="lg:col-span-7">
          <Panel className="h-full">
            <PanelHeader
              id="counters-heading"
              title="Orders by counter"
              description="Workload across the two pickup counters"
            />
            {data.counters.length > 0 ? (
              <>
                {data.counters.length === 2 && data.counters.some((c) => c.orders_count > 0) && (
                  <div className="mt-4 flex h-2 w-full overflow-hidden rounded bg-neutral-100">
                    {data.counters.map((c, idx) => (
                      <div
                        key={c.counter_id}
                        className="h-full border-r border-white last:border-r-0"
                        style={{ width: `${c.share_percent ?? 0}%`, backgroundColor: counterColor(idx) }}
                      />
                    ))}
                  </div>
                )}
                <div className="mt-4 overflow-x-auto">
                  <table className="w-full text-sm tabular-nums">
                    <TableHead
                      cols={[
                        { label: "Counter" },
                        { label: "Orders", align: "right" },
                        { label: "Share", align: "right" },
                        { label: "Revenue", align: "right" },
                        { label: "Avg prep", align: "right" },
                      ]}
                    />
                    <tbody className="divide-y divide-neutral-200">
                      {data.counters.map((c, idx) => (
                        <tr key={c.counter_id} className="h-12">
                          <th scope="row" className="text-left font-normal">
                            <span className="flex items-center gap-2">
                              <span
                                className="h-2 w-2 shrink-0 rounded-sm"
                                style={{ backgroundColor: counterColor(idx) }}
                              />
                              <span className="min-w-0">
                                <span className="block truncate font-medium text-neutral-900">{c.counter_name}</span>
                                <span className="block truncate text-xs text-neutral-500">{c.counter_code}</span>
                              </span>
                            </span>
                          </th>
                          <td className="text-right text-neutral-900">{formatCount(c.orders_count)}</td>
                          <td className="text-right text-neutral-600">{formatPercent(c.share_percent)}</td>
                          <td className="text-right text-neutral-600">
                            {c.orders_count > 0 ? formatRupees(c.revenue) : NO_DATA_LABEL}
                          </td>
                          <td className="text-right text-neutral-600">{formatMinutes(c.avg_prep_minutes)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="daily-orders-heading" className="lg:col-span-5">
          <Panel className="h-full">
            <PanelHeader id="daily-orders-heading" title="Daily orders" description="Paid, completed and delayed" />
            {data.has_data && data.daily_order_trends.length > 0 ? (
              <div className="mt-4 max-h-80 overflow-auto">
                <table className="w-full text-sm tabular-nums">
                  <TableHead
                    cols={[
                      { label: "Day" },
                      { label: "Paid", align: "right" },
                      { label: "Completed", align: "right" },
                      { label: "Delayed", align: "right" },
                    ]}
                  />
                  <tbody className="divide-y divide-neutral-200">
                    {data.daily_order_trends.map((d) => (
                      <tr key={d.date} className="h-10">
                        <th scope="row" className="text-left font-normal text-neutral-900">
                          {d.weekday}, {d.label}
                        </th>
                        <td className="text-right text-neutral-900">{formatCount(d.orders_count)}</td>
                        <td className="text-right text-neutral-600">{formatCount(d.completed_orders)}</td>
                        <td className="text-right text-neutral-600">{formatCount(d.delayed_orders)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <div className="mt-4">
                <EmptyState />
              </div>
            )}
          </Panel>
        </section>
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Advanced                                                            */
/* ------------------------------------------------------------------ */

const AdvancedSection: React.FC<{ data: OwnerAdvancedResponse }> = ({ data }) => {
  const cust = data.customer_activity;
  const inv = data.inventory_trends;
  const waste = data.waste_analysis;

  return (
    <div className="space-y-6">
      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="daily-customers-heading" className="lg:col-span-8">
          <Panel className="h-full">
            <PanelHeader
              id="daily-customers-heading"
              title="Daily active customers"
              description="Anonymized. No personal details are shown."
            />
            {cust.has_data ? (
              <div className="mt-4 h-72 w-full min-w-0">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={cust.daily_active_customers} margin={CHART_MARGIN}>
                    <CartesianGrid stroke={CHART_GRID} vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={AXIS_TICK}
                      tickLine={false}
                      axisLine={{ stroke: CHART_GRID }}
                      interval="preserveStartEnd"
                    />
                    <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                    <Tooltip
                      cursor={{ fill: CHART_CURSOR }}
                      content={({ active, payload }) => {
                        if (!active || !payload?.length) return null;
                        const p = payload[0].payload;
                        return (
                          <OwnerChartTooltipCard
                            title={p.label}
                            subtitle="Customers who ordered"
                            rows={[
                              { label: "Active customers", value: formatCount(p.active_customers), color: CHART_ACCENT },
                            ]}
                          />
                        );
                      }}
                    />
                    <Bar
                      dataKey="active_customers"
                      fill={CHART_ACCENT}
                      radius={[4, 4, 0, 0]}
                      maxBarSize={24}
                      isAnimationActive={false}
                    />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="mt-4">
                <EmptyState className="h-72" />
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="customers-heading" className="lg:col-span-4">
          <Panel className="h-full">
            <PanelHeader id="customers-heading" title="Customer activity" />
            <dl className="mt-2 divide-y divide-neutral-200">
              <MetricRow
                label="Active customers"
                value={formatCount(cust.active_registered_customers)}
                sublabel={`${formatCount(cust.guest_orders_count)} guest orders`}
                hasData={cust.has_data}
              />
              <MetricRow
                label="New and returning"
                value={`${formatCount(cust.new_customers)} / ${formatCount(cust.returning_customers)}`}
                sublabel="First-time / prior buyers"
                hasData={cust.active_registered_customers > 0}
              />
              <MetricRow
                label="Repeat order rate"
                value={formatPercent(cust.repeat_rate_percent)}
                sublabel={`${formatCount(cust.repeat_customers_in_period)} ordered 2+ times`}
                hasData={cust.repeat_rate_percent !== null}
              />
              <MetricRow
                label="Average orders per customer"
                value={cust.avg_orders_per_customer !== null ? String(cust.avg_orders_per_customer) : NO_DATA_LABEL}
                hasData={cust.avg_orders_per_customer !== null}
              />
            </dl>
          </Panel>
        </section>
      </div>

      <div className="grid gap-6 lg:grid-cols-12">
        <section aria-labelledby="inventory-heading" className="lg:col-span-5">
          <Panel className="h-full">
            <PanelHeader id="inventory-heading" title="Inventory" description="Stock value, alerts and consumption" />
            <div className="mt-4 grid grid-cols-1 gap-4 min-[480px]:grid-cols-2">
              <Stat
                label="Stock valuation"
                value={formatRupees(inv.total_stock_valuation)}
                sublabel={`${formatCount(inv.total_tracked_ingredients)} ingredients tracked`}
                hasData={inv.has_data}
              />
              <Stat
                label="Low stock / expiring"
                value={`${formatCount(inv.low_stock_count)} / ${formatCount(inv.expiring_soon_batches)}`}
                sublabel={`${formatCount(inv.expired_batches)} expired batches`}
                hasData={inv.has_data}
              />
            </div>
            {inv.low_stock_items.length > 0 && (
              <div className="mt-6 border-t border-neutral-200 pt-4">
                <h3 className="text-sm text-neutral-600">Low-stock watchlist</h3>
                <ul className="mt-2 divide-y divide-neutral-200">
                  {inv.low_stock_items.slice(0, 5).map((item) => (
                    <li key={item.ingredient_name} className="flex h-10 items-center justify-between gap-4 text-sm">
                      <span className="min-w-0 truncate text-neutral-900">{item.ingredient_name}</span>
                      <span className="shrink-0 tabular-nums text-neutral-600">
                        {item.current_quantity} / {item.reorder_level} {item.unit}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Panel>
        </section>

        <section aria-labelledby="waste-heading" className="lg:col-span-7">
          <Panel className="h-full">
            <PanelHeader id="waste-heading" title="Waste" description="Recorded waste events and estimated cost" />
            <div className="mt-4 grid grid-cols-1 gap-4 min-[480px]:grid-cols-2">
              <Stat
                label="Estimated waste cost"
                value={formatRupees(waste.estimated_waste_cost)}
                sublabel={`${formatCount(waste.total_waste_events)} recorded events`}
                hasData={waste.has_data}
              />
              <Stat
                label="Food / ingredient wasted"
                value={`${formatCount(waste.prepared_food_wasted_portions)} / ${waste.ingredient_wasted_quantity}`}
                sublabel="Prepared portions / ingredient units"
                hasData={waste.has_data}
              />
            </div>
            <div className="mt-6 border-t border-neutral-200 pt-4">
              {waste.top_wasted_items.length > 0 ? (
                <>
                  <h3 className="text-sm text-neutral-600">Most wasted items</h3>
                  <ul className="mt-2 divide-y divide-neutral-200">
                    {waste.top_wasted_items.slice(0, 5).map((w) => (
                      <li
                        key={`${w.source_type}-${w.item_name}`}
                        className="flex h-10 items-center justify-between gap-4 text-sm"
                      >
                        <span className="min-w-0 truncate text-neutral-900">{w.item_name}</span>
                        <span className="shrink-0 tabular-nums text-neutral-600">
                          {formatRupees(Number(w.estimated_loss))} ({w.total_quantity} {w.unit})
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              ) : (
                <EmptyState message="No waste events recorded in this period" className="h-32" showHint={false} />
              )}
            </div>
          </Panel>
        </section>
      </div>

      <section aria-labelledby="forecast-heading">
        <Panel>
          <PanelHeader
            id="forecast-heading"
            title="Demand forecast"
            description="Based on verified past orders. Needs at least 7 sales days."
          />
          <div className="mt-4 grid gap-x-6 gap-y-6 md:grid-cols-2">
            {data.demand_forecasting.map((fc) => (
              <div key={fc.canteen_name} className="min-w-0 border-t border-neutral-200 pt-4">
                <div className="flex items-baseline justify-between gap-4">
                  <h3 className="truncate text-sm font-medium text-neutral-900">{fc.canteen_name}</h3>
                  <span className="shrink-0 text-xs text-neutral-500">
                    {fc.status === "ok"
                      ? sentenceCase(fc.active_model?.algorithm || "Active model")
                      : "Collecting history"}
                  </span>
                </div>
                {fc.status === "ok" && fc.next_day_top_items.length > 0 ? (
                  <ul className="mt-2 divide-y divide-neutral-200">
                    {fc.next_day_top_items.map((item) => (
                      <li
                        key={item.food_item_name}
                        className="flex h-10 items-center justify-between gap-4 text-sm"
                      >
                        <span className="min-w-0 truncate text-neutral-900">{item.food_item_name}</span>
                        <span className="shrink-0 tabular-nums text-neutral-600">
                          ~{item.predicted_quantity} predicted
                          {item.recommended_prep_quantity ? ` (prep ${item.recommended_prep_quantity})` : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-2 text-sm text-neutral-600">
                    {fc.message ||
                      `Not enough history yet (${fc.historical_days_available ?? 0} of ${
                        fc.minimum_required_days ?? 7
                      } sales days).`}
                  </p>
                )}
              </div>
            ))}
          </div>
        </Panel>
      </section>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Page                                                                */
/* ------------------------------------------------------------------ */

const iconButton = cn(
  "inline-flex h-8 items-center gap-2 rounded-lg border border-neutral-200 bg-white px-3 text-xs text-neutral-900 transition-colors hover:bg-neutral-100 disabled:opacity-50",
  FOCUS
);

const dateInput = cn(
  "h-10 w-full rounded-lg border border-neutral-300 bg-white px-3 text-sm tabular-nums text-neutral-900",
  FOCUS
);

export const OwnerDetailedAnalyticsPage: React.FC = () => {
  const [section, setSection] = useState<AnalyticsSection>("revenue");
  const [preset, setPreset] = useState<OwnerDatePreset>("last_7_days");
  const [draftStart, setDraftStart] = useState("");
  const [draftEnd, setDraftEnd] = useState("");
  const [appliedCustom, setAppliedCustom] = useState<{ start: string; end: string } | null>(null);
  const [customError, setCustomError] = useState<string | null>(null);
  const [granularity, setGranularity] = useState<RevenueGranularity>("daily");
  const [focusedProduct, setFocusedProduct] = useState<string | null>(null);
  const [exporting, setExporting] = useState<"pdf" | "excel" | null>(null);

  const buildQueryParams = () => {
    const params = new URLSearchParams();
    if (preset === "custom" && appliedCustom) {
      params.set("preset", "custom");
      params.set("start_date", appliedCustom.start);
      params.set("end_date", appliedCustom.end);
    } else if (preset !== "custom") {
      params.set("preset", preset);
    }
    return params.toString();
  };

  const queryReady = preset !== "custom" || Boolean(appliedCustom);
  const filterKey =
    preset === "custom" ? `custom:${appliedCustom?.start || ""}:${appliedCustom?.end || ""}` : preset;

  const salesQuery = useQuery<OwnerSalesResponse>({
    queryKey: ["owner-analytics-sales", filterKey],
    enabled: queryReady && section === "revenue",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/sales?${buildQueryParams()}`)).data,
  });

  const productsQuery = useQuery<OwnerProductsResponse>({
    queryKey: ["owner-analytics-products", filterKey],
    enabled: queryReady && section === "products",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/products?${buildQueryParams()}`)).data,
  });

  const ordersQuery = useQuery<OwnerOrdersResponse>({
    queryKey: ["owner-analytics-orders", filterKey],
    enabled: queryReady && section === "orders",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/orders?${buildQueryParams()}`)).data,
  });

  const paymentsQuery = useQuery<OwnerPaymentsResponse>({
    queryKey: ["owner-analytics-payments", filterKey],
    enabled: queryReady && section === "payments",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/payments?${buildQueryParams()}`)).data,
  });

  const opsQuery = useQuery<OwnerOperationsResponse>({
    queryKey: ["owner-analytics-operations", filterKey],
    enabled: queryReady && section === "operations",
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get(`/analytics/operations?${buildQueryParams()}`)).data,
  });

  const advancedQuery = useQuery<OwnerAdvancedResponse>({
    queryKey: ["owner-analytics-advanced", filterKey],
    enabled: queryReady && section === "advanced",
    staleTime: 20_000,
    queryFn: async () => (await ownerApi.get(`/analytics/advanced?${buildQueryParams()}`)).data,
  });

  const handleExport = async (kind: "pdf" | "excel") => {
    setExporting(kind);
    try {
      const qs = buildQueryParams();
      const res = await ownerApi.get(`/analytics/export/${kind}${qs ? `?${qs}` : ""}`, { responseType: "blob" });
      const blob = new Blob([res.data], {
        type:
          kind === "pdf"
            ? "application/pdf"
            : "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `collegebites-owner-analytics-${filterKey.replace(/:/g, "-")}.${kind === "pdf" ? "pdf" : "xlsx"}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      setExporting(null);
    }
  };

  const activeQuery =
    section === "revenue"
      ? salesQuery
      : section === "products"
      ? productsQuery
      : section === "orders"
      ? ordersQuery
      : section === "payments"
      ? paymentsQuery
      : section === "operations"
      ? opsQuery
      : advancedQuery;

  const handleApplyCustomRange = (e: React.FormEvent) => {
    e.preventDefault();
    setCustomError(null);
    if (!draftStart || !draftEnd) {
      setCustomError("Select both a start and an end date.");
      return;
    }
    if (draftEnd < draftStart) {
      setCustomError("The end date can't be earlier than the start date.");
      return;
    }
    setAppliedCustom({ start: draftStart, end: draftEnd });
  };

  const activePeriod = activeQuery.data?.period;
  const presetLabel = DATE_PRESETS.find((p) => p.id === preset)?.label ?? "Date range";

  return (
    <OwnerLayout
      title="Detailed analytics"
      subtitle={
        activePeriod
          ? `${activePeriod.days_count} ${activePeriod.days_count === 1 ? "day" : "days"}, IST`
          : "Date range in IST"
      }
      backTo="/owner"
      onRefresh={() => void activeQuery.refetch()}
      isRefreshing={activeQuery.isFetching}
    >
      <div className="space-y-6">
        {/* Page title: the period being reported */}
        <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
          <div>
            <h1 className="text-xl font-medium text-neutral-900">
              {activePeriod
                ? `${formatIstDateLabel(activePeriod.start_date)} – ${formatIstDateLabel(activePeriod.end_date)}`
                : presetLabel}
            </h1>
            <p className="mt-1 text-sm text-neutral-500">
              Verified payments only. Cancelled and failed orders are excluded.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={!queryReady || exporting !== null}
              onClick={() => void handleExport("pdf")}
              className={iconButton}
            >
              <Download size={14} strokeWidth={1.5} aria-hidden="true" />
              {exporting === "pdf" ? "Exporting..." : "PDF"}
            </button>
            <button
              type="button"
              disabled={!queryReady || exporting !== null}
              onClick={() => void handleExport("excel")}
              className={iconButton}
            >
              <FileSpreadsheet size={14} strokeWidth={1.5} aria-hidden="true" />
              {exporting === "excel" ? "Exporting..." : "Excel"}
            </button>
          </div>
        </header>

        {/* Date range */}
        <Panel>
          <div className="text-sm text-neutral-600" id="date-range-label">
            Date range (IST)
          </div>
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-labelledby="date-range-label">
            {DATE_PRESETS.map((p) => {
              const selected = preset === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => {
                    setPreset(p.id);
                    setCustomError(null);
                  }}
                  className={cn(
                    "h-10 rounded-lg border px-3 text-sm transition-colors",
                    FOCUS,
                    selected
                      ? "border-brand-600 bg-brand-600 font-medium text-white"
                      : "border-neutral-200 bg-white text-neutral-900 hover:bg-neutral-100"
                  )}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          {preset === "custom" && (
            <form
              onSubmit={handleApplyCustomRange}
              className="mt-4 grid grid-cols-1 gap-4 border-t border-neutral-200 pt-4 sm:grid-cols-3"
            >
              <div>
                <label htmlFor="owner-start-date" className="mb-1 block text-sm text-neutral-600">
                  From date
                </label>
                <input
                  id="owner-start-date"
                  type="date"
                  value={draftStart}
                  onChange={(e) => setDraftStart(e.target.value)}
                  className={dateInput}
                />
              </div>
              <div>
                <label htmlFor="owner-end-date" className="mb-1 block text-sm text-neutral-600">
                  To date
                </label>
                <input
                  id="owner-end-date"
                  type="date"
                  value={draftEnd}
                  onChange={(e) => setDraftEnd(e.target.value)}
                  className={dateInput}
                />
              </div>
              <div className="flex items-end">
                <button
                  type="submit"
                  className={cn(
                    "h-10 w-full rounded-lg bg-brand-600 px-4 text-sm font-medium text-white transition-colors hover:bg-brand-700",
                    FOCUS
                  )}
                >
                  Apply
                </button>
              </div>
              {customError ? (
                <p role="alert" className="text-sm text-brand-600 sm:col-span-3">
                  {customError}
                </p>
              ) : null}
            </form>
          )}
        </Panel>

        {/* Section switcher */}
        <nav
          aria-label="Analytics categories"
          className="grid grid-cols-2 gap-2 min-[420px]:grid-cols-3 sm:grid-cols-6"
        >
          {SECTIONS.map((s) => {
            const Icon = s.icon;
            const active = section === s.id;
            return (
              <button
                key={s.id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => {
                  setSection(s.id);
                  setFocusedProduct(null);
                }}
                className={cn(
                  "flex h-11 items-center justify-center gap-2 rounded-lg border px-3 text-sm transition-colors",
                  FOCUS,
                  active
                    ? "border-neutral-300 bg-neutral-100 font-medium text-neutral-900"
                    : "border-neutral-200 bg-white text-neutral-600 hover:bg-neutral-100 hover:text-neutral-900"
                )}
              >
                <Icon size={16} strokeWidth={1.5} className="shrink-0" aria-hidden="true" />
                <span className="truncate">{s.label}</span>
              </button>
            );
          })}
        </nav>

        {!queryReady ? (
          <Panel className="text-center">
            <p className="text-sm text-neutral-600">Choose a start and end date above, then select Apply.</p>
          </Panel>
        ) : activeQuery.isLoading ? (
          <div className="space-y-6" aria-busy="true" aria-label="Loading analytics">
            <Panel className="space-y-4">
              <SkeletonBlock className="h-4 w-20" />
              <SkeletonBlock className="h-12 w-full" />
            </Panel>
            <Panel>
              <SkeletonBlock className="h-72 w-full" />
            </Panel>
          </div>
        ) : activeQuery.error ? (
          <Panel className="text-center">
            <AlertTriangle size={16} strokeWidth={1.5} className="mx-auto text-brand-600" aria-hidden="true" />
            <h2 className="mt-3 text-base font-medium text-neutral-900">Couldn&apos;t load this section</h2>
            <p className="mt-1 text-sm text-neutral-600">
              {getApiError(activeQuery.error, "Check your connection and try again.")}
            </p>
            <button
              type="button"
              onClick={() => void activeQuery.refetch()}
              className={cn(
                "mt-4 inline-flex h-10 items-center justify-center rounded-lg bg-brand-600 px-4 text-sm font-medium text-white transition-colors hover:bg-brand-700",
                FOCUS
              )}
            >
              Try again
            </button>
          </Panel>
        ) : (
          <div key={section} className="animate-fade-in motion-reduce:animate-none">
            {section === "revenue" && salesQuery.data && (
              <RevenueSection
                data={salesQuery.data}
                granularity={granularity}
                onGranularityChange={setGranularity}
              />
            )}
            {section === "products" && productsQuery.data && (
              <ProductsSection
                data={productsQuery.data}
                focusedProduct={focusedProduct}
                onFocusProduct={setFocusedProduct}
              />
            )}
            {section === "orders" && ordersQuery.data && <OrdersSection data={ordersQuery.data} />}
            {section === "payments" && paymentsQuery.data && <PaymentsSection data={paymentsQuery.data} />}
            {section === "operations" && opsQuery.data && <OperationsSection data={opsQuery.data} />}
            {section === "advanced" && advancedQuery.data && <AdvancedSection data={advancedQuery.data} />}
          </div>
        )}
      </div>
    </OwnerLayout>
  );
};
