import React, { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock,
  CreditCard,
  Download,
  FileSpreadsheet,
  Package,
  ShoppingBag,
  Sparkles,
  TrendingDown,
  TrendingUp,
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
  Pie,
  PieChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getApiError, ownerApi } from "../../api/client";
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
  ChartLegendInline,
  OWNER_CHART_PALETTE,
  OwnerChartTooltipCard,
} from "./OwnerChartPrimitives";
import {
  NO_DATA_LABEL,
  formatCompactINR,
  formatCount,
  formatINR,
  formatIstDateLabel,
  formatMinutes,
  formatPercent,
} from "./OwnerFormatters";
import { OwnerLayout } from "./OwnerLayout";

type AnalyticsSection = "revenue" | "products" | "orders" | "payments" | "operations" | "advanced";
type RevenueGranularity = "daily" | "weekly" | "monthly";

const DATE_PRESETS: { id: OwnerDatePreset; label: string }[] = [
  { id: "today", label: "Today" },
  { id: "yesterday", label: "Yesterday" },
  { id: "last_7_days", label: "Last 7 Days" },
  { id: "last_30_days", label: "Last 30 Days" },
  { id: "this_month", label: "This Month" },
  { id: "custom", label: "Custom" },
];

const SECTIONS: { id: AnalyticsSection; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "revenue", label: "Revenue", icon: BarChart3 },
  { id: "products", label: "Products", icon: Package },
  { id: "orders", label: "Orders", icon: ShoppingBag },
  { id: "payments", label: "Payments", icon: CreditCard },
  { id: "operations", label: "Operations", icon: Activity },
  { id: "advanced", label: "Advanced", icon: Sparkles },
];

const EmptyBlock: React.FC<{ message?: string }> = ({ message = NO_DATA_LABEL }) => (
  <div className="flex min-h-[180px] w-full flex-col items-center justify-center rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-4 py-6 text-center">
    <p className="text-sm font-bold text-slate-500">{message}</p>
    <p className="mt-1 text-xs text-slate-400">No verified database records found for this filter.</p>
  </div>
);

