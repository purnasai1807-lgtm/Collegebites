import React, { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, Download, FileSpreadsheet, TrendingDown, TrendingUp } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { getApiError, ownerApi } from "../../api/client";
import { cn } from "../../components/ui/Primitives";
import type { OwnerOverviewResponse } from "../../types/owner";
import {
  CHART_ACCENT,
  CHART_GRID,
  CHART_NEUTRAL,
  CHART_TICK,
  ChartLegendInline,
  OwnerChartTooltipCard,
} from "./OwnerChartPrimitives";
import {
  NO_DATA_LABEL,
  formatCompactINR,
  formatCount,
  formatIstDateLabel,
  formatIstTimeLabel,
  formatPercent,
  formatRupees,
} from "./OwnerFormatters";
import { OwnerLayout } from "./OwnerLayout";

const FOCUS =
  "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-600";

/** One panel style for every block on the screen: same padding, radius and hairline border. */
const Panel: React.FC<{ className?: string; children: React.ReactNode }> = ({ className, children }) => (
  <div className={cn("min-w-0 rounded-xl border border-neutral-200 bg-white p-5", className)}>{children}</div>
);

const PanelHeader: React.FC<{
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
const Stat: React.FC<{
  label: string;
  value: string;
  sublabel?: string;
  hasData: boolean;
  title?: string;
}> = ({ label, value, sublabel, hasData, title }) => (
  <div className="min-w-0" title={title}>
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

/** One row of the orders-and-payments list. All rows share one height and padding. */
const MetricRow: React.FC<{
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

const ChartEmptyState: React.FC<{ message?: string }> = ({ message = NO_DATA_LABEL }) => (
  <div className="flex h-72 w-full flex-col items-center justify-center rounded border border-dashed border-neutral-200 px-4 text-center">
    <p className="text-sm text-neutral-600">{message}</p>
    <p className="mt-1 text-xs text-neutral-500">Charts fill in as verified payments arrive.</p>
  </div>
);

const SkeletonBlock: React.FC<{ className?: string }> = ({ className }) => (
  <div className={cn("rounded bg-neutral-200", className)} />
);

export const OwnerDashboardPage: React.FC = () => {
  const [topItemsMetric, setTopItemsMetric] = useState<"quantity" | "revenue">("quantity");
  const [exporting, setExporting] = useState<"pdf" | "excel" | null>(null);

  const handleExport = async (kind: "pdf" | "excel") => {
    setExporting(kind);
    try {
      const res = await ownerApi.get(`/analytics/export/${kind}`, { responseType: "blob" });
      const blob = new Blob([res.data], {
        type:
          kind === "pdf"
            ? "application/pdf"
            : "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `collegebites-owner-analytics.${kind === "pdf" ? "pdf" : "xlsx"}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } finally {
      setExporting(null);
    }
  };

  const { data, isLoading, isFetching, error, refetch } = useQuery<OwnerOverviewResponse>({
    queryKey: ["owner-analytics-overview"],
    staleTime: 15_000,
    queryFn: async () => (await ownerApi.get("/analytics/overview")).data,
  });

  const sym = data?.currency_symbol || "₹";

  const hourlyStats = useMemo(() => {
    const pts = data?.charts.today_hourly_sales.points || [];
    const active = pts.filter((p) => p.orders_count > 0);
    if (!active.length) return { peak: null, avg: 0 };
    const peak = active.reduce((best, cur) => (cur.revenue > best.revenue ? cur : best), active[0]);
    const avg = active.reduce((s, p) => s + p.revenue, 0) / active.length;
    return { peak, avg };
  }, [data?.charts.today_hourly_sales.points]);

  const last7Stats = useMemo(() => {
    const pts = data?.charts.last_7_days_sales.points || [];
    const active = pts.filter((p) => p.orders_count > 0);
    if (!active.length) return { peakDate: null as string | null, total: 0, avg: 0 };
    const peak = active.reduce((best, cur) => (cur.revenue > best.revenue ? cur : best), active[0]);
    const total = pts.reduce((s, p) => s + p.revenue, 0);
    const avg = total / pts.length;
    return { peakDate: peak.date, total, avg };
  }, [data?.charts.last_7_days_sales.points]);

  const sortedTopItems = useMemo(() => {
    const items = data?.charts.top_5_items.items || [];
    if (topItemsMetric === "revenue") {
      return [...items].sort((a, b) => b.revenue - a.revenue);
    }
    return items;
  }, [data?.charts.top_5_items.items, topItemsMetric]);

  const axisTick = { fontSize: 12, fill: CHART_TICK };

  return (
    <OwnerLayout
      title="Owner dashboard"
      subtitle={data?.college_name || "CollegeBites cafeteria"}
      onRefresh={() => void refetch()}
      isRefreshing={isFetching}
    >
      {isLoading ? (
        <div className="space-y-6" aria-busy="true" aria-label="Loading analytics">
          <SkeletonBlock className="h-12 w-64" />
          <Panel className="space-y-4">
            <SkeletonBlock className="h-4 w-20" />
            <SkeletonBlock className="h-12 w-full" />
          </Panel>
          <Panel>
            <SkeletonBlock className="h-72 w-full" />
          </Panel>
        </div>
      ) : error ? (
        <Panel className="text-center">
          <AlertTriangle size={16} strokeWidth={1.5} className="mx-auto text-brand-600" />
          <h2 className="mt-3 text-base font-medium text-neutral-900">Couldn&apos;t load analytics</h2>
          <p className="mt-1 text-sm text-neutral-600">
            {getApiError(error, "Check your connection and try again.")}
          </p>
          <button
            type="button"
            onClick={() => void refetch()}
            className={cn(
              "mt-4 inline-flex h-10 items-center justify-center rounded-lg bg-brand-600 px-4 text-sm font-medium text-white transition-colors hover:bg-brand-700",
              FOCUS
            )}
          >
            Try again
          </button>
        </Panel>
      ) : data ? (
        <div className="animate-fade-in space-y-6 motion-reduce:animate-none">
          {/* Page title: the period being reported */}
          <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1">
            <div>
              <h1 className="text-xl font-medium text-neutral-900">{formatIstDateLabel(data.today_date)}</h1>
              <p className="mt-1 text-sm text-neutral-500">
                Verified payments only. Cancelled and failed orders are excluded.
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm tabular-nums text-neutral-500 mr-1">
                Updated {formatIstTimeLabel(data.generated_at)} IST
              </p>
              <button
                type="button"
                disabled={exporting !== null}
                onClick={() => void handleExport("pdf")}
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-lg border border-neutral-200 bg-white px-2.5 text-xs font-medium text-neutral-700 transition-colors hover:bg-neutral-100 disabled:opacity-50",
                  FOCUS
                )}
              >
                <Download size={14} strokeWidth={1.5} />
                {exporting === "pdf" ? "Exporting..." : "PDF"}
              </button>
              <button
                type="button"
                disabled={exporting !== null}
                onClick={() => void handleExport("excel")}
                className={cn(
                  "inline-flex h-8 items-center gap-1.5 rounded-lg border border-neutral-200 bg-white px-2.5 text-xs font-medium text-neutral-700 transition-colors hover:bg-neutral-100 disabled:opacity-50",
                  FOCUS
                )}
              >
                <FileSpreadsheet size={14} strokeWidth={1.5} />
                {exporting === "excel" ? "Exporting..." : "Excel"}
              </button>
            </div>
          </header>

          {/* Sales: today is the one number that matters, the rest are compact */}
          <section aria-labelledby="sales-heading">
            <Panel>
              <PanelHeader id="sales-heading" title="Sales" />
              <div className="mt-4 grid gap-6 lg:grid-cols-12">
                <div className="lg:col-span-5">
                  <div className="text-sm text-neutral-600">Today</div>
                  <div
                    className={cn(
                      "mt-1 truncate font-medium tabular-nums",
                      data.sales_overview.today_sales.has_data ? "text-3xl text-brand-600" : "text-base text-neutral-500"
                    )}
                  >
                    {data.sales_overview.today_sales.has_data
                      ? formatRupees(data.sales_overview.today_sales.amount, sym)
                      : NO_DATA_LABEL}
                  </div>
                  <div className="mt-1 text-xs tabular-nums text-neutral-500">
                    {data.sales_overview.today_sales.has_data
                      ? `${formatCount(data.sales_overview.today_sales.orders_count)} paid orders`
                      : "No verified sales today"}
                  </div>
                  <div className="mt-3 flex items-center gap-2 text-sm tabular-nums text-neutral-600">
                    {data.business_overview.daily_sales_growth.has_data ? (
                      <>
                        {data.business_overview.daily_sales_growth.direction === "up" ? (
                          <TrendingUp size={16} strokeWidth={1.5} aria-hidden="true" />
                        ) : data.business_overview.daily_sales_growth.direction === "down" ? (
                          <TrendingDown size={16} strokeWidth={1.5} aria-hidden="true" />
                        ) : null}
                        <span>
                          {formatPercent(data.business_overview.daily_sales_growth.growth_percent, true)} vs yesterday
                        </span>
                      </>
                    ) : (
                      <span className="text-neutral-500">{data.business_overview.daily_sales_growth.note}</span>
                    )}
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-4 border-t border-neutral-200 pt-6 min-[480px]:grid-cols-3 lg:col-span-7 lg:border-l lg:border-t-0 lg:pl-6 lg:pt-0">
                  <Stat
                    label="Yesterday"
                    value={formatRupees(data.sales_overview.yesterday_sales.amount, sym)}
                    sublabel={
                      data.sales_overview.yesterday_sales.has_data
                        ? `${formatCount(data.sales_overview.yesterday_sales.orders_count)} paid orders`
                        : "No verified sales"
                    }
                    hasData={data.sales_overview.yesterday_sales.has_data}
                  />
                  <Stat
                    label="This week"
                    title="Monday to today"
                    value={formatRupees(data.sales_overview.this_week_sales.amount, sym)}
                    sublabel={
                      data.sales_overview.this_week_sales.has_data
                        ? `${formatCount(data.sales_overview.this_week_sales.orders_count)} paid orders`
                        : "Monday to today"
                    }
                    hasData={data.sales_overview.this_week_sales.has_data}
                  />
                  <Stat
                    label="This month"
                    title="Current calendar month"
                    value={formatRupees(data.sales_overview.this_month_sales.amount, sym)}
                    sublabel={
                      data.sales_overview.this_month_sales.has_data
                        ? `${formatCount(data.sales_overview.this_month_sales.orders_count)} paid orders`
                        : "Calendar month"
                    }
                    hasData={data.sales_overview.this_month_sales.has_data}
                  />
                </div>
              </div>
            </Panel>
          </section>

          {/* Spotlight chart beside a short metric list */}
          <div className="grid gap-6 lg:grid-cols-12">
            <section aria-labelledby="hourly-heading" className="lg:col-span-8">
              <Panel className="h-full">
                <PanelHeader
                  id="hourly-heading"
                  title="Today's sales by hour"
                  description="Verified sales, IST"
                  aside={
                    hourlyStats.peak ? (
                      <p className="text-sm tabular-nums text-neutral-600">
                        Peak {hourlyStats.peak.label}: {formatRupees(hourlyStats.peak.revenue, sym)}
                      </p>
                    ) : null
                  }
                />

                {data.charts.today_hourly_sales.has_data ? (
                  <>
                    <div className="mt-4 h-72 w-full min-w-0">
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart
                          data={data.charts.today_hourly_sales.points}
                          margin={{ top: 8, right: 8, left: 0, bottom: 0 }}
                        >
                          <CartesianGrid stroke={CHART_GRID} vertical={false} />
                          <XAxis
                            dataKey="short_label"
                            tick={axisTick}
                            tickLine={false}
                            axisLine={{ stroke: CHART_GRID }}
                            interval="preserveStartEnd"
                          />
                          <YAxis
                            tick={axisTick}
                            tickLine={false}
                            axisLine={false}
                            tickFormatter={(v: number) => formatCompactINR(v, sym)}
                            width={52}
                          />
                          {hourlyStats.avg > 0 && (
                            <ReferenceLine y={hourlyStats.avg} stroke={CHART_NEUTRAL} strokeDasharray="4 4" />
                          )}
                          <Tooltip
                            cursor={{ stroke: CHART_NEUTRAL, strokeWidth: 1 }}
                            content={({ active, payload }) => {
                              if (!active || !payload?.length) return null;
                              const pt = payload[0].payload;
                              return (
                                <OwnerChartTooltipCard
                                  title={pt.label}
                                  subtitle="Today (IST)"
                                  rows={[
                                    { label: "Sales", value: formatRupees(pt.revenue, sym), color: CHART_ACCENT },
                                    { label: "Paid orders", value: formatCount(pt.orders_count), color: CHART_NEUTRAL },
                                  ]}
                                />
                              );
                            }}
                          />
                          <Area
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
                        </AreaChart>
                      </ResponsiveContainer>
                    </div>
                    <div className="mt-4 border-t border-neutral-200 pt-4">
                      <ChartLegendInline
                        items={[
                          { label: "Sales per hour", color: CHART_ACCENT },
                          ...(hourlyStats.avg > 0
                            ? [
                                {
                                  label: `Average of active hours: ${formatRupees(hourlyStats.avg, sym)}`,
                                  color: CHART_NEUTRAL,
                                  dashed: true,
                                },
                              ]
                            : []),
                        ]}
                      />
                    </div>
                  </>
                ) : (
                  <div className="mt-4">
                    <ChartEmptyState message="No sales recorded today yet" />
                  </div>
                )}
              </Panel>
            </section>

            <section aria-labelledby="orders-heading" className="lg:col-span-4">
              <Panel className="h-full">
                <PanelHeader id="orders-heading" title="Orders and payments" />
                <dl className="mt-2 divide-y divide-neutral-200">
                  <MetricRow
                    label="Completed orders"
                    value={formatCount(data.sales_overview.total_completed_orders.count)}
                    sublabel={
                      data.sales_overview.total_completed_orders.has_data
                        ? `${formatCount(data.sales_overview.total_completed_orders.today_count)} collected today`
                        : "Handed-over orders"
                    }
                    hasData={data.sales_overview.total_completed_orders.has_data}
                  />
                  <MetricRow
                    label="Average order value"
                    value={formatRupees(data.sales_overview.average_order_value.amount, sym)}
                    sublabel={
                      data.sales_overview.average_order_value.today_amount !== null
                        ? `Today ${formatRupees(data.sales_overview.average_order_value.today_amount, sym)}`
                        : data.sales_overview.average_order_value.has_data
                        ? `Across ${formatCount(data.sales_overview.average_order_value.orders_count)} paid orders`
                        : "Paid orders"
                    }
                    hasData={data.sales_overview.average_order_value.has_data}
                  />
                  <MetricRow
                    label="Items sold today"
                    value={formatCount(data.business_overview.total_items_sold_today.quantity)}
                    sublabel={
                      data.business_overview.total_items_sold_today.has_data
                        ? `Across ${formatCount(data.business_overview.total_items_sold_today.orders_count)} orders`
                        : "Units sold today"
                    }
                    hasData={data.business_overview.total_items_sold_today.has_data}
                  />
                  <MetricRow
                    label="Successful payments"
                    value={formatCount(data.business_overview.total_successful_payments.count)}
                    sublabel={
                      data.business_overview.total_successful_payments.has_data
                        ? `${formatRupees(data.business_overview.total_successful_payments.amount, sym)} verified, ${formatCount(
                            data.business_overview.total_successful_payments.today_count
                          )} today`
                        : "Confirmed payments"
                    }
                    hasData={data.business_overview.total_successful_payments.has_data}
                  />
                  <MetricRow
                    label="Failed payments"
                    value={formatCount(data.business_overview.failed_payments.count)}
                    sublabel={
                      data.business_overview.failed_payments.has_data
                        ? `${formatCount(data.business_overview.failed_payments.today_count)} today, not in revenue`
                        : "Not in revenue"
                    }
                    hasData={data.business_overview.failed_payments.has_data}
                  />
                  <MetricRow
                    label="Payment success rate"
                    value={formatPercent(data.business_overview.payment_success_rate?.rate_percent ?? null)}
                    sublabel={
                      data.business_overview.payment_success_rate?.has_data
                        ? `${formatCount(data.business_overview.payment_success_rate.confirmed_count)} verified vs ${formatCount(
                            data.business_overview.payment_success_rate.failed_count
                          )} failed`
                        : "Verified vs failed attempts"
                    }
                    hasData={Boolean(data.business_overview.payment_success_rate?.has_data)}
                  />
                  <MetricRow
                    label="Order completion rate"
                    value={formatPercent(data.business_overview.order_completion_rate?.rate_percent ?? null)}
                    sublabel={
                      data.business_overview.order_completion_rate?.has_data
                        ? `${formatCount(data.business_overview.order_completion_rate.completed_count)} of ${formatCount(
                            data.business_overview.order_completion_rate.paid_orders_count
                          )} paid orders collected`
                        : "Handed-over share"
                    }
                    hasData={Boolean(data.business_overview.order_completion_rate?.has_data)}
                  />
                  <MetricRow
                    label="Peak ordering hour"
                    value={data.business_overview.peak_ordering_hour?.label || NO_DATA_LABEL}
                    sublabel={
                      data.business_overview.peak_ordering_hour?.has_data
                        ? `${formatCount(data.business_overview.peak_ordering_hour.orders_count)} orders (${data.business_overview.peak_ordering_hour.period_label})`
                        : "Highest order volume hour"
                    }
                    hasData={Boolean(data.business_overview.peak_ordering_hour?.has_data)}
                  />
                  <MetricRow
                    label="Active customers"
                    value={formatCount(data.business_overview.active_customers?.last_30d_count ?? 0)}
                    sublabel={
                      data.business_overview.active_customers?.has_data
                        ? `${formatCount(data.business_overview.active_customers.today_count)} today • ${formatPercent(
                            data.business_overview.active_customers.repeat_rate_percent
                          )} repeat (30d)`
                        : "Anonymized customer count"
                    }
                    hasData={Boolean(data.business_overview.active_customers?.has_data)}
                  />
                </dl>
              </Panel>
            </section>
          </div>

          {/* Short table beside a ranked list: different kinds, both smaller than the spotlight */}
          <div className="grid gap-6 lg:grid-cols-12">
            <section aria-labelledby="week-heading" className="lg:col-span-5">
              <Panel className="h-full">
                <PanelHeader id="week-heading" title="Last 7 days" description="Verified sales by day" />
                {data.charts.last_7_days_sales.has_data ? (
                  <div className="mt-4 overflow-x-auto">
                    <table className="w-full text-sm tabular-nums">
                      <thead>
                        <tr className="border-b border-neutral-200 text-xs text-neutral-500">
                          <th scope="col" className="h-8 text-left font-normal">
                            Day
                          </th>
                          <th scope="col" className="h-8 text-right font-normal">
                            Orders
                          </th>
                          <th scope="col" className="h-8 text-right font-normal">
                            Sales
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-neutral-200">
                        {data.charts.last_7_days_sales.points.map((pt) => {
                          const isPeak = pt.date === last7Stats.peakDate;
                          return (
                            <tr key={pt.date} className="h-10">
                              <th
                                scope="row"
                                className={cn(
                                  "text-left font-normal",
                                  isPeak ? "font-medium text-brand-600" : "text-neutral-600"
                                )}
                              >
                                {pt.label}
                              </th>
                              <td className="text-right text-neutral-600">{formatCount(pt.orders_count)}</td>
                              <td
                                className={cn(
                                  "text-right",
                                  isPeak
                                    ? "font-medium text-brand-600"
                                    : pt.orders_count === 0
                                    ? "text-neutral-500"
                                    : "text-neutral-900"
                                )}
                              >
                                {formatRupees(pt.revenue, sym)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                      <tfoot>
                        <tr className="h-10 border-t border-neutral-200">
                          <th scope="row" colSpan={2} className="text-left font-medium text-neutral-900">
                            Total
                          </th>
                          <td className="text-right font-medium text-neutral-900">
                            {formatRupees(last7Stats.total, sym)}
                          </td>
                        </tr>
                        <tr className="h-10">
                          <th scope="row" colSpan={2} className="text-left font-normal text-neutral-600">
                            Daily average
                          </th>
                          <td className="text-right text-neutral-600">{formatRupees(last7Stats.avg, sym)}</td>
                        </tr>
                      </tfoot>
                    </table>
                  </div>
                ) : (
                  <p className="mt-4 text-sm text-neutral-500">No sales recorded in the last 7 days</p>
                )}
              </Panel>
            </section>

            <section aria-labelledby="top-items-heading" className="lg:col-span-7">
              <Panel className="h-full">
                <PanelHeader
                  id="top-items-heading"
                  title="Top 5 items"
                  description={data.charts.top_5_items.period_label}
                  aside={
                    data.charts.top_5_items.has_data ? (
                      <div className="flex rounded-lg bg-neutral-100 p-1" role="group" aria-label="Rank items by">
                        {(
                          [
                            ["quantity", "Quantity"],
                            ["revenue", "Revenue"],
                          ] as const
                        ).map(([key, label]) => (
                          <button
                            key={key}
                            type="button"
                            aria-pressed={topItemsMetric === key}
                            onClick={() => setTopItemsMetric(key)}
                            className={cn(
                              "h-8 rounded px-3 text-xs transition-colors",
                              FOCUS,
                              topItemsMetric === key
                                ? "bg-white font-medium text-neutral-900"
                                : "text-neutral-600 hover:text-neutral-900"
                            )}
                          >
                            {label}
                          </button>
                        ))}
                      </div>
                    ) : null
                  }
                />

                {data.charts.top_5_items.has_data ? (
                  <ol className="mt-2 divide-y divide-neutral-200">
                    {sortedTopItems.map((item, idx) => {
                      const maxVal =
                        topItemsMetric === "revenue"
                          ? sortedTopItems[0]?.revenue || 1
                          : sortedTopItems[0]?.quantity_sold || 1;
                      const curVal = topItemsMetric === "revenue" ? item.revenue : item.quantity_sold;
                      const pct = Math.max(4, Math.round((curVal / maxVal) * 100));
                      const isLeader = idx === 0;
                      return (
                        <li key={item.item_name} className="py-3">
                          <div className="flex items-start justify-between gap-4">
                            <div className="flex min-w-0 items-start gap-3">
                              <span className="w-4 shrink-0 text-sm tabular-nums text-neutral-500">{idx + 1}</span>
                              <div className="min-w-0">
                                <div className="truncate text-sm font-medium text-neutral-900">{item.item_name}</div>
                                <div className="mt-1 truncate text-xs tabular-nums text-neutral-500">
                                  {item.category_name}, {item.revenue_share_percent}% of revenue
                                </div>
                              </div>
                            </div>
                            <div className="shrink-0 text-right tabular-nums">
                              <div className="text-sm text-neutral-900">{formatRupees(item.revenue, sym)}</div>
                              <div className="mt-1 text-xs text-neutral-500">{formatCount(item.quantity_sold)} sold</div>
                            </div>
                          </div>
                          <div className="mt-2 h-1 w-full rounded-sm bg-neutral-100">
                            <div
                              className={cn("h-full rounded-sm", isLeader ? "bg-brand-600" : "bg-neutral-400")}
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </li>
                      );
                    })}
                  </ol>
                ) : (
                  <p className="mt-4 text-sm text-neutral-500">No item sales data available yet</p>
                )}

                <dl className="mt-2 grid gap-4 border-t border-neutral-200 pt-4 sm:grid-cols-2">
                  {(
                    [
                      ["Most sold", data.business_overview.most_selling_item],
                      ["Least sold", data.business_overview.least_selling_item],
                    ] as const
                  ).map(([label, item]) => (
                    <div key={label} className="min-w-0">
                      <dt className="text-sm text-neutral-600">{label}</dt>
                      <dd className="mt-1 min-w-0">
                        {item.has_data ? (
                          <>
                            <div className="truncate text-sm font-medium text-neutral-900">{item.item_name}</div>
                            <div className="mt-1 truncate text-xs tabular-nums text-neutral-500">
                              {formatCount(item.quantity_sold)} sold, {formatRupees(item.revenue, sym)},{" "}
                              {item.period_label}
                            </div>
                          </>
                        ) : (
                          <>
                            <div className="text-sm text-neutral-500">{NO_DATA_LABEL}</div>
                            <div className="mt-1 truncate text-xs text-neutral-500">{item.period_label}</div>
                          </>
                        )}
                      </dd>
                    </div>
                  ))}
                </dl>
              </Panel>
            </section>
          </div>

          <div className="flex justify-end">
            <Link
              to="/owner/analytics"
              className={cn(
                "inline-flex h-10 items-center justify-center rounded-lg bg-brand-600 px-4 text-sm font-medium text-white transition-colors hover:bg-brand-700",
                FOCUS
              )}
            >
              Detailed analytics
            </Link>
          </div>
        </div>
      ) : null}
    </OwnerLayout>
  );
};
