import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  QrCode,
  RefreshCw,
  Search,
  Settings,
  ShieldCheck,
} from "lucide-react";
import { api, getApiError } from "../../../api/client";
import type {
  CustomQRAdminSummary,
  CustomQRAuditLog,
  CustomQRPayment,
  CustomQRReconciliation,
  CustomQRRefund,
  CustomQRSettlement,
  CustomQRWebhookEvent,
} from "../../../types/customQr";
import { Badge, Button, Card, Input, Select, useToast } from "../../../components/ui/Primitives";

type SubTab = "overview" | "transactions" | "config" | "webhooks" | "reconciliation" | "refunds" | "settlements" | "audit";

export const CustomQRAdminPanel: React.FC<{ activeCanteenId?: string; isCollegeAdmin: boolean }> = ({
  activeCanteenId,
  isCollegeAdmin,
}) => {
  const { pushToast } = useToast();
  const [subTab, setSubTab] = useState<SubTab>("overview");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [probeResult, setProbeResult] = useState<{ ok: boolean; message: string; checked_at: string } | null>(null);

  const { data: summary, refetch: refetchSummary } = useQuery<CustomQRAdminSummary>({
    queryKey: ["cqr-admin-summary", activeCanteenId],
    queryFn: async () =>
      (await api.get(`/payments/custom-qr/admin/summary${activeCanteenId ? `?canteen_id=${activeCanteenId}` : ""}`)).data,
  });

  const { data: payments = [], refetch: refetchPayments } = useQuery<CustomQRPayment[]>({
    queryKey: ["cqr-admin-tx", activeCanteenId, statusFilter, search],
    enabled: subTab === "transactions",
    queryFn: async () => {
      const p = new URLSearchParams();
      if (activeCanteenId) p.set("canteen_id", activeCanteenId);
      if (statusFilter) p.set("status", statusFilter);
      if (search.trim()) p.set("search", search.trim());
      p.set("limit", "100");
      return (await api.get(`/payments/custom-qr/staff/payments?${p.toString()}`)).data;
    },
  });

  const { data: webhooks = [], refetch: refetchWebhooks } = useQuery<CustomQRWebhookEvent[]>({
    queryKey: ["cqr-admin-webhooks"],
    enabled: subTab === "webhooks" && isCollegeAdmin,
    queryFn: async () => (await api.get("/payments/custom-qr/admin/webhooks?limit=100")).data,
  });

  const { data: reconciliations = [], refetch: refetchRecon } = useQuery<CustomQRReconciliation[]>({
    queryKey: ["cqr-admin-recon"],
    enabled: subTab === "reconciliation",
    queryFn: async () => (await api.get("/payments/custom-qr/admin/reconciliations?limit=100")).data,
  });

  const { data: refunds = [] } = useQuery<CustomQRRefund[]>({
    queryKey: ["cqr-admin-refunds"],
    enabled: subTab === "refunds",
    queryFn: async () => (await api.get("/payments/custom-qr/admin/refunds?limit=100")).data,
  });

  const { data: settlements = [] } = useQuery<CustomQRSettlement[]>({
    queryKey: ["cqr-admin-settlements"],
    enabled: subTab === "settlements",
    queryFn: async () => (await api.get("/payments/custom-qr/admin/settlements?limit=100")).data,
  });

  const { data: auditLogs = [] } = useQuery<CustomQRAuditLog[]>({
    queryKey: ["cqr-admin-audit"],
    enabled: subTab === "audit" && isCollegeAdmin,
    queryFn: async () => (await api.get("/payments/custom-qr/admin/audit-logs?limit=100")).data,
  });

  const runProbe = async () => {
    setBusy(true);
    try {
      const res = await api.post("/payments/custom-qr/admin/config/probe");
      setProbeResult(res.data);
      pushToast(res.data.message, res.data.ok ? "success" : "info");
    } catch (err) {
      pushToast(getApiError(err, "Connection probe failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const runBatchReconcile = async () => {
    setBusy(true);
    try {
      const res = await api.post("/payments/custom-qr/admin/reconcile", {
        canteen_id: activeCanteenId || null,
        limit: 100,
      });
      pushToast(
        `Reconciled ${res.data.checked} payments (matched: ${res.data.matched}, discrepancies: ${res.data.discrepancy}).`,
        "success"
      );
      void refetchRecon();
      void refetchSummary();
    } catch (err) {
      pushToast(getApiError(err, "Reconciliation run failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const cfg = summary?.configuration;

  return (
    <div className="space-y-4">
      <Card className="p-4 flex flex-wrap items-center justify-between gap-3 border-[#76010d]/20 bg-[#fdf8f0]/60">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#76010d] text-white">
            <QrCode className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-extrabold text-slate-900">Custom Dynamic UPI QR Administration</h2>
              <Badge tone={cfg?.can_generate_qr ? "green" : "amber"}>
                {cfg?.activation_state?.replace(/_/g, " ").toUpperCase() || "LOADING"}
              </Badge>
              {cfg && <Badge tone={cfg.environment === "live" ? "red" : "blue"}>{cfg.environment.toUpperCase()}</Badge>}
            </div>
            <p className="text-xs text-slate-600">
              Independent from Razorpay • Zero secret values exposed • Existing Razorpay workflows remain untouched.
            </p>
          </div>
        </div>
        <Button size="sm" variant="outline" onClick={() => void refetchSummary()}>
          <RefreshCw className="h-3.5 w-3.5 mr-1" /> Refresh
        </Button>
      </Card>

      <div className="flex flex-wrap gap-1.5">
        {(
          [
            { k: "overview", l: "Overview" },
            { k: "transactions", l: "Transactions" },
            ...(isCollegeAdmin ? [{ k: "config", l: "Provider Config" }] : []),
            ...(isCollegeAdmin ? [{ k: "webhooks", l: "Webhook Logs" }] : []),
            { k: "reconciliation", l: "Reconciliation" },
            { k: "refunds", l: "Refunds" },
            { k: "settlements", l: "Settlements" },
            ...(isCollegeAdmin ? [{ k: "audit", l: "Audit Logs" }] : []),
          ] as Array<{ k: SubTab; l: string }>
        ).map((t) => (
          <Button key={t.k} size="sm" variant={subTab === t.k ? "secondary" : "outline"} onClick={() => setSubTab(t.k)}>
            {t.l}
          </Button>
        ))}
      </div>

      {subTab === "overview" && summary && (
        <div className="space-y-4">
          {!summary.configuration.can_generate_qr && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3.5 text-xs text-amber-950 flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-amber-700 shrink-0 mt-0.5" />
              <div>
                <b>Activation Pending:</b> Custom Dynamic UPI QR is ready for provider integration but awaits official
                provider API documentation and credentials. Razorpay remains fully active and unaffected.
              </div>
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Card className="p-4">
              <div className="text-[11px] font-bold uppercase text-slate-500">Total Transactions</div>
              <div className="mt-1 text-2xl font-extrabold text-slate-900">{summary.total_transactions}</div>
              <div className="text-[11px] text-slate-500">
                Success rate: {summary.success_rate_percent}% • Failure: {summary.failure_rate_percent}%
              </div>
            </Card>
            <Card className="p-4">
              <div className="text-[11px] font-bold uppercase text-emerald-700">Successful / Pending</div>
              <div className="mt-1 text-2xl font-extrabold text-emerald-700">{summary.successful_transactions}</div>
              <div className="text-[11px] text-slate-500">
                Pending: {summary.pending_transactions} • Expired: {summary.expired_transactions}
              </div>
            </Card>
            <Card className="p-4">
              <div className="text-[11px] font-bold uppercase text-slate-500">Daily Revenue (IST)</div>
              <div className="mt-1 text-2xl font-extrabold text-slate-900">₹{summary.daily_revenue}</div>
              <div className="text-[11px] text-slate-500">Monthly: ₹{summary.monthly_revenue}</div>
            </Card>
            <Card className="p-4">
              <div className="text-[11px] font-bold uppercase text-amber-700">Review / Refunds</div>
              <div className="mt-1 text-2xl font-extrabold text-amber-700">{summary.review_required_transactions}</div>
              <div className="text-[11px] text-slate-500">
                Failed: {summary.failed_transactions} • Refunded: ₹{summary.refund_total}
              </div>
            </Card>
          </div>
        </div>
      )}

      {subTab === "config" && cfg && isCollegeAdmin && (
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 font-extrabold text-sm text-slate-900">
              <Settings className="h-4 w-4 text-[#76010d]" /> Provider Configuration &amp; Diagnostics (Secrets Hidden)
            </div>
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void runProbe()}>
              <Activity className="h-3.5 w-3.5 mr-1" /> Test Connection Readiness
            </Button>
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 text-xs">
            {[
              ["Enabled Flag", cfg.enabled ? "Enabled" : "Disabled"],
              ["Environment", cfg.environment.toUpperCase()],
              ["Provider Name", cfg.provider_name],
              ["Activation State", cfg.activation_state],
              ["API Credentials", cfg.credentials_configured ? "Configured" : "Missing"],
              ["Merchant ID", cfg.merchant_id_configured ? "Configured" : "Missing"],
              ["Webhook Secret", cfg.webhook_secret_configured ? "Configured" : "Missing"],
              ["Endpoints Configured", cfg.endpoints_configured ? "Yes" : "Missing"],
              ["HTTPS Enforced", cfg.https_enforced ? "Yes" : "No — Action Required"],
              ["Refunds Capability", cfg.supports_refunds ? "Enabled" : "Unavailable / Disabled"],
              ["Single-Use Dynamic QR", cfg.supports_single_use ? "Enabled" : "Disabled"],
              ["QR Expiry Window", `${cfg.qr_expiry_minutes} min`],
            ].map(([label, val]) => (
              <div key={label} className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                <div className="text-[10px] font-bold uppercase text-slate-500">{label}</div>
                <div className="mt-0.5 font-bold text-slate-900">{val}</div>
              </div>
            ))}
          </div>

          <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
            <div className="font-bold text-slate-700">Dedicated Webhook Endpoint</div>
            <div className="mt-0.5 font-mono text-[11px] text-slate-900 break-all">{cfg.webhook_url}</div>
            <div className="mt-1 text-[11px] text-slate-500">
              Last successful transaction:{" "}
              {summary?.last_successful_transaction_at
                ? new Date(summary.last_successful_transaction_at).toLocaleString()
                : "None yet"}
            </div>
          </div>

          {cfg.missing_fields.length > 0 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
              <b>Missing environment variables:</b> {cfg.missing_fields.join(", ")}
            </div>
          )}

          {probeResult && (
            <div
              className={`rounded-lg border p-3 text-xs flex items-center gap-2 ${
                probeResult.ok ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-amber-200 bg-amber-50 text-amber-900"
              }`}
            >
              {probeResult.ok ? <CheckCircle2 className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
              <span>
                {probeResult.message} (Checked {new Date(probeResult.checked_at).toLocaleTimeString()})
              </span>
            </div>
          )}
        </Card>
      )}

      {subTab === "transactions" && (
        <Card className="p-4 space-y-3">
          <div className="flex flex-wrap gap-2">
            <div className="relative flex-1 min-w-[200px]">
              <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-2.5" />
              <Input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search order #, merchant ref, QR ref, or provider txn"
                className="pl-8 text-xs"
              />
            </div>
            <Select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} className="w-44 text-xs">
              <option value="">All Statuses</option>
              {["CREATED", "PENDING", "PROCESSING", "SUCCESS", "FAILED", "EXPIRED", "CANCELLED", "REFUND_PENDING", "REFUNDED", "REVIEW_REQUIRED"].map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </Select>
            <Button size="sm" variant="secondary" onClick={() => void refetchPayments()}>
              Search
            </Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Order</th>
                  <th className="py-2 pr-3">Token</th>
                  <th className="py-2 pr-3">Merchant Ref</th>
                  <th className="py-2 pr-3">Amount</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">QR Ref</th>
                  <th className="py-2">Provider Txn</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {payments.length === 0 ? (
                  <tr><td colSpan={7} className="py-4 text-center text-slate-400">No transactions yet.</td></tr>
                ) : (
                  payments.map((p) => (
                    <tr key={p.id}>
                      <td className="py-2 pr-3 font-mono font-bold">{p.order_number || "-"}</td>
                      <td className="py-2 pr-3 font-mono text-emerald-700 font-bold">{p.pickup_token_id || "—"}</td>
                      <td className="py-2 pr-3 font-mono text-[11px]">{p.merchant_reference}</td>
                      <td className="py-2 pr-3 font-bold">₹{p.amount}</td>
                      <td className="py-2 pr-3"><Badge tone={p.status === "SUCCESS" ? "green" : p.status === "FAILED" ? "red" : "amber"}>{p.status}</Badge></td>
                      <td className="py-2 pr-3 font-mono text-[11px]">{p.qr_reference || "—"}</td>
                      <td className="py-2 font-mono text-[11px]">{p.provider_transaction_reference || "—"}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {subTab === "webhooks" && isCollegeAdmin && (
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div className="text-xs font-extrabold text-slate-900">Webhook Event Logs (/api/webhooks/custom-qr)</div>
            <Button size="sm" variant="outline" onClick={() => void refetchWebhooks()}>Refresh</Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Event ID</th>
                  <th className="py-2 pr-3">Type</th>
                  <th className="py-2 pr-3">Sig Valid</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2">Error</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {webhooks.length === 0 ? (
                  <tr><td colSpan={5} className="py-4 text-center text-slate-400">No webhook events recorded yet.</td></tr>
                ) : (
                  webhooks.map((w) => (
                    <tr key={w.id}>
                      <td className="py-2 pr-3 font-mono text-[11px]">{w.event_id}</td>
                      <td className="py-2 pr-3">{w.event_type}</td>
                      <td className="py-2 pr-3"><Badge tone={w.signature_verified ? "green" : "red"}>{w.signature_verified ? "VERIFIED" : "REJECTED"}</Badge></td>
                      <td className="py-2 pr-3">{w.processing_status}</td>
                      <td className="py-2 text-red-600">{w.processing_error || "—"}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {subTab === "reconciliation" && (
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div className="text-xs font-extrabold text-slate-900">Custom QR Reconciliation &amp; Discrepancies</div>
            {isCollegeAdmin && (
              <Button size="sm" variant="primary" disabled={busy} onClick={() => void runBatchReconcile()}>
                Run Reconciliation
              </Button>
            )}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[11px] uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Discrepancy</th>
                  <th className="py-2 pr-3">Expected</th>
                  <th className="py-2 pr-3">Provider</th>
                  <th className="py-2">Notes</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {reconciliations.length === 0 ? (
                  <tr><td colSpan={5} className="py-4 text-center text-slate-400">No reconciliation entries yet.</td></tr>
                ) : (
                  reconciliations.map((r) => (
                    <tr key={r.id}>
                      <td className="py-2 pr-3"><Badge tone={r.status === "MATCHED" ? "green" : r.status === "PENDING" ? "blue" : "amber"}>{r.status}</Badge></td>
                      <td className="py-2 pr-3">{r.discrepancy_type}</td>
                      <td className="py-2 pr-3 font-bold">₹{r.expected_amount}</td>
                      <td className="py-2 pr-3">₹{r.provider_amount}</td>
                      <td className="py-2 text-slate-600">{r.notes || "—"}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {subTab === "refunds" && (
        <Card className="p-4 space-y-3 text-xs">
          <div className="flex items-center gap-2 font-extrabold text-slate-900">
            <ShieldCheck className="h-4 w-4 text-slate-500" />
            Refund Management ({cfg?.supports_refunds ? "Enabled" : "Unavailable Pending Provider Support"})
          </div>
          {!cfg?.supports_refunds && (
            <p className="rounded-lg bg-slate-50 border border-slate-200 p-3 text-slate-600">
              Refunds are disabled until the selected Custom Dynamic UPI QR provider confirms refund API support and
              <code> CUSTOM_QR_SUPPORTS_REFUNDS=true</code> is enabled.
            </p>
          )}
          {refunds.length === 0 ? (
            <div className="py-3 text-center text-slate-400">No refund records.</div>
          ) : (
            refunds.map((rf) => (
              <div key={rf.id} className="flex justify-between border-b border-slate-100 py-2">
                <span className="font-mono font-bold">{rf.refund_reference}</span>
                <span>₹{rf.amount} • {rf.status}</span>
              </div>
            ))
          )}
        </Card>
      )}

      {subTab === "settlements" && (
        <Card className="p-4 space-y-3 text-xs">
          <div className="font-extrabold text-slate-900">Settlement Reports</div>
          {settlements.length === 0 ? (
            <div className="py-4 text-center text-slate-400">No settlement reports synced yet.</div>
          ) : (
            settlements.map((s) => (
              <div key={s.id} className="flex justify-between border-b border-slate-100 py-2">
                <span className="font-mono font-bold">{s.settlement_reference} ({s.settlement_date})</span>
                <span>Net ₹{s.net_amount} • {s.status}</span>
              </div>
            ))
          )}
        </Card>
      )}

      {subTab === "audit" && isCollegeAdmin && (
        <Card className="p-4 space-y-3 text-xs">
          <div className="font-extrabold text-slate-900">Payment Audit Logs</div>
          {auditLogs.length === 0 ? (
            <div className="py-4 text-center text-slate-400">No audit entries yet.</div>
          ) : (
            <div className="space-y-1.5">
              {auditLogs.map((a) => (
                <div key={a.id} className="flex flex-wrap justify-between gap-2 border-b border-slate-100 py-1.5">
                  <div>
                    <span className="font-mono font-bold text-slate-800">{a.action}</span>{" "}
                    {a.previous_status || a.new_status ? (
                      <span className="text-slate-500">({a.previous_status || "-"} → {a.new_status || "-"})</span>
                    ) : null}
                  </div>
                  <span className="text-[11px] text-slate-400">
                    {a.created_at ? new Date(a.created_at).toLocaleString() : ""}
                  </span>
                </div>
              ))}
            </div>
          )}
        </Card>
      )}
    </div>
  );
};

