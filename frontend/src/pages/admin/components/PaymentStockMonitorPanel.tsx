import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Download, Eye, PlusCircle, RefreshCw, RotateCcw, ShieldCheck } from "lucide-react";
import { api, getApiError } from "../../../api/client";
import { Badge, Button, Card, Input, Modal, Select, useToast } from "../../../components/ui/Primitives";

interface MonitorDashboard {
  reservation_ttl_minutes: number;
  counts: {
    active_reservations: number;
    pending_payments: number;
    successful_payments: number;
    failed_payments: number;
    expired_reservations: number;
    released_reservations: number;
    auto_released_stock_units: number;
    refund_pending: number;
    refund_processing: number;
    completed_refunds: number;
    failed_refunds: number;
    wallet_refunds?: number;
    razorpay_refunds?: number;
    reconciliation_issues: number;
  };
  recent_events: Array<{
    id: string;
    order_id: string;
    event_type: string;
    source: string;
    status_before?: string | null;
    status_after?: string | null;
    external_reference?: string | null;
    created_at?: string | null;
  }>;
  recent_inventory_transactions: Array<{
    id: string;
    food_item_id?: string | null;
    order_id?: string | null;
    transaction_type: string;
    quantity_delta: number;
    stock_before?: number | null;
    stock_after?: number | null;
    reserved_before?: number | null;
    reserved_after?: number | null;
    notes?: string | null;
    created_at?: string | null;
  }>;
}