const StatTile: React.FC<{
  label: string;
  value: string;
  sublabel?: string;
  hasData?: boolean;
  tone?: "neutral" | "green" | "red" | "amber";
}> = ({ label, value, sublabel, hasData = true, tone = "neutral" }) => {
  const cls =
    tone === "green"
      ? "border-emerald-200 bg-emerald-50/60"
      : tone === "red"
      ? "border-red-200 bg-red-50/70"
      : tone === "amber"
      ? "border-amber-200 bg-amber-50/70"
      : "border-slate-200/90 bg-white";

  const valCls = !hasData
    ? "text-sm sm:text-base text-slate-400"
    : tone === "green"
    ? "text-lg sm:text-2xl text-emerald-800"
    : tone === "red"
    ? "text-lg sm:text-2xl text-red-700"
    : tone === "amber"
    ? "text-lg sm:text-2xl text-amber-800"
    : "text-lg sm:text-2xl text-slate-900";

  return (
    <div className={`min-w-0 rounded-2xl border p-3.5 sm:p-4 shadow-sm ${cls}`}>
      <div className="text-[11px] sm:text-xs font-bold text-slate-600">{label}</div>
      <div className={`mt-1.5 truncate font-extrabold tracking-tight ${valCls}`}>
        {hasData ? value : NO_DATA_LABEL}
      </div>
      {sublabel ? <div className="mt-1 truncate text-[11px] font-medium text-slate-500">{sublabel}</div> : null}
    </div>
  );
};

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

  const revenueSeries = useMemo(() => {
    if (!salesQuery.data) return [];
    return granularity === "daily"
      ? salesQuery.data.daily_revenue
      : granularity === "weekly"
      ? salesQuery.data.weekly_revenue
      : salesQuery.data.monthly_revenue;
  }, [salesQuery.data, granularity]);

  const revenueAvg = useMemo(() => {
    if (!revenueSeries.length) return 0;
    const total = revenueSeries.reduce((s, r) => s + r.revenue, 0);
    return total / revenueSeries.length;
  }, [revenueSeries]);

  const handleApplyCustomRange = (e: React.FormEvent) => {
    e.preventDefault();
    setCustomError(null);
    if (!draftStart || !draftEnd) {
      setCustomError("Please select both From and To dates.");
      return;
    }
    if (draftEnd < draftStart) {
      setCustomError("End date cannot be earlier than start date.");
      return;
    }
    setAppliedCustom({ start: draftStart, end: draftEnd });
  };

  const activePeriod = activeQuery.data?.period;

  return (
    <OwnerLayout
      title="Detailed Analytics"
      subtitle={
        activePeriod
          ? `${formatIstDateLabel(activePeriod.start_date)} – ${formatIstDateLabel(activePeriod.end_date)}`
          : "Filter by date range (IST)"
      }
      backTo="/owner"
      onRefresh={() => void activeQuery.refetch()}
      isRefreshing={activeQuery.isFetching}
    >
      <div className="space-y-4">
        {/* Date Filters Card */}
        <section className="rounded-2xl border border-slate-200/90 bg-white p-3.5 sm:p-4 shadow-sm space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-extrabold uppercase tracking-wider text-slate-500">
                Date Filter (IST)
              </span>
              {activePeriod ? (
                <span className="text-[11px] font-semibold text-slate-500">
                  • {activePeriod.days_count} {activePeriod.days_count === 1 ? "day" : "days"}
                </span>
              ) : null}
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                disabled={!queryReady || exporting !== null}
                onClick={() => void handleExport("pdf")}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-[11px] font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <Download className="h-3.5 w-3.5" />
                {exporting === "pdf" ? "Exporting..." : "Export PDF"}
              </button>
              <button
                type="button"
                disabled={!queryReady || exporting !== null}
                onClick={() => void handleExport("excel")}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 text-[11px] font-bold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <FileSpreadsheet className="h-3.5 w-3.5" />
                {exporting === "excel" ? "Exporting..." : "Export Excel"}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {DATE_PRESETS.map((p) => {
              const selected = preset === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => {
                    setPreset(p.id);
                    setCustomError(null);
                  }}
                  className={`min-h-[38px] rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                    selected
                      ? "bg-[#76010d] text-white shadow-sm"
                      : "border border-slate-200 bg-slate-50 text-slate-700 hover:border-[#76010d]/30 hover:bg-[#fdf8f0]"
                  }`}
                >
                  {p.label}
                </button>
              );
            })}
          </div>

          {preset === "custom" && (
            <form
              onSubmit={handleApplyCustomRange}
              className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 border-t border-slate-100 pt-3"
            >
              <div>
                <label htmlFor="owner-start-date" className="mb-1 block text-[11px] font-bold text-slate-600">
                  From Date
                </label>
                <input
                  id="owner-start-date"
                  type="date"
                  value={draftStart}
                  onChange={(e) => setDraftStart(e.target.value)}
                  className="h-10 w-full rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-900 focus:border-[#76010d] focus:outline-none"
                />
              </div>
              <div>
                <label htmlFor="owner-end-date" className="mb-1 block text-[11px] font-bold text-slate-600">
                  To Date
                </label>
                <input
                  id="owner-end-date"
                  type="date"
                  value={draftEnd}
                  onChange={(e) => setDraftEnd(e.target.value)}
                  className="h-10 w-full rounded-xl border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-900 focus:border-[#76010d] focus:outline-none"
                />
              </div>
              <div className="flex items-end">
                <button
                  type="submit"
                  className="h-10 w-full rounded-xl bg-[#380106] px-4 text-xs font-extrabold text-white transition hover:bg-[#76010d]"
                >
                  Apply Date Range
                </button>
              </div>
              {customError ? (
                <div className="sm:col-span-3 text-xs font-semibold text-red-600">{customError}</div>
              ) : null}
            </form>
          )}
        </section>

        {/* Compact Section Switcher */}
        <nav aria-label="Analytics categories" className="grid grid-cols-2 min-[420px]:grid-cols-3 sm:grid-cols-6 gap-2">
          {SECTIONS.map((s) => {
            const Icon = s.icon;
            const active = section === s.id;
            return (
              <button
                key={s.id}
                type="button"
                onClick={() => {
                  setSection(s.id);
                  setFocusedProduct(null);
                }}
                className={`flex min-h-[44px] items-center justify-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-extrabold transition ${
                  active
                    ? "border-[#76010d] bg-[#76010d] text-white shadow-sm"
                    : "border-slate-200 bg-white text-slate-700 hover:border-[#76010d]/30 hover:bg-[#fdf8f0]"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{s.label}</span>
              </button>
            );
          })}
        </nav>

        {!queryReady ? (
          <div className="rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-sm">
            <p className="text-sm font-bold text-slate-700">Select a custom start and end date above, then tap Apply.</p>
          </div>
        ) : activeQuery.isLoading ? (
          <div className="space-y-3 animate-pulse">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
              {Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="h-24 rounded-2xl bg-white border border-slate-200" />
              ))}
            </div>
            <div className="h-60 rounded-2xl bg-white border border-slate-200" />
          </div>
        ) : activeQuery.error ? (
          <div className="rounded-2xl border border-red-200 bg-white p-6 text-center shadow-sm">
            <AlertTriangle className="mx-auto h-7 w-7 text-red-600" />
            <p className="mt-2 text-sm font-bold text-slate-900">
              {getApiError(activeQuery.error, "Unable to load this analytics section.")}
            </p>
            <button
              type="button"
              onClick={() => void activeQuery.refetch()}
              className="mt-3 rounded-xl bg-[#76010d] px-4 py-2 text-xs font-bold text-white"
            >
              Retry
            </button>
          </div>
        ) : (
          <>
            {/* ================= 1. REVENUE ANALYTICS ================= */}
            {section === "revenue" && salesQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-4 gap-3">
                  <StatTile
                    label="Verified Revenue"
                    value={formatINR(salesQuery.data.summary.total_revenue)}
                    sublabel={
                      salesQuery.data.has_data
                        ? `${formatCount(salesQuery.data.summary.total_verified_orders)} verified paid orders`
                        : "Selected date range"
                    }
                    hasData={salesQuery.data.has_data}
                  />
                  <StatTile
                    label="Average Order Value"
                    value={formatINR(salesQuery.data.summary.average_order_value)}
                    hasData={salesQuery.data.summary.average_order_value !== null}
                  />
                  <StatTile
                    label="Previous Period Sales"
                    value={formatINR(salesQuery.data.period_comparison.previous_revenue)}
                    sublabel={`${formatIstDateLabel(salesQuery.data.period.previous_start_date)} – ${formatIstDateLabel(
                      salesQuery.data.period.previous_end_date
                    )}`}
                    hasData={salesQuery.data.period_comparison.has_comparison_data}
                  />
                  <StatTile
                    label="Period Comparison"
                    value={formatPercent(salesQuery.data.period_comparison.revenue_change_percent, true)}
                    sublabel={
                      salesQuery.data.period_comparison.revenue_change_percent !== null &&
                      salesQuery.data.period_comparison.revenue_change_amount !== null
                        ? `${salesQuery.data.period_comparison.revenue_change_amount >= 0 ? "+" : "-"}${formatINR(
                            Math.abs(salesQuery.data.period_comparison.revenue_change_amount)
                          )} vs prior period`
                        : "Requires prior period sales"
                    }
                    hasData={salesQuery.data.period_comparison.revenue_change_percent !== null}
                    tone={
                      salesQuery.data.period_comparison.revenue_change_percent === null
                        ? "neutral"
                        : salesQuery.data.period_comparison.revenue_change_percent >= 0
                        ? "green"
                        : "red"
                    }
                  />
                </div>

                {/* Upgraded Revenue & Orders Composed Trend Chart */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-extrabold text-slate-900">Revenue &amp; Order Trend</h3>
                      <p className="text-[11px] text-slate-500">Verified sales curve with order volume overlay (IST)</p>
                    </div>
                    <div className="flex rounded-xl bg-slate-100 p-1">
                      {(["daily", "weekly", "monthly"] as RevenueGranularity[]).map((g) => (
                        <button
                          key={g}
                          type="button"
                          onClick={() => setGranularity(g)}
                          className={`rounded-lg px-2.5 py-1 text-[11px] font-bold capitalize transition ${
                            granularity === g ? "bg-white text-[#76010d] shadow-sm" : "text-slate-600"
                          }`}
                        >
                          {g}
                        </button>
                      ))}
                    </div>
                  </div>

                  {salesQuery.data.has_data && revenueSeries.length > 0 ? (
                    <>
                      <div className="h-[240px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <ComposedChart
                            data={revenueSeries}
                            margin={{ top: 12, right: 8, left: -10, bottom: 2 }}
                          >
                            <defs>
                              <linearGradient id="ownerRevGradV2" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="0%" stopColor="#76010d" stopOpacity={0.34} />
                                <stop offset="60%" stopColor="#b83240" stopOpacity={0.12} />
                                <stop offset="100%" stopColor="#76010d" stopOpacity={0.01} />
                              </linearGradient>
                            </defs>
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={{ stroke: "#e2e8f0" }}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              yAxisId="rev"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={false}
                              tickFormatter={(v: number) => formatCompactINR(v)}
                              width={54}
                            />
                            <YAxis yAxisId="ord" orientation="right" hide allowDecimals={false} />
                            {revenueAvg > 0 && (
                              <ReferenceLine
                                yAxisId="rev"
                                y={revenueAvg}
                                stroke="#d97706"
                                strokeDasharray="4 4"
                                strokeWidth={1.5}
                              />
                            )}
                            <Tooltip
                              cursor={{ fill: "#fdf8f0", opacity: 0.6 }}
                              content={({ active, payload }) => {
                                if (!active || !payload?.length) return null;
                                const pt = payload[0].payload;
                                return (
                                  <OwnerChartTooltipCard
                                    title={pt.weekday ? `${pt.weekday}, ${pt.label}` : pt.label}
                                    subtitle={`Verified ${granularity} sales`}
                                    rows={[
                                      { label: "Revenue", value: formatINR(pt.revenue), color: "#76010d" },
                                      { label: "Paid Orders", value: formatCount(pt.orders_count), color: "#059669" },
                                      ...(pt.average_order_value != null
                                        ? [{ label: "Avg Order", value: formatINR(pt.average_order_value), color: "#d97706" }]
                                        : []),
                                    ]}
                                  />
                                );
                              }}
                            />
                            <Bar
                              yAxisId="ord"
                              dataKey="orders_count"
                              fill="#059669"
                              fillOpacity={0.22}
                              radius={[5, 5, 0, 0]}
                              maxBarSize={24}
                              isAnimationActive={false}
                            />
                            <Area
                              yAxisId="rev"
                              type="monotone"
                              dataKey="revenue"
                              stroke="#76010d"
                              strokeWidth={2.75}
                              fill="url(#ownerRevGradV2)"
                              dot={{ r: 3, fill: "#ffffff", stroke: "#76010d", strokeWidth: 2 }}
                              activeDot={{ r: 5.5, fill: "#76010d", stroke: "#fdedce", strokeWidth: 3 }}
                              isAnimationActive={false}
                            />
                          </ComposedChart>
                        </ResponsiveContainer>
                      </div>
                      <div className="mt-2.5 pt-2 border-t border-slate-100">
                        <ChartLegendInline
                          items={[
                            { label: "Revenue (₹)", color: "#76010d" },
                            { label: "Order Volume", color: "#059669" },
                            ...(revenueAvg > 0
                              ? [{ label: `Period Avg (${formatINR(revenueAvg)})`, color: "#d97706", dashed: true }]
                              : []),
                          ]}
                        />
                      </div>
                    </>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Peak Sales Days & Peak Sales Hours — With Proportional Mini Bars */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Peak Sales Days</h3>
                    {salesQuery.data.peak_sales_days.length > 0 ? (
                      <div className="space-y-2.5">
                        {salesQuery.data.peak_sales_days.map((d, idx) => {
                          const maxRev = salesQuery.data.peak_sales_days[0]?.revenue || 1;
                          const pct = Math.max(8, Math.round((d.revenue / maxRev) * 100));
                          return (
                            <div
                              key={d.date}
                              className="rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs space-y-1.5"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="min-w-0">
                                  <span className="font-extrabold text-[#76010d] mr-2">#{idx + 1}</span>
                                  <span className="font-bold text-slate-900">
                                    {d.weekday}, {d.label}
                                  </span>
                                </div>
                                <div className="shrink-0 text-right">
                                  <span className="font-extrabold text-slate-900">{formatINR(d.revenue)}</span>
                                  <span className="ml-1.5 text-[11px] text-slate-500">
                                    ({formatCount(d.orders_count)})
                                  </span>
                                </div>
                              </div>
                              <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200/80">
                                <div
                                  className="h-full rounded-full bg-gradient-to-r from-[#380106] to-[#76010d]"
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Peak Sales Hours (IST)</h3>
                    {salesQuery.data.peak_sales_hours.length > 0 ? (
                      <div className="space-y-2.5">
                        {salesQuery.data.peak_sales_hours.map((h, idx) => {
                          const maxRev = salesQuery.data.peak_sales_hours[0]?.revenue || 1;
                          const pct = Math.max(8, Math.round((h.revenue / maxRev) * 100));
                          return (
                            <div
                              key={h.hour}
                              className="rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs space-y-1.5"
                            >
                              <div className="flex items-center justify-between gap-2">
                                <div className="min-w-0">
                                  <span className="font-extrabold text-[#76010d] mr-2">#{idx + 1}</span>
                                  <span className="font-bold text-slate-900">{h.label}</span>
                                </div>
                                <div className="shrink-0 text-right">
                                  <span className="font-extrabold text-slate-900">{formatINR(h.revenue)}</span>
                                  <span className="ml-1.5 text-[11px] text-slate-500">
                                    ({formatCount(h.orders_count)})
                                  </span>
                                </div>
                              </div>
                              <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-200/80">
                                <div
                                  className="h-full rounded-full bg-gradient-to-r from-[#76010d] to-[#c25964]"
                                  style={{ width: `${pct}%` }}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 2. PRODUCT ANALYTICS ================= */}
            {section === "products" && productsQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-4 gap-3">
                  <StatTile
                    label="Total Items Sold"
                    value={formatCount(productsQuery.data.summary.total_items_sold)}
                    hasData={productsQuery.data.has_data}
                  />
                  <StatTile
                    label="Item Sales Revenue"
                    value={formatINR(productsQuery.data.summary.total_item_revenue)}
                    hasData={productsQuery.data.has_data}
                  />
                  <StatTile
                    label="Distinct Items Sold"
                    value={formatCount(productsQuery.data.summary.distinct_items_sold)}
                    hasData={productsQuery.data.summary.distinct_items_sold > 0}
                  />
                  <StatTile
                    label="Menu Items With No Sales"
                    value={formatCount(productsQuery.data.summary.zero_sale_active_items_count)}
                    sublabel="Active menu items at 0 qty"
                    hasData={true}
                  />
                </div>

                {/* Upgraded Category-Wise Sales: Donut Chart + Proportional Breakdown */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                  <h3 className="text-sm font-extrabold text-slate-900">Category-Wise Sales</h3>
                  <p className="text-[11px] text-slate-500 mb-3">Revenue share across food categories</p>

                  {productsQuery.data.category_sales.length > 0 ? (
                    <div className="grid grid-cols-1 sm:grid-cols-5 gap-4 items-center">
                      <div className="sm:col-span-2 relative h-[200px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <PieChart>
                            <Pie
                              data={productsQuery.data.category_sales}
                              dataKey="revenue"
                              nameKey="category_name"
                              cx="50%"
                              cy="50%"
                              innerRadius={54}
                              outerRadius={82}
                              paddingAngle={productsQuery.data.category_sales.length > 1 ? 3 : 0}
                              stroke="#ffffff"
                              strokeWidth={2}
                              isAnimationActive={false}
                            >
                              {productsQuery.data.category_sales.map((entry, idx) => (
                                <Cell
                                  key={entry.category_name}
                                  fill={OWNER_CHART_PALETTE[idx % OWNER_CHART_PALETTE.length]}
                                />
                              ))}
                            </Pie>
                            <Tooltip
                              content={({ active, payload }) => {
                                if (!active || !payload?.length) return null;
                                const cat = payload[0].payload;
                                return (
                                  <OwnerChartTooltipCard
                                    title={cat.category_name}
                                    subtitle={`${cat.revenue_share_percent}% of category sales`}
                                    rows={[
                                      { label: "Revenue", value: formatINR(cat.revenue), color: payload[0].color },
                                      { label: "Units Sold", value: formatCount(cat.quantity_sold) },
                                    ]}
                                  />
                                );
                              }}
                            />
                          </PieChart>
                        </ResponsiveContainer>
                        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
                          <span className="text-[10px] font-bold uppercase tracking-wider text-slate-400">
                            Total
                          </span>
                          <span className="text-sm font-extrabold text-[#380106]">
                            {formatCompactINR(productsQuery.data.summary.total_item_revenue || 0)}
                          </span>
                        </div>
                      </div>

                      <div className="sm:col-span-3 space-y-2.5">
                        {productsQuery.data.category_sales.map((c, idx) => {
                          const color = OWNER_CHART_PALETTE[idx % OWNER_CHART_PALETTE.length];
                          return (
                            <div key={c.category_name} className="space-y-1">
                              <div className="flex items-center justify-between gap-2 text-xs">
                                <span className="flex min-w-0 items-center gap-2 font-bold text-slate-900">
                                  <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
                                  <span className="truncate">{c.category_name}</span>
                                </span>
                                <span className="shrink-0 font-extrabold text-slate-900">
                                  {formatINR(c.revenue)}{" "}
                                  <span className="font-semibold text-slate-500">
                                    ({c.revenue_share_percent}%)
                                  </span>
                                </span>
                              </div>
                              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                                <div
                                  className="h-full rounded-full"
                                  style={{
                                    width: `${Math.max(5, Math.min(100, c.revenue_share_percent))}%`,
                                    backgroundColor: color,
                                  }}
                                />
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Upgraded Product Demand Trends — Interactive Series Spotlight */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                  <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="text-sm font-extrabold text-slate-900">Product Demand Trends</h3>
                      <p className="text-[11px] text-slate-500">
                        Daily units sold for top items • tap any item below to highlight
                      </p>
                    </div>
                    {focusedProduct && (
                      <button
                        type="button"
                        onClick={() => setFocusedProduct(null)}
                        className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-bold text-slate-700 hover:bg-slate-100"
                      >
                        Show All
                      </button>
                    )}
                  </div>

                  {productsQuery.data.product_demand_trends.has_data &&
                  productsQuery.data.product_demand_trends.points.length > 0 ? (
                    <>
                      <div className="h-[235px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <LineChart
                            data={productsQuery.data.product_demand_trends.points}
                            margin={{ top: 10, right: 10, left: -16, bottom: 2 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={{ stroke: "#e2e8f0" }}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              content={({ active, payload, label }) => {
                                if (!active || !payload?.length) return null;
                                const sorted = [...payload].sort(
                                  (a, b) => Number(b.value || 0) - Number(a.value || 0)
                                );
                                return (
                                  <OwnerChartTooltipCard
                                    title={String(label || "")}
                                    subtitle="Units sold"
                                    rows={sorted.map((p) => ({
                                      label: String(p.name || ""),
                                      value: `${formatCount(Number(p.value || 0))} qty`,
                                      color: String(p.color || "#76010d"),
                                    }))}
                                  />
                                );
                              }}
                            />
                            {productsQuery.data.product_demand_trends.series_names.map((name, idx) => {
                              const color = OWNER_CHART_PALETTE[idx % OWNER_CHART_PALETTE.length];
                              const dimmed = Boolean(focusedProduct && focusedProduct !== name);
                              return (
                                <Line
                                  key={name}
                                  type="monotone"
                                  dataKey={name}
                                  stroke={color}
                                  strokeWidth={focusedProduct === name ? 3 : 2.25}
                                  strokeOpacity={dimmed ? 0.18 : 1}
                                  dot={{ r: dimmed ? 0 : 3, fill: "#ffffff", stroke: color, strokeWidth: 2 }}
                                  activeDot={{ r: 5, fill: color, stroke: "#ffffff", strokeWidth: 2 }}
                                  isAnimationActive={false}
                                />
                              );
                            })}
                          </LineChart>
                        </ResponsiveContainer>
                      </div>
                      <div className="mt-3 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2.5">
                        {productsQuery.data.product_demand_trends.series_names.map((name, idx) => {
                          const color = OWNER_CHART_PALETTE[idx % OWNER_CHART_PALETTE.length];
                          const isFocused = focusedProduct === name;
                          return (
                            <button
                              key={name}
                              type="button"
                              onClick={() => setFocusedProduct(isFocused ? null : name)}
                              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-bold transition ${
                                isFocused
                                  ? "border-[#76010d] bg-[#fdf8f0] text-[#380106] shadow-sm"
                                  : focusedProduct
                                  ? "border-slate-200 bg-slate-50 text-slate-400"
                                  : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300"
                              }`}
                            >
                              <span className="h-2.5 w-2.5 rounded-full shrink-0" style={{ backgroundColor: color }} />
                              <span className="truncate max-w-[165px]">{name}</span>
                            </button>
                          );
                        })}
                      </div>
                    </>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Best & Lowest Selling Items */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3 flex items-center gap-1.5">
                      <TrendingUp className="h-4 w-4 text-emerald-600" /> Best-Selling Items
                    </h3>
                    {productsQuery.data.best_selling_items.length > 0 ? (
                      <div className="space-y-2">
                        {productsQuery.data.best_selling_items.map((it, idx) => (
                          <div
                            key={it.item_name}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="truncate font-bold text-slate-900">
                                #{idx + 1} {it.item_name}
                              </div>
                              <div className="truncate text-[11px] text-slate-500">{it.category_name}</div>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="font-extrabold text-slate-900">{formatINR(it.revenue)}</div>
                              <div className="text-[11px] text-emerald-700 font-semibold">
                                {formatCount(it.quantity_sold)} sold
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3 flex items-center gap-1.5">
                      <TrendingDown className="h-4 w-4 text-amber-600" /> Lowest-Selling Items
                    </h3>
                    {productsQuery.data.lowest_selling_available &&
                    productsQuery.data.lowest_selling_items.length > 0 ? (
                      <div className="space-y-2">
                        {productsQuery.data.lowest_selling_items.map((it) => (
                          <div
                            key={it.item_name}
                            className="flex items-center justify-between gap-2 rounded-xl border border-slate-100 bg-slate-50/70 px-3 py-2.5 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="truncate font-bold text-slate-900">{it.item_name}</div>
                              <div className="truncate text-[11px] text-slate-500">{it.category_name}</div>
                            </div>
                            <div className="shrink-0 text-right">
                              <div className="font-extrabold text-slate-900">{formatINR(it.revenue)}</div>
                              <div className="text-[11px] text-slate-500">{formatCount(it.quantity_sold)} sold</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock message="Insufficient data (needs at least 2 distinct items sold)" />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 3. ORDER ANALYTICS ================= */}
            {section === "orders" && ordersQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-3 gap-3">
                  <StatTile
                    label="Total Orders"
                    value={formatCount(ordersQuery.data.summary.total_orders)}
                    sublabel={
                      ordersQuery.data.has_data
                        ? `${formatCount(ordersQuery.data.summary.verified_paid_orders)} verified paid`
                        : undefined
                    }
                    hasData={ordersQuery.data.has_data}
                  />
                  <StatTile
                    label="Completed Orders"
                    value={formatCount(ordersQuery.data.summary.completed_orders)}
                    sublabel={
                      ordersQuery.data.summary.completion_rate_percent !== null
                        ? `${formatPercent(ordersQuery.data.summary.completion_rate_percent)} of paid orders`
                        : undefined
                    }
                    hasData={ordersQuery.data.has_data}
                    tone="green"
                  />
                  <StatTile
                    label="Average Order Value"
                    value={formatINR(ordersQuery.data.summary.average_order_value)}
                    hasData={ordersQuery.data.summary.average_order_value !== null}
                  />
                  <StatTile
                    label="Cancelled Orders"
                    value={formatCount(ordersQuery.data.summary.cancelled_orders)}
                    sublabel="Excluded from sales"
                    hasData={ordersQuery.data.has_data}
                    tone={ordersQuery.data.summary.cancelled_orders > 0 ? "red" : "neutral"}
                  />
                  <StatTile
                    label="Failed Orders"
                    value={formatCount(ordersQuery.data.summary.failed_orders)}
                    sublabel="Payment failed"
                    hasData={ordersQuery.data.has_data}
                    tone={ordersQuery.data.summary.failed_orders > 0 ? "red" : "neutral"}
                  />
                  <StatTile
                    label="In Progress / Pending"
                    value={formatCount(
                      ordersQuery.data.summary.in_progress_orders + ordersQuery.data.summary.pending_payment_orders
                    )}
                    sublabel={`${formatCount(ordersQuery.data.summary.in_progress_orders)} active kitchen • ${formatCount(
                      ordersQuery.data.summary.pending_payment_orders
                    )} unpaid`}
                    hasData={ordersQuery.data.has_data}
                  />
                </div>

                {/* Order Status Distribution Chart */}
                {ordersQuery.data.status_breakdown.length > 0 && (
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <h3 className="text-sm font-extrabold text-slate-900 mb-3">Order Status Distribution</h3>
                    <div className="h-[200px] w-full min-w-0">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={ordersQuery.data.status_breakdown}
                          margin={{ top: 8, right: 12, left: -16, bottom: 2 }}
                        >
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                          <XAxis
                            dataKey="status"
                            tick={{ fontSize: 10, fill: "#64748b", fontWeight: 600 }}
                            tickLine={false}
                            axisLine={{ stroke: "#e2e8f0" }}
                          />
                          <YAxis
                            tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                            tickLine={false}
                            axisLine={false}
                            allowDecimals={false}
                            width={40}
                          />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (!active || !payload?.length) return null;
                              const pt = payload[0].payload;
                              return (
                                <OwnerChartTooltipCard
                                  title={String(pt.status)}
                                  subtitle="Order lifecycle state"
                                  rows={[{ label: "Orders", value: formatCount(pt.count), color: "#76010d" }]}
                                />
                              );
                            }}
                          />
                          <Bar dataKey="count" radius={[6, 6, 0, 0]} maxBarSize={38} isAnimationActive={false}>
                            {ordersQuery.data.status_breakdown.map((entry, idx) => (
                              <Cell
                                key={entry.status}
                                fill={
                                  entry.status === "COMPLETED"
                                    ? "#059669"
                                    : entry.status === "CANCELLED" || entry.status === "REJECTED"
                                    ? "#dc2626"
                                    : entry.status === "PAYMENT_FAILED"
                                    ? "#f59e0b"
                                    : OWNER_CHART_PALETTE[idx % OWNER_CHART_PALETTE.length]
                                }
                              />
                            ))}
                          </Bar>
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  {/* Orders by Hour — Upgraded Dual Bar Chart */}
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-extrabold text-slate-900">Orders by Hour (IST)</h3>
                      <ChartLegendInline
                        items={[
                          { label: "Total", color: "#76010d" },
                          { label: "Completed", color: "#059669" },
                        ]}
                      />
                    </div>
                    {ordersQuery.data.has_data ? (
                      <div className="h-[225px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={ordersQuery.data.orders_by_hour.filter(
                              (h) => (h.hour >= 7 && h.hour <= 22) || h.total_orders > 0
                            )}
                            margin={{ top: 10, right: 8, left: -18, bottom: 2 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                            <XAxis
                              dataKey="short_label"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={{ stroke: "#e2e8f0" }}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              cursor={{ fill: "#fdf8f0", opacity: 0.7 }}
                              content={({ active, payload }) => {
                                if (!active || !payload?.length) return null;
                                const pt = payload[0].payload;
                                return (
                                  <OwnerChartTooltipCard
                                    title={pt.label}
                                    subtitle="Hourly volume (IST)"
                                    rows={[
                                      { label: "Total Orders", value: formatCount(pt.total_orders), color: "#76010d" },
                                      { label: "Completed", value: formatCount(pt.completed_orders), color: "#059669" },
                                      { label: "Revenue", value: formatINR(pt.revenue), color: "#d97706" },
                                    ]}
                                  />
                                );
                              }}
                            />
                            <Bar
                              dataKey="total_orders"
                              fill="#76010d"
                              radius={[5, 5, 0, 0]}
                              maxBarSize={22}
                              isAnimationActive={false}
                            />
                            <Bar
                              dataKey="completed_orders"
                              fill="#059669"
                              radius={[5, 5, 0, 0]}
                              maxBarSize={22}
                              isAnimationActive={false}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  {/* Orders by Day — Upgraded Stacked/Outcome Bar Chart */}
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-extrabold text-slate-900">Orders by Day</h3>
                      <ChartLegendInline
                        items={[
                          { label: "Completed", color: "#059669" },
                          { label: "Cancelled", color: "#dc2626" },
                          { label: "Failed", color: "#f59e0b" },
                        ]}
                      />
                    </div>
                    {ordersQuery.data.has_data ? (
                      <div className="h-[225px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={ordersQuery.data.orders_by_day}
                            margin={{ top: 10, right: 8, left: -18, bottom: 2 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={{ stroke: "#e2e8f0" }}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              cursor={{ fill: "#fdf8f0", opacity: 0.7 }}
                              content={({ active, payload }) => {
                                if (!active || !payload?.length) return null;
                                const pt = payload[0].payload;
                                return (
                                  <OwnerChartTooltipCard
                                    title={`${pt.weekday}, ${pt.label}`}
                                    subtitle={`${formatCount(pt.total_orders)} total orders`}
                                    rows={[
                                      { label: "Completed", value: formatCount(pt.completed_orders), color: "#059669" },
                                      { label: "Cancelled", value: formatCount(pt.cancelled_orders), color: "#dc2626" },
                                      { label: "Failed", value: formatCount(pt.failed_orders), color: "#f59e0b" },
                                    ]}
                                  />
                                );
                              }}
                            />
                            <Bar
                              dataKey="completed_orders"
                              stackId="a"
                              fill="#059669"
                              radius={[4, 4, 0, 0]}
                              maxBarSize={32}
                              isAnimationActive={false}
                            />
                            <Bar
                              dataKey="cancelled_orders"
                              stackId="a"
                              fill="#dc2626"
                              maxBarSize={32}
                              isAnimationActive={false}
                            />
                            <Bar
                              dataKey="failed_orders"
                              stackId="a"
                              fill="#f59e0b"
                              radius={[4, 4, 0, 0]}
                              maxBarSize={32}
                              isAnimationActive={false}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 4. PAYMENT ANALYTICS ================= */}
            {section === "payments" && paymentsQuery.data && (
              <div className="space-y-4">
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-3 gap-3">
                  <StatTile
                    label="Total Verified Payment Amount"
                    value={formatINR(paymentsQuery.data.summary.total_verified_payment_amount)}
                    sublabel={
                      paymentsQuery.data.summary.total_successful_payments_count > 0
                        ? `${formatCount(paymentsQuery.data.summary.total_successful_payments_count)} verified payments`
                        : "Deduplicated verified sales"
                    }
                    hasData={paymentsQuery.data.summary.total_successful_payments_count > 0}
                    tone="green"
                  />
                  <StatTile
                    label="Successful Razorpay Payments"
                    value={formatCount(paymentsQuery.data.summary.successful_razorpay_count)}
                    sublabel={
                      paymentsQuery.data.summary.successful_razorpay_amount !== null
                        ? formatINR(paymentsQuery.data.summary.successful_razorpay_amount)
                        : "Online Razorpay captures"
                    }
                    hasData={paymentsQuery.data.summary.successful_razorpay_count > 0}
                    tone="green"
                  />
                  <StatTile
                    label="Payment Success Rate"
                    value={formatPercent(paymentsQuery.data.summary.success_rate_percent)}
                    sublabel="Confirmed vs failed attempts"
                    hasData={paymentsQuery.data.summary.success_rate_percent !== null}
                  />
                  <StatTile
                    label="Failed Payments"
                    value={formatCount(paymentsQuery.data.summary.failed_payments_count)}
                    sublabel={
                      paymentsQuery.data.summary.failed_payments_amount !== null
                        ? `${formatINR(paymentsQuery.data.summary.failed_payments_amount)} • Excluded from revenue`
                        : "Excluded from revenue"
                    }
                    hasData={paymentsQuery.data.summary.failed_payments_count > 0}
                    tone="red"
                  />
                  <StatTile
                    label="Pending Payments"
                    value={formatCount(paymentsQuery.data.summary.pending_payments_count)}
                    sublabel={
                      paymentsQuery.data.summary.pending_payments_amount !== null
                        ? `${formatINR(paymentsQuery.data.summary.pending_payments_amount)} • Excluded from revenue`
                        : "Awaiting confirmation"
                    }
                    hasData={paymentsQuery.data.summary.pending_payments_count > 0}
                    tone="amber"
                  />
                </div>

                {/* Upgraded Reconciliation Visual Summary */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-sm font-extrabold text-slate-900 flex items-center gap-1.5">
                      <CheckCircle2 className="h-4 w-4 text-emerald-600" /> Payment Reconciliation Statistics
                    </h3>
                    {paymentsQuery.data.summary.duplicate_confirmed_records_excluded > 0 && (
                      <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-[11px] font-bold text-amber-800">
                        {paymentsQuery.data.summary.duplicate_confirmed_records_excluded} duplicate records excluded
                      </span>
                    )}
                  </div>

                  {paymentsQuery.data.has_data ? (
                    <>
                      {(() => {
                        const r = paymentsQuery.data.reconciliation;
                        const pf = r.pending_count + r.failed_count;
                        const totalRec = r.matched_count + r.discrepancy_count + pf + r.unreconciled_count;
                        return totalRec > 0 ? (
                          <div className="h-3 w-full overflow-hidden rounded-full bg-slate-100 flex">
                            {r.matched_count > 0 && (
                              <div
                                className="h-full bg-emerald-600"
                                style={{ width: `${(r.matched_count / totalRec) * 100}%` }}
                                title={`Matched: ${r.matched_count}`}
                              />
                            )}
                            {r.discrepancy_count > 0 && (
                              <div
                                className="h-full bg-red-600"
                                style={{ width: `${(r.discrepancy_count / totalRec) * 100}%` }}
                                title={`Discrepancies: ${r.discrepancy_count}`}
                              />
                            )}
                            {pf > 0 && (
                              <div
                                className="h-full bg-amber-500"
                                style={{ width: `${(pf / totalRec) * 100}%` }}
                                title={`Pending/Failed: ${pf}`}
                              />
                            )}
                            {r.unreconciled_count > 0 && (
                              <div
                                className="h-full bg-slate-400"
                                style={{ width: `${(r.unreconciled_count / totalRec) * 100}%` }}
                                title={`Unreconciled: ${r.unreconciled_count}`}
                              />
                            )}
                          </div>
                        ) : null;
                      })()}

                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                        <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 p-3">
                          <div className="text-[11px] font-bold text-emerald-800">Matched</div>
                          <div className="mt-1 text-lg font-extrabold text-emerald-900">
                            {formatCount(paymentsQuery.data.reconciliation.matched_count)}
                          </div>
                        </div>
                        <div className="rounded-xl border border-red-200 bg-red-50/70 p-3">
                          <div className="text-[11px] font-bold text-red-700">Discrepancies</div>
                          <div className="mt-1 text-lg font-extrabold text-red-800">
                            {formatCount(paymentsQuery.data.reconciliation.discrepancy_count)}
                          </div>
                        </div>
                        <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-3">
                          <div className="text-[11px] font-bold text-amber-800">Pending / Failed</div>
                          <div className="mt-1 text-lg font-extrabold text-amber-900">
                            {formatCount(
                              paymentsQuery.data.reconciliation.pending_count +
                                paymentsQuery.data.reconciliation.failed_count
                            )}
                          </div>
                        </div>
                        <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                          <div className="text-[11px] font-bold text-slate-600">Unreconciled</div>
                          <div className="mt-1 text-lg font-extrabold text-slate-900">
                            {formatCount(paymentsQuery.data.reconciliation.unreconciled_count)}
                          </div>
                        </div>
                      </div>
                    </>
                  ) : (
                    <EmptyBlock />
                  )}

                  {paymentsQuery.data.method_breakdown.length > 0 && (
                    <div className="border-t border-slate-100 pt-3 space-y-2.5">
                      <div className="text-xs font-bold text-slate-700">Verified Payment Methods</div>
                      {(() => {
                        const totAmt = paymentsQuery.data.method_breakdown.reduce((s, m) => s + m.amount, 0) || 1;
                        return paymentsQuery.data.method_breakdown.map((m, idx) => {
                          const pct = Math.max(5, Math.round((m.amount / totAmt) * 100));
                          const color = OWNER_CHART_PALETTE[idx % OWNER_CHART_PALETTE.length];
                          return (
                            <div key={m.method} className="space-y-1">
                              <div className="flex items-center justify-between text-xs">
                                <span className="font-bold uppercase text-slate-700">{m.method}</span>
                                <span className="font-extrabold text-slate-900">
                                  {formatINR(m.amount)}{" "}
                                  <span className="font-semibold text-slate-500">
                                    ({formatCount(m.count)} • {pct}%)
                                  </span>
                                </span>
                              </div>
                              <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                                <div
                                  className="h-full rounded-full"
                                  style={{ width: `${pct}%`, backgroundColor: color }}
                                />
                              </div>
                            </div>
                          );
                        });
                      })()}
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* ================= 5. OPERATIONAL ANALYTICS ================= */}
            {section === "operations" && opsQuery.data && (
              <div className="space-y-4">
                {/* Counter-Wise Order Distribution — With Visual Split Comparison Bar */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3.5">
                  <div>
                    <h3 className="text-sm font-extrabold text-slate-900">
                      Counter-Wise Order Distribution
                    </h3>
                    <p className="text-[11px] text-slate-500">
                      Workload balance across the two cafeteria pickup counters
                    </p>
                  </div>

                  {opsQuery.data.counters.length > 0 ? (
                    <>
                      {opsQuery.data.counters.length === 2 &&
                        opsQuery.data.counters.some((c) => c.orders_count > 0) && (
                          <div className="space-y-1.5">
                            <div className="flex items-center justify-between text-[11px] font-bold">
                              <span className="text-[#76010d]">
                                {opsQuery.data.counters[0].counter_code}: {formatPercent(opsQuery.data.counters[0].share_percent)}
                              </span>
                              <span className="text-emerald-700">
                                {opsQuery.data.counters[1].counter_code}: {formatPercent(opsQuery.data.counters[1].share_percent)}
                              </span>
                            </div>
                            <div className="h-3 w-full overflow-hidden rounded-full bg-slate-100 flex">
                              <div
                                className="h-full bg-[#76010d]"
                                style={{ width: `${opsQuery.data.counters[0].share_percent ?? 0}%` }}
                              />
                              <div
                                className="h-full bg-emerald-600"
                                style={{ width: `${opsQuery.data.counters[1].share_percent ?? 0}%` }}
                              />
                            </div>
                          </div>
                        )}

                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {opsQuery.data.counters.map((cnt, idx) => (
                          <div
                            key={cnt.counter_id}
                            className="rounded-xl border border-slate-200 bg-[#fdf8f0]/60 p-3.5 space-y-2"
                          >
                            <div className="flex items-start justify-between gap-2">
                              <div className="min-w-0">
                                <span
                                  className={`inline-block rounded-md px-2 py-0.5 text-[10px] font-extrabold text-white ${
                                    idx === 0 ? "bg-[#76010d]" : "bg-emerald-700"
                                  }`}
                                >
                                  {cnt.counter_code}
                                </span>
                                <div className="mt-1 truncate text-sm font-extrabold text-slate-900">
                                  {cnt.counter_name}
                                </div>
                              </div>
                              <div className="shrink-0 text-right">
                                <div className="text-lg font-extrabold text-[#380106]">
                                  {formatCount(cnt.orders_count)}
                                </div>
                                <div className="text-[10px] font-semibold text-slate-500">orders</div>
                              </div>
                            </div>

                            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                              <div
                                className={`h-full rounded-full ${idx === 0 ? "bg-[#76010d]" : "bg-emerald-600"}`}
                                style={{ width: `${cnt.share_percent ?? 0}%` }}
                              />
                            </div>

                            <div className="flex flex-wrap items-center justify-between gap-1 text-[11px] font-semibold text-slate-600">
                              <span>Share: {formatPercent(cnt.share_percent)}</span>
                              <span>Revenue: {cnt.orders_count > 0 ? formatINR(cnt.revenue) : NO_DATA_LABEL}</span>
                            </div>
                            <div className="text-[11px] text-slate-500">
                              Avg prep: {formatMinutes(cnt.avg_prep_minutes)}
                            </div>
                          </div>
                        ))}
                      </div>
                    </>
                  ) : (
                    <EmptyBlock />
                  )}
                </div>

                {/* Processing Time & Peak Demand KPIs */}
                <div className="grid grid-cols-1 min-[360px]:grid-cols-2 lg:grid-cols-4 gap-3">
                  <StatTile
                    label="Avg Kitchen Prep Time"
                    value={formatMinutes(opsQuery.data.processing_time.avg_prep_minutes)}
                    sublabel={
                      opsQuery.data.processing_time.prep_sample_size > 0
                        ? `From ${formatCount(opsQuery.data.processing_time.prep_sample_size)} timed orders`
                        : "Needs confirmed→ready timestamps"
                    }
                    hasData={opsQuery.data.processing_time.avg_prep_minutes !== null}
                  />
                  <StatTile
                    label="Avg Full Pickup Time"
                    value={formatMinutes(opsQuery.data.processing_time.avg_fulfillment_minutes)}
                    sublabel={
                      opsQuery.data.processing_time.fulfillment_sample_size > 0
                        ? `From ${formatCount(opsQuery.data.processing_time.fulfillment_sample_size)} completed orders`
                        : "Needs confirmed→collected timestamps"
                    }
                    hasData={opsQuery.data.processing_time.avg_fulfillment_minutes !== null}
                  />
                  <StatTile
                    label="Peak Hour"
                    value={opsQuery.data.peak_hour_demand.peak_hour_label || NO_DATA_LABEL}
                    sublabel={
                      opsQuery.data.peak_hour_demand.has_data
                        ? `${formatCount(opsQuery.data.peak_hour_demand.peak_hour_orders)} orders`
                        : undefined
                    }
                    hasData={opsQuery.data.peak_hour_demand.has_data}
                  />
                  <StatTile
                    label="Busiest 2-Hour Window"
                    value={opsQuery.data.peak_hour_demand.busiest_window_label || NO_DATA_LABEL}
                    hasData={Boolean(opsQuery.data.peak_hour_demand.busiest_window_label)}
                  />
                </div>

                {/* Upgraded Peak-Hour Demand & Daily Order Trend Charts */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-extrabold text-slate-900 flex items-center gap-1.5">
                        <Clock className="h-4 w-4 text-[#76010d]" /> Peak-Hour Demand (IST)
                      </h3>
                      {opsQuery.data.peak_hour_demand.peak_hour_label && (
                        <span className="rounded-full border border-[#76010d]/20 bg-[#fdf8f0] px-2.5 py-0.5 text-[11px] font-bold text-[#76010d]">
                          Peak: {opsQuery.data.peak_hour_demand.peak_hour_label}
                        </span>
                      )}
                    </div>
                    {opsQuery.data.peak_hour_demand.has_data ? (
                      <div className="h-[225px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={opsQuery.data.peak_hour_demand.hourly_demand}
                            margin={{ top: 10, right: 8, left: -18, bottom: 2 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                            <XAxis
                              dataKey="short_label"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={{ stroke: "#e2e8f0" }}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              cursor={{ fill: "#fdf8f0", opacity: 0.7 }}
                              content={({ active, payload }) => {
                                if (!active || !payload?.length) return null;
                                const pt = payload[0].payload;
                                const isPeak = pt.label === opsQuery.data.peak_hour_demand.peak_hour_label;
                                return (
                                  <OwnerChartTooltipCard
                                    title={pt.label}
                                    subtitle={isPeak ? "Peak Cafeteria Hour" : "Hourly demand (IST)"}
                                    rows={[
                                      {
                                        label: "Paid Orders",
                                        value: formatCount(pt.orders_count),
                                        color: isPeak ? "#76010d" : "#b84a56",
                                      },
                                    ]}
                                  />
                                );
                              }}
                            />
                            <Bar dataKey="orders_count" radius={[6, 6, 0, 0]} maxBarSize={26} isAnimationActive={false}>
                              {opsQuery.data.peak_hour_demand.hourly_demand.map((entry) => (
                                <Cell
                                  key={entry.hour}
                                  fill={
                                    entry.orders_count === 0
                                      ? "#e2e8f0"
                                      : entry.label === opsQuery.data.peak_hour_demand.peak_hour_label
                                      ? "#76010d"
                                      : "#c25964"
                                  }
                                />
                              ))}
                            </Bar>
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm">
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-extrabold text-slate-900">Daily Order Trends</h3>
                      <ChartLegendInline
                        items={[
                          { label: "Paid", color: "#76010d" },
                          { label: "Completed", color: "#059669" },
                        ]}
                      />
                    </div>
                    {opsQuery.data.has_data ? (
                      <div className="h-[225px] w-full min-w-0">
                        <ResponsiveContainer width="100%" height="100%">
                          <ComposedChart
                            data={opsQuery.data.daily_order_trends}
                            margin={{ top: 10, right: 8, left: -18, bottom: 2 }}
                          >
                            <defs>
                              <linearGradient id="ownerOpsGradV2" x1="0" y1="0" x2="0" y2="1">
                                <stop offset="0%" stopColor="#76010d" stopOpacity={0.28} />
                                <stop offset="100%" stopColor="#76010d" stopOpacity={0.02} />
                              </linearGradient>
                            </defs>
                            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                            <XAxis
                              dataKey="label"
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={{ stroke: "#e2e8f0" }}
                              interval="preserveStartEnd"
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: "#64748b", fontWeight: 600 }}
                              tickLine={false}
                              axisLine={false}
                              allowDecimals={false}
                              width={40}
                            />
                            <Tooltip
                              content={({ active, payload }) => {
                                if (!active || !payload?.length) return null;
                                const pt = payload[0].payload;
                                return (
                                  <OwnerChartTooltipCard
                                    title={`${pt.weekday}, ${pt.label}`}
                                    subtitle="Daily cafeteria throughput"
                                    rows={[
                                      { label: "Paid Orders", value: formatCount(pt.orders_count), color: "#76010d" },
                                      { label: "Completed", value: formatCount(pt.completed_orders), color: "#059669" },
                                      ...(pt.delayed_orders > 0
                                        ? [{ label: "Delayed", value: formatCount(pt.delayed_orders), color: "#dc2626" }]
                                        : []),
                                    ]}
                                  />
                                );
                              }}
                            />
                            <Area
                              type="monotone"
                              dataKey="orders_count"
                              stroke="#76010d"
                              strokeWidth={2.5}
                              fill="url(#ownerOpsGradV2)"
                              dot={{ r: 3, fill: "#ffffff", stroke: "#76010d", strokeWidth: 2 }}
                              activeDot={{ r: 5, fill: "#76010d", stroke: "#fdedce", strokeWidth: 3 }}
                              isAnimationActive={false}
                            />
                            <Line
                              type="monotone"
                              dataKey="completed_orders"
                              stroke="#059669"
                              strokeWidth={2.25}
                              dot={{ r: 2.5, fill: "#059669" }}
                              isAnimationActive={false}
                            />
                          </ComposedChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <EmptyBlock />
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* ================= 6. ADVANCED ANALYTICS (FORECAST, INVENTORY, WASTE, CUSTOMERS) ================= */}
            {section === "advanced" && advancedQuery.data && (
              <div className="space-y-4">
                {/* Customer Activity (Strictly Anonymized) */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3">
                  <div>
                    <h3 className="text-sm font-extrabold text-slate-900">Customer Activity (Anonymized)</h3>
                    <p className="text-[11px] text-slate-500">
                      Distinct customer engagement &amp; repeat ordering rate — zero personal PII exposed
                    </p>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                    <StatTile
                      label="Active Customers"
                      value={formatCount(advancedQuery.data.customer_activity.active_registered_customers)}
                      sublabel={`${formatCount(advancedQuery.data.customer_activity.guest_orders_count)} guest orders`}
                      hasData={advancedQuery.data.customer_activity.has_data}
                    />
                    <StatTile
                      label="New vs Returning"
                      value={`${formatCount(advancedQuery.data.customer_activity.new_customers)} / ${formatCount(
                        advancedQuery.data.customer_activity.returning_customers
                      )}`}
                      sublabel="First-time / Prior buyers"
                      hasData={advancedQuery.data.customer_activity.active_registered_customers > 0}
                    />
                    <StatTile
                      label="Repeat Order Rate"
                      value={formatPercent(advancedQuery.data.customer_activity.repeat_rate_percent)}
                      sublabel={`${formatCount(advancedQuery.data.customer_activity.repeat_customers_in_period)} ordered 2+ times`}
                      hasData={advancedQuery.data.customer_activity.repeat_rate_percent !== null}
                      tone="green"
                    />
                    <StatTile
                      label="Avg Orders / Customer"
                      value={
                        advancedQuery.data.customer_activity.avg_orders_per_customer !== null
                          ? String(advancedQuery.data.customer_activity.avg_orders_per_customer)
                          : NO_DATA_LABEL
                      }
                      hasData={advancedQuery.data.customer_activity.avg_orders_per_customer !== null}
                    />
                  </div>
                  {advancedQuery.data.customer_activity.has_data && (
                    <div className="h-[200px] w-full min-w-0">
                      <ResponsiveContainer width="100%" height="100%">
                        <BarChart
                          data={advancedQuery.data.customer_activity.daily_active_customers}
                          margin={{ top: 8, right: 8, left: -18, bottom: 2 }}
                        >
                          <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" strokeOpacity={0.7} vertical={false} />
                          <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} interval="preserveStartEnd" />
                          <YAxis tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} axisLine={false} allowDecimals={false} width={40} />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (!active || !payload?.length) return null;
                              const pt = payload[0].payload;
                              return (
                                <OwnerChartTooltipCard
                                  title={pt.label}
                                  subtitle="Daily active buyers"
                                  rows={[{ label: "Active Customers", value: formatCount(pt.active_customers), color: "#76010d" }]}
                                />
                              );
                            }}
                          />
                          <Bar dataKey="active_customers" fill="#76010d" radius={[5, 5, 0, 0]} maxBarSize={28} isAnimationActive={false} />
                        </BarChart>
                      </ResponsiveContainer>
                    </div>
                  )}
                </div>

                {/* Inventory Trends & Waste Analysis */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3">
                    <div>
                      <h3 className="text-sm font-extrabold text-slate-900">Inventory Trends</h3>
                      <p className="text-[11px] text-slate-500">Live stock valuation, alerts &amp; consumption</p>
                    </div>
                    <div className="grid grid-cols-2 gap-2.5">
                      <StatTile
                        label="Stock Valuation"
                        value={formatINR(advancedQuery.data.inventory_trends.total_stock_valuation)}
                        sublabel={`${formatCount(advancedQuery.data.inventory_trends.total_tracked_ingredients)} ingredients tracked`}
                        hasData={advancedQuery.data.inventory_trends.has_data}
                      />
                      <StatTile
                        label="Low Stock / Expiring"
                        value={`${formatCount(advancedQuery.data.inventory_trends.low_stock_count)} / ${formatCount(
                          advancedQuery.data.inventory_trends.expiring_soon_batches
                        )}`}
                        sublabel={`${formatCount(advancedQuery.data.inventory_trends.expired_batches)} expired batches`}
                        hasData={advancedQuery.data.inventory_trends.has_data}
                        tone={advancedQuery.data.inventory_trends.low_stock_count > 0 ? "amber" : "green"}
                      />
                    </div>
                    {advancedQuery.data.inventory_trends.low_stock_items.length > 0 && (
                      <div className="space-y-1.5 border-t border-slate-100 pt-2">
                        <div className="text-[11px] font-bold text-slate-600">Low-Stock Watchlist</div>
                        {advancedQuery.data.inventory_trends.low_stock_items.slice(0, 5).map((item) => (
                          <div key={item.ingredient_name} className="flex items-center justify-between text-xs">
                            <span className="truncate font-semibold text-slate-800">{item.ingredient_name}</span>
                            <span className="shrink-0 font-bold text-amber-700">
                              {item.current_quantity} / {item.reorder_level} {item.unit}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3">
                    <div>
                      <h3 className="text-sm font-extrabold text-slate-900">Waste Analysis</h3>
                      <p className="text-[11px] text-slate-500">Recorded wastage events &amp; estimated cost (read-only)</p>
                    </div>
                    <div className="grid grid-cols-2 gap-2.5">
                      <StatTile
                        label="Estimated Waste Cost"
                        value={formatINR(advancedQuery.data.waste_analysis.estimated_waste_cost)}
                        sublabel={`${formatCount(advancedQuery.data.waste_analysis.total_waste_events)} recorded events`}
                        hasData={advancedQuery.data.waste_analysis.has_data}
                        tone={advancedQuery.data.waste_analysis.total_waste_events > 0 ? "red" : "neutral"}
                      />
                      <StatTile
                        label="Food / Ingredient Wasted"
                        value={`${formatCount(advancedQuery.data.waste_analysis.prepared_food_wasted_portions)} / ${
                          advancedQuery.data.waste_analysis.ingredient_wasted_quantity
                        }`}
                        sublabel="Prepared portions / Ingredient units"
                        hasData={advancedQuery.data.waste_analysis.has_data}
                      />
                    </div>
                    {advancedQuery.data.waste_analysis.top_wasted_items.length > 0 ? (
                      <div className="space-y-1.5 border-t border-slate-100 pt-2">
                        <div className="text-[11px] font-bold text-slate-600">Most Wasted Items</div>
                        {advancedQuery.data.waste_analysis.top_wasted_items.slice(0, 5).map((w) => (
                          <div key={`${w.source_type}-${w.item_name}`} className="flex items-center justify-between text-xs">
                            <span className="truncate font-semibold text-slate-800">{w.item_name}</span>
                            <span className="shrink-0 font-bold text-red-700">
                              {formatINR(Number(w.estimated_loss))} ({w.total_quantity} {w.unit})
                            </span>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <EmptyBlock message="No waste events recorded in this period" />
                    )}
                  </div>
                </div>

                {/* AI Demand Forecasting Summary (Honest Insufficient-Data Guard) */}
                <div className="min-w-0 rounded-2xl border border-slate-200/90 bg-white p-4 shadow-sm space-y-3">
                  <div>
                    <h3 className="text-sm font-extrabold text-slate-900">AI Demand Forecasting Summary</h3>
                    <p className="text-[11px] text-slate-500">
                      Trained exclusively on verified historical cafeteria orders (minimum 7 sales days required)
                    </p>
                  </div>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    {advancedQuery.data.demand_forecasting.map((fc) => (
                      <div key={fc.canteen_name} className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-2">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-extrabold text-slate-900">{fc.canteen_name}</span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              fc.status === "ok"
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-amber-100 text-amber-800"
                            }`}
                          >
                            {fc.status === "ok" ? fc.active_model?.algorithm || "Active Model" : "Collecting History"}
                          </span>
                        </div>
                        {fc.status === "ok" && fc.next_day_top_items.length > 0 ? (
                          <div className="space-y-1.5">
                            {fc.next_day_top_items.map((item) => (
                              <div key={item.food_item_name} className="flex items-center justify-between text-xs">
                                <span className="truncate font-semibold text-slate-800">{item.food_item_name}</span>
                                <span className="shrink-0 font-bold text-[#76010d]">
                                  ~{item.predicted_quantity} predicted
                                  {item.recommended_prep_quantity ? ` (prep ${item.recommended_prep_quantity})` : ""}
                                </span>
                              </div>
                            ))}
                          </div>
                        ) : (
                          <p className="text-xs text-slate-600">
                            {fc.message ||
                              `Insufficient historical data (${fc.historical_days_available ?? 0}/${
                                fc.minimum_required_days ?? 7
                              } sales days collected).`}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </OwnerLayout>
  );
};