export const PaymentStockMonitorPanel: React.FC<{ activeCanteenId: string }> = ({ activeCanteenId }) => {
  const { pushToast } = useToast();
  const [resFilter, setResFilter] = useState("");
  const [refFilter, setRefFilter] = useState("");
  const [refMethodFilter, setRefMethodFilter] = useState("");
  const [busy, setBusy] = useState(false);
  const [timelineOrderId, setTimelineOrderId] = useState<string | null>(null);
  const [refundModalOpen, setRefundModalOpen] = useState(false);
  const [rfOrderId, setRfOrderId] = useState("");
  const [rfAmount, setRfAmount] = useState("");
  const [rfMethod, setRfMethod] = useState<"wallet" | "razorpay">("wallet");
  const [rfReason, setRfReason] = useState("Admin-approved eligible refund");

  const qs = activeCanteenId ? `?canteen_id=${activeCanteenId}` : "";

  const { data: dash, refetch: refetchDash } = useQuery<MonitorDashboard>({
    queryKey: ["stock-prot-dash", activeCanteenId],
    queryFn: async () => (await api.get(`/stock-protection/dashboard${qs}`)).data,
    refetchInterval: 15_000,
  });

  const { data: reservations = [], refetch: refetchRes } = useQuery<any[]>({
    queryKey: ["stock-prot-res", activeCanteenId, resFilter],
    queryFn: async () => {
      const p = new URLSearchParams();
      if (activeCanteenId) p.set("canteen_id", activeCanteenId);
      if (resFilter) p.set("status", resFilter);
      return (await api.get(`/stock-protection/reservations?${p.toString()}`)).data;
    },
  });

  const { data: refunds = [], refetch: refetchRefs } = useQuery<any[]>({
    queryKey: ["stock-prot-refs", activeCanteenId, refFilter, refMethodFilter],
    queryFn: async () => {
      const p = new URLSearchParams();
      if (activeCanteenId) p.set("canteen_id", activeCanteenId);
      if (refFilter) p.set("status", refFilter);
      if (refMethodFilter) p.set("method", refMethodFilter);
      return (await api.get(`/stock-protection/refunds?${p.toString()}`)).data;
    },
  });

  const { data: timeline } = useQuery<any>({
    queryKey: ["stock-prot-timeline", timelineOrderId],
    enabled: Boolean(timelineOrderId),
    queryFn: async () => (await api.get(`/stock-protection/orders/${timelineOrderId}/timeline`)).data,
  });

  const refreshAll = () => {
    void refetchDash();
    void refetchRes();
    void refetchRefs();
  };

  const handleSweep = async () => {
    setBusy(true);
    try {
      const r = await api.post("/stock-protection/sweep-expired");
      const released = r.data?.reservations?.expired_released ?? 0;
      const retried = r.data?.refunds?.checked ?? 0;
      pushToast(`Sweep complete: ${released} expired released, ${retried} refund(s) checked.`, "success");
      refreshAll();
    } catch (err) {
      pushToast(getApiError(err, "Sweep failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleRetryRefund = async (refundId: string) => {
    setBusy(true);
    try {
      const r = await api.post(`/stock-protection/refunds/${refundId}/retry`);
      pushToast(`Refund status: ${r.data?.refund?.status || "updated"}`, "success");
      refreshAll();
    } catch (err) {
      pushToast(getApiError(err, "Refund retry failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleExportRefundsCsv = async () => {
    try {
      const p = new URLSearchParams();
      if (activeCanteenId) p.set("canteen_id", activeCanteenId);
      if (refFilter) p.set("status", refFilter);
      if (refMethodFilter) p.set("method", refMethodFilter);
      const res = await api.get(`/admin/refunds/export/csv?${p.toString()}`, { responseType: "blob" });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = "collegebites-refunds.csv";
      a.click();
      URL.revokeObjectURL(url);
      pushToast("Refund report CSV downloaded.", "success");
    } catch (err) {
      pushToast(getApiError(err, "Failed to export refunds CSV"), "error");
    }
  };

  const handleCreateManualRefund = async () => {
    if (!rfOrderId.trim() || !rfReason.trim()) {
      pushToast("Enter an Order ID and refund reason.", "error");
      return;
    }
    setBusy(true);
    try {
      const body: Record<string, unknown> = {
        order_id: rfOrderId.trim(),
        method: rfMethod,
        reason: rfReason.trim(),
      };
      if (rfAmount.trim()) body.amount = Number(rfAmount.trim());
      const res = await api.post("/refunds", body);
      pushToast(`Refund ${res.data?.refund_reference} created (${res.data?.status}).`, "success");
      setRefundModalOpen(false);
      setRfOrderId("");
      setRfAmount("");
      refreshAll();
    } catch (err) {
      pushToast(getApiError(err, "Could not create refund"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleSwitchToWallet = async (refundId: string) => {
    setBusy(true);
    try {
      const r = await api.post(`/refunds/${refundId}/select-method`, { method: "wallet" });
      pushToast(`Refund credited to wallet (${r.data?.status}).`, "success");
      refreshAll();
    } catch (err) {
      pushToast(getApiError(err, "Could not switch refund to wallet"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleApproveRefund = async (refundId: string) => {
    setBusy(true);
    try {
      const r = await api.post(`/admin/refunds/${refundId}/approve`);
      pushToast(`Refund approved (${r.data?.status}) via ${r.data?.refund_method}.`, "success");
      refreshAll();
    } catch (err) {
      pushToast(getApiError(err, "Could not approve refund"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleRejectRefund = async (refundId: string) => {
    setBusy(true);
    try {
      await api.post(`/admin/refunds/${refundId}/reject`, {
        reason: "Not eligible under CollegeBites refund policy",
      });
      pushToast("Refund request rejected.", "info");
      refreshAll();
    } catch (err) {
      pushToast(getApiError(err, "Could not reject refund"), "error");
    } finally {
      setBusy(false);
    }
  };

  const c = dash?.counts;
  const kpis = [
    { label: "Active Reservations", value: c?.active_reservations ?? 0, tone: "text-blue-700" },
    { label: "Pending Payments", value: c?.pending_payments ?? 0, tone: "text-amber-700" },
    { label: "Successful Payments", value: c?.successful_payments ?? 0, tone: "text-emerald-700" },
    { label: "Failed Payments", value: c?.failed_payments ?? 0, tone: "text-red-700" },
    { label: "Expired Reservations", value: c?.expired_reservations ?? 0, tone: "text-slate-700" },
    { label: "Auto-Released Units", value: c?.auto_released_stock_units ?? 0, tone: "text-indigo-700" },
    { label: "Refund Pending", value: c?.refund_pending ?? 0, tone: "text-amber-700" },
    { label: "Refund Processing", value: c?.refund_processing ?? 0, tone: "text-blue-700" },
    { label: "Completed Refunds", value: c?.completed_refunds ?? 0, tone: "text-emerald-700" },
    { label: "Failed Refunds", value: c?.failed_refunds ?? 0, tone: "text-red-700" },
    { label: "Wallet Refunds", value: c?.wallet_refunds ?? 0, tone: "text-emerald-700" },
    { label: "Razorpay Refunds", value: c?.razorpay_refunds ?? 0, tone: "text-blue-700" },
    { label: "Reconciliation Issues", value: c?.reconciliation_issues ?? 0, tone: "text-red-700" },
  ];

  return (
    <div className="space-y-4">
      <Card className="p-4 flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-extrabold text-slate-900 flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-[#76010d]" />
            Real-Time Payment &amp; Stock Reservation Monitor
          </h2>
          <p className="text-xs text-slate-500">
            Atomic portion reservations ({dash?.reservation_ttl_minutes ?? 5} min TTL), duplicate-token protection, and automatic refund recovery.
          </p>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={refreshAll}>
            <RefreshCw className="h-3.5 w-3.5" /> Refresh
          </Button>
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void handleSweep()}>
            <RotateCcw className="h-3.5 w-3.5" /> Sweep Expired &amp; Retry Refunds
          </Button>
        </div>
      </Card>

      <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-7 gap-3">
        {kpis.map((k) => (
          <Card key={k.label} className="p-3.5 flex flex-col justify-between">
            <div className="text-[11px] font-semibold text-slate-500 leading-snug">{k.label}</div>
            <div className={`text-2xl font-black tabular-nums mt-1.5 ${k.tone}`}>{k.value}</div>
          </Card>
        ))}
      </div>

      <Card className="p-4 sm:p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="font-bold text-slate-900">Unified Refund Transactions ({refunds.length})</h3>
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" onClick={() => void handleExportRefundsCsv()}>
              <Download className="h-3.5 w-3.5" /> Export CSV
            </Button>
            <Button size="sm" variant="primary" onClick={() => setRefundModalOpen(true)}>
              <PlusCircle className="h-3.5 w-3.5" /> Issue Refund
            </Button>
          </div>
        </div>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between rounded-xl bg-slate-50/80 border border-slate-100 p-2">
          <div className="cb-tab-rail pb-0">
            {["", "REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED", "REFUND_FAILED", "REJECTED"].map((st) => (
              <Button key={st || "all"} size="sm" variant={refFilter === st ? "secondary" : "outline"} onClick={() => setRefFilter(st)}>
                {st || "All Status"}
              </Button>
            ))}
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            {["", "wallet", "razorpay"].map((m) => (
              <Button key={m || "allm"} size="sm" variant={refMethodFilter === m ? "secondary" : "outline"} onClick={() => setRefMethodFilter(m)}>
                {m === "wallet" ? "Wallet" : m === "razorpay" ? "Razorpay" : "All Methods"}
              </Button>
            ))}
          </div>
        </div>
        {refunds.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">No refund transactions recorded.</div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-100">
            <table className="cb-ops-table">
              <thead className="bg-slate-50/70">
                <tr>
                  <th>Refund Ref</th>
                  <th>Order</th>
                  <th>Method</th>
                  <th>Amount</th>
                  <th>Status</th>
                  <th>Retries</th>
                  <th>Reason</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {refunds.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50/60 transition-colors">
                    <td className="font-mono font-semibold whitespace-nowrap">{r.refund_reference}</td>
                    <td className="font-mono whitespace-nowrap">{r.order_number || r.order_id.slice(0, 8)}</td>
                    <td>
                      <Badge tone={r.refund_method === "wallet" ? "green" : "blue"}>
                        {r.refund_method || r.provider || "razorpay"}
                        {r.is_partial ? " (partial)" : ""}
                      </Badge>
                    </td>
                    <td className="font-bold tabular-nums whitespace-nowrap">₹{r.amount}</td>
                    <td>
                      <Badge
                        tone={
                          r.status === "REFUNDED"
                            ? "green"
                            : r.status === "REFUND_FAILED" || r.status === "REJECTED"
                            ? "red"
                            : "amber"
                        }
                      >
                        {r.status}
                      </Badge>
                    </td>
                    <td className="tabular-nums whitespace-nowrap">{r.retry_count}/{r.max_retries}</td>
                    <td className="max-w-[220px] truncate">{r.failure_reason || r.reason}</td>
                    <td>
                      <div className="flex items-center gap-1.5 whitespace-nowrap">
                        <Button size="sm" variant="outline" onClick={() => setTimelineOrderId(r.order_id)}>
                          <Eye className="h-3 w-3" /> Inspect
                        </Button>
                        {r.status === "REFUND_PENDING" && (
                          <>
                            <Button size="sm" variant="primary" disabled={busy} onClick={() => void handleApproveRefund(r.id)}>
                              Approve
                            </Button>
                            <Button size="sm" variant="outline" disabled={busy} onClick={() => void handleRejectRefund(r.id)}>
                              Reject
                            </Button>
                          </>
                        )}
                        {r.status === "REFUND_FAILED" && (
                          <Button size="sm" variant="primary" disabled={busy} onClick={() => void handleRetryRefund(r.id)}>
                            Retry
                          </Button>
                        )}
                        {r.status === "REFUND_FAILED" && r.refund_method !== "wallet" && r.user_id && (
                          <Button size="sm" variant="outline" disabled={busy} onClick={() => void handleSwitchToWallet(r.id)}>
                            Credit Wallet
                          </Button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card className="p-4 sm:p-5 space-y-3">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <h3 className="font-bold text-slate-900 shrink-0">Stock Reservations ({reservations.length})</h3>
          <div className="cb-tab-rail pb-0">
            {["", "RESERVED", "PAYMENT_PENDING", "PAYMENT_SUCCESS", "EXPIRED", "RELEASED", "REFUND_PENDING", "REFUNDED"].map((st) => (
              <Button key={st || "all"} size="sm" variant={resFilter === st ? "secondary" : "outline"} onClick={() => setResFilter(st)}>
                {st || "All"}
              </Button>
            ))}
          </div>
        </div>
        {reservations.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-500">No stock reservations found.</div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-slate-100">
            <table className="cb-ops-table">
              <thead className="bg-slate-50/70">
                <tr>
                  <th>Code</th>
                  <th>Order</th>
                  <th>Items</th>
                  <th>Status</th>
                  <th>Expires</th>
                  <th>Inspect</th>
                </tr>
              </thead>
              <tbody>
                {reservations.map((r) => (
                  <tr key={r.id} className="hover:bg-slate-50/60 transition-colors">
                    <td className="font-mono font-semibold whitespace-nowrap">{r.reservation_code}</td>
                    <td className="font-mono whitespace-nowrap">{r.order_number || r.order_id.slice(0, 8)}</td>
                    <td className="max-w-[260px] truncate">
                      {(r.items || []).map((i: any) => `${i.item_name} ×${i.quantity}`).join(", ")}
                    </td>
                    <td>
                      <Badge
                        tone={
                          r.status === "PAYMENT_SUCCESS" || r.status === "REFUNDED"
                            ? "green"
                            : r.status === "EXPIRED" || r.status === "PAYMENT_FAILED" || r.status === "REFUND_PENDING"
                            ? "red"
                            : "blue"
                        }
                      >
                        {r.status}
                      </Badge>
                    </td>
                    <td className="whitespace-nowrap">{r.expires_at ? new Date(r.expires_at).toLocaleTimeString() : "-"}</td>
                    <td>
                      <Button size="sm" variant="outline" onClick={() => setTimelineOrderId(r.order_id)}>
                        <Eye className="h-3 w-3" /> Timeline
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="p-4 space-y-2">
          <h3 className="font-bold text-slate-900">Recent Payment &amp; Reservation Events</h3>
          <div className="max-h-64 overflow-y-auto space-y-1.5 text-xs">
            {(dash?.recent_events || []).map((ev) => (
              <div key={ev.id} className="flex items-center justify-between border-b border-slate-100 py-1.5 gap-2">
                <div>
                  <span className="font-bold text-slate-800">{ev.event_type}</span>{" "}
                  <span className="text-slate-400">({ev.source})</span>
                  {ev.status_after && <span className="ml-1 text-slate-600">→ {ev.status_after}</span>}
                </div>
                <span className="text-[10px] text-slate-400 shrink-0">
                  {ev.created_at ? new Date(ev.created_at).toLocaleTimeString() : ""}
                </span>
              </div>
            ))}
          </div>
        </Card>

        <Card className="p-4 space-y-2">
          <h3 className="font-bold text-slate-900">Inventory Audit Log</h3>
          <div className="max-h-64 overflow-y-auto space-y-1.5 text-xs">
            {(dash?.recent_inventory_transactions || []).map((tx) => (
              <div key={tx.id} className="flex items-center justify-between border-b border-slate-100 py-1.5 gap-2">
                <div>
                  <span className="font-bold text-slate-800">{tx.transaction_type}</span>{" "}
                  <span className="font-mono text-slate-600">
                    Δ{tx.quantity_delta >= 0 ? `+${tx.quantity_delta}` : tx.quantity_delta}
                  </span>{" "}
                  <span className="text-slate-500">
                    (stock {tx.stock_before ?? "∞"}→{tx.stock_after ?? "∞"}, res {tx.reserved_before ?? 0}→{tx.reserved_after ?? 0})
                  </span>
                </div>
                <span className="text-[10px] text-slate-400 shrink-0">
                  {tx.created_at ? new Date(tx.created_at).toLocaleTimeString() : ""}
                </span>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Modal open={Boolean(timelineOrderId)} onClose={() => setTimelineOrderId(null)} title="Order Payment & Stock Timeline">
        {timeline ? (
          <div className="space-y-3 text-xs max-h-[70vh] overflow-y-auto">
            <div className="rounded-lg bg-slate-50 p-3 space-y-1">
              <div className="font-bold text-slate-900">Order {timeline.order.order_number}</div>
              <div>
                Status: <strong>{timeline.order.status}</strong> • Payment: <strong>{timeline.order.payment_status}</strong> • Amount: ₹{timeline.order.total_amount}
              </div>
              {timeline.order.token_id && <div>Token: <span className="font-mono font-bold">{timeline.order.token_id}</span></div>}
            </div>
            {timeline.reservation && (
              <div>
                <div className="font-bold text-slate-700 mb-1">Reservation {timeline.reservation.reservation_code} ({timeline.reservation.status})</div>
                <ul className="list-disc pl-4 space-y-0.5">
                  {timeline.reservation.items.map((i: any) => (
                    <li key={i.food_item_id}>{i.item_name} ×{i.quantity} — {i.status}</li>
                  ))}
                </ul>
              </div>
            )}
            {timeline.refunds.length > 0 && (
              <div>
                <div className="font-bold text-slate-700 mb-1">Refunds</div>
                {timeline.refunds.map((rf: any) => (
                  <div key={rf.id} className="rounded border p-2 mb-1">
                    {rf.refund_reference} • {rf.status} • ₹{rf.amount} {rf.provider_refund_id ? `• ${rf.provider_refund_id}` : ""}
                  </div>
                ))}
              </div>
            )}
            <div>
              <div className="font-bold text-slate-700 mb-1">Event Audit Trail ({timeline.events.length})</div>
              {timeline.events.map((ev: any) => (
                <div key={ev.id} className="border-b py-1">
                  <strong>{ev.event_type}</strong> ({ev.source}) {ev.status_before || "-"} → {ev.status_after || "-"}
                </div>
              ))}
            </div>
          </div>
        ) : (
          <div className="text-xs text-slate-500">Loading timeline...</div>
        )}
      </Modal>
      <Modal open={refundModalOpen} onClose={() => setRefundModalOpen(false)} title="Issue Full or Partial Refund">
        <div className="space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-bold text-slate-700">Order UUID</label>
            <Input value={rfOrderId} onChange={(e) => setRfOrderId(e.target.value)} placeholder="e.g. 550e8400-e29b-..." />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block font-bold text-slate-700">Partial Amount ₹ (Optional)</label>
              <Input type="number" min="0.01" step="0.01" value={rfAmount} onChange={(e) => setRfAmount(e.target.value)} placeholder="Blank = full remaining" />
            </div>
            <div>
              <label className="mb-1 block font-bold text-slate-700">Refund Method</label>
              <Select value={rfMethod} onChange={(e) => setRfMethod(e.target.value as "wallet" | "razorpay")}>
                <option value="wallet">CollegeBites Wallet (Instant Credit)</option>
                <option value="razorpay">Original Payment Method (Razorpay)</option>
              </Select>
            </div>
          </div>
          <div>
            <label className="mb-1 block font-bold text-slate-700">Reason</label>
            <Input value={rfReason} onChange={(e) => setRfReason(e.target.value)} placeholder="e.g. Item unavailable — partial refund" />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button size="sm" variant="outline" onClick={() => setRefundModalOpen(false)}>Cancel</Button>
            <Button size="sm" variant="primary" disabled={busy} onClick={() => void handleCreateManualRefund()}>
              {busy ? "Processing..." : "Create Refund"}
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  );
};
