import React, { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Download, Eye, Lock, Receipt, RotateCcw, Search } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { shortToken } from "../../utils/token";
import { useAppStore } from "../../store/useAppStore";
import { useOfflineStore } from "../../store/useOfflineStore";
import { fetchWithOfflineCache } from "../../utils/offlineSync";
import type { Order, ReceiptSnapshot } from "../../types";
import { ReceiptSlip } from "../../components/receipt/ReceiptSlip";
import { BrandEmptyState, BrandLoadingState } from "../../components/branding/BrandLogo";
import { Badge, Button, Card, Input, Modal, useToast } from "../../components/ui/Primitives";

interface PrivateReceiptSummary {
  receipt_id: string;
  receipt_number: string;
  order_id: string;
  order_number: string;
  canteen_name: string;
  counter_name: string;
  order_status: string;
  payment_status: string;
  payment_method: string;
  total_paid: string;
  pickup_token?: string;
  order_date?: string;
  order_time?: string;
  reprint_count: number;
  items: Array<{ item_name: string; quantity: number; line_total: string }>;
  created_at?: string;
}

interface UserRefundRow {
  id: string;
  refund_reference: string;
  order_id: string;
  order_number?: string | null;
  refund_method: "wallet" | "razorpay" | string;
  is_partial?: boolean;
  provider_refund_id?: string | null;
  wallet_transaction_id?: string | null;
  amount: string;
  reason: string;
  status: string;
  requires_admin_approval?: boolean;
  failure_reason?: string | null;
  initiated_at?: string | null;
  completed_at?: string | null;
}

export const MyOrdersPage: React.FC = () => {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, guestOrderTokens, saveGuestOrderToken, setSelectedCanteen } = useAppStore();
  const isOnline = useOfflineStore((s) => s.isOnline);

  const initialTab = searchParams.get("tab");
  const [viewMode, setViewMode] = useState<"receipts" | "orders" | "refunds">(
    initialTab === "refunds" ? "refunds" : initialTab === "orders" ? "orders" : "receipts"
  );
  const [historyFilter, setHistoryFilter] = useState<"all" | "active" | "completed" | "cancelled">("all");
  const [historySearch, setHistorySearch] = useState("");
  const [selectedReceipt, setSelectedReceipt] = useState<ReceiptSnapshot | null>(null);
  const [loadingReceiptId, setLoadingReceiptId] = useState<string | null>(null);
  const [guestLookupOrderNo, setGuestLookupOrderNo] = useState("");
  const [guestLookupContact, setGuestLookupContact] = useState("");
  const [guestLookupBusy, setGuestLookupBusy] = useState(false);

  const { data: orders = [], isLoading: ordersLoading } = useQuery<Order[]>({
    queryKey: ["my-orders", user?.id],
    enabled: Boolean(user?.id),
    queryFn: () =>
      fetchWithOfflineCache(`orders:my:${user?.id}`, async () => (await api.get("/orders/my-orders")).data),
    refetchInterval: isOnline ? 15000 : false,
  });

  const { data: myReceipts = [], isLoading: receiptsLoading } = useQuery<PrivateReceiptSummary[]>({
    queryKey: ["my-receipts", user?.id],
    enabled: Boolean(user?.id),
    queryFn: () =>
      fetchWithOfflineCache(`receipt:my:${user?.id}`, async () => (await api.get("/tokens/receipts/my")).data),
    refetchInterval: isOnline ? 20000 : false,
  });

  const { data: myRefunds = [], isLoading: refundsLoading, refetch: refetchMyRefunds } = useQuery<UserRefundRow[]>({
    queryKey: ["my-refunds", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/refunds/my")).data,
    refetchInterval: isOnline ? 20000 : false,
  });

  const handleSwitchRefundMethod = async (refundId: string, method: "wallet" | "razorpay") => {
    try {
      const res = await api.post(`/refunds/${refundId}/select-method`, { method });
      pushToast(
        res.data?.status === "REFUNDED"
          ? "Refund credited to your CollegeBites Wallet!"
          : `Preferred method updated to ${method === "wallet" ? "CollegeBites Wallet" : "Original Payment Method"}.`,
        "success"
      );
      void refetchMyRefunds();
      qc.invalidateQueries({ queryKey: ["wallet"] });
      qc.invalidateQueries({ queryKey: ["wallet-transactions"] });
    } catch (err) {
      pushToast(getApiError(err, "Could not update refund method"), "error");
    }
  };

  const handleReorder = async (o: Order) => {
    try {
      const res = await api.post<{
        added_count: number;
        skipped_items?: { item_name: string; reason: string }[];
      }>(`/orders/${o.id}/reorder`, {});
      const added = Number(res.data?.added_count || 0);
      const skipped = res.data?.skipped_items || [];
      if (added === 0) {
        pushToast("No reorderable menu items are currently available for this order", "error");
        return;
      }
      setSelectedCanteen(o.canteen_id);
      qc.invalidateQueries({ queryKey: ["cart", o.canteen_id] });
      pushToast(
        skipped.length > 0
          ? `Added ${added} item(s). Unavailable: ${skipped.map((s) => s.item_name).join(", ")}`
          : "Items added back to cart at current menu prices!",
        skipped.length > 0 ? "info" : "success"
      );
      navigate("/checkout");
    } catch (err) {
      pushToast(getApiError(err, "Some items are currently unavailable to reorder"), "error");
    }
  };

  const handleViewPrivateReceipt = async (receiptOrOrderId: string) => {
    setLoadingReceiptId(receiptOrOrderId);
    try {
      const res = await api.get<ReceiptSnapshot>(`/tokens/receipts/${encodeURIComponent(receiptOrOrderId)}`);
      setSelectedReceipt(res.data);
    } catch (err) {
      pushToast(getApiError(err, "Could not load your private receipt"), "error");
    } finally {
      setLoadingReceiptId(null);
    }
  };

  const handleDownloadPrivateReceiptPdf = async (receiptOrOrderId: string, orderNumber: string) => {
    try {
      const res = await api.get(`/tokens/receipts/${encodeURIComponent(receiptOrOrderId)}/pdf?format=a4`, {
        responseType: "blob",
      });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = `CollegeBites-${orderNumber}-a4.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      pushToast(getApiError(err, "Failed to download receipt PDF"), "error");
    }
  };

  if (!user) {
    const savedGuestEntries = Object.entries(guestOrderTokens || {});
    const handleGuestLookup = async (e: React.FormEvent) => {
      e.preventDefault();
      if (!guestLookupOrderNo.trim() || !guestLookupContact.trim()) return;
      setGuestLookupBusy(true);
      try {
        const res = await api.post<Order[]>("/orders/guest/lookup", {
          order_number: guestLookupOrderNo.trim().toUpperCase(),
          guest_contact: guestLookupContact.trim(),
        });
        const match = (res.data || [])[0];
        if (!match) {
          pushToast("No matching guest order found for that order number and contact.", "error");
          return;
        }
        if (match.guest_access_token) {
          saveGuestOrderToken(match.order_number, match.guest_access_token);
        }
        navigate(`/orders/${encodeURIComponent(match.order_number)}`);
      } catch (err) {
        pushToast(getApiError(err, "Could not locate guest order"), "error");
      } finally {
        setGuestLookupBusy(false);
      }
    };
    return (
      <div className="mx-auto max-w-2xl px-4 py-10 space-y-5">
        <Card className="p-6 sm:p-8 text-center space-y-4">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-[#fdf8f0] border border-[#76010d]/20 text-[#76010d]">
            <Lock className="h-6 w-6" />
          </div>
          <h1 className="text-2xl font-extrabold text-slate-900">Sign In to Access My Orders &amp; Receipts</h1>
          <p className="text-sm text-slate-600 max-w-md mx-auto">
            Order tokens and receipts in CollegeBites are strictly private to each customer account. Sign in to view
            your complete history, or look up a guest order below.
          </p>
          <div className="flex flex-wrap items-center justify-center gap-3 pt-1">
            <Link to="/login">
              <Button>Sign In to View My Receipts</Button>
            </Link>
            <Link to="/register">
              <Button variant="outline">Create Account</Button>
            </Link>
          </div>
        </Card>

        {savedGuestEntries.length > 0 && (
          <Card className="p-5 space-y-3">
            <h2 className="text-sm font-extrabold text-slate-900">Recent Guest Orders on This Device</h2>
            <div className="space-y-2">
              {savedGuestEntries.map(([ordNo]) => (
                <div key={ordNo} className="flex items-center justify-between rounded-xl border border-slate-200 px-3 py-2 text-xs">
                  <span className="font-mono font-bold text-slate-900">{ordNo}</span>
                  <Link to={`/orders/${encodeURIComponent(ordNo)}`}>
                    <Button size="sm" variant="outline">
                      Track &amp; Receipt <ArrowRight className="h-3.5 w-3.5" />
                    </Button>
                  </Link>
                </div>
              ))}
            </div>
          </Card>
        )}

        <Card className="p-5 space-y-3">
          <h2 className="text-sm font-extrabold text-slate-900">Track a Guest Order</h2>
          <p className="text-xs text-slate-500">
            Enter your Order Number and the mobile number or email used during guest checkout.
          </p>
          <form onSubmit={handleGuestLookup} className="grid gap-2.5 sm:grid-cols-3">
            <Input
              required
              value={guestLookupOrderNo}
              onChange={(e) => setGuestLookupOrderNo(e.target.value)}
              placeholder="Order # (e.g. CB-2026...)"
            />
            <Input
              required
              value={guestLookupContact}
              onChange={(e) => setGuestLookupContact(e.target.value)}
              placeholder="Mobile number or email"
            />
            <Button type="submit" disabled={guestLookupBusy}>
              {guestLookupBusy ? "Searching..." : "Find Guest Order"}
            </Button>
          </form>
        </Card>
      </div>
    );
  }

  const q = historySearch.trim().toLowerCase();
  const filteredReceipts = myReceipts.filter((r) => {
    if (!q) return true;
    return (
      r.order_number.toLowerCase().includes(q) ||
      r.receipt_number.toLowerCase().includes(q) ||
      (r.pickup_token || "").toLowerCase().includes(q) ||
      r.items.some((i) => i.item_name.toLowerCase().includes(q))
    );
  });

  const filteredOrders = orders.filter((o) => {
    if (
      historyFilter === "active" &&
      !["PAYMENT_PENDING", "PAYMENT_CONFIRMED", "PLACED", "ACCEPTED", "PREPARING", "READY"].includes(o.status)
    )
      return false;
    if (historyFilter === "completed" && o.status !== "COMPLETED") return false;
    if (historyFilter === "cancelled" && !["CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(o.status)) return false;
    if (!q) return true;
    return (
      o.order_number.toLowerCase().includes(q) ||
      (o.pickup_token_code || "").toLowerCase().includes(q) ||
      o.items.some((i) => i.item_name.toLowerCase().includes(q))
    );
  });

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold text-slate-900">My Orders &amp; My Receipts</h1>
          <p className="text-xs text-slate-500">
            Account-exclusive view for {user.full_name} — only your personal orders, receipts, and payment status are accessible.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant={viewMode === "receipts" ? "primary" : "outline"}
            onClick={() => setViewMode("receipts")}
          >
            <Receipt className="h-3.5 w-3.5" /> My Receipts ({myReceipts.length})
          </Button>
          <Button
            size="sm"
            variant={viewMode === "orders" ? "primary" : "outline"}
            onClick={() => setViewMode("orders")}
          >
            My Orders ({orders.length})
          </Button>
          <Button
            size="sm"
            variant={viewMode === "refunds" ? "primary" : "outline"}
            onClick={() => setViewMode("refunds")}
          >
            <RotateCcw className="h-3.5 w-3.5" /> My Refunds ({myRefunds.length})
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        {viewMode === "orders" ? (
          <div className="flex flex-wrap gap-1.5">
            {(["all", "active", "completed", "cancelled"] as const).map((tabKey) => (
              <Button
                key={tabKey}
                size="sm"
                variant={historyFilter === tabKey ? "secondary" : "outline"}
                onClick={() => setHistoryFilter(tabKey)}
              >
                {tabKey === "all"
                  ? "All Orders"
                  : tabKey === "active"
                  ? "Active"
                  : tabKey === "completed"
                  ? "Completed"
                  : "Cancelled / Failed"}
              </Button>
            ))}
          </div>
        ) : (
          <div className="text-xs font-semibold text-slate-500">
            Showing verified private receipts belonging only to your account
          </div>
        )}
        <div className="relative w-full sm:w-64">
          <Input
            value={historySearch}
            onChange={(e) => setHistorySearch(e.target.value)}
            placeholder="Search order, receipt, or dish..."
          />
          <Search className="pointer-events-none absolute right-2.5 top-2.5 h-3.5 w-3.5 text-slate-400" />
        </div>
      </div>

      {viewMode === "refunds" ? (
        refundsLoading ? (
          <BrandLoadingState message="Loading your refund requests..." />
        ) : myRefunds.length === 0 ? (
          <BrandEmptyState
            title="No refunds yet"
            description="Open any paid order in My Orders and tap Request Refund (choose CollegeBites Wallet or Original Payment Method)."
            action={
              <Button size="sm" onClick={() => setViewMode("orders")}>
                Go to My Orders →
              </Button>
            }
          />
        ) : (
          <div className="space-y-3">
            {myRefunds.map((rf) => (
              <Card key={rf.id} className="p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono font-extrabold text-slate-900">{rf.refund_reference}</span>
                      <span className="text-xs font-semibold text-slate-600">{rf.order_number || rf.order_id.slice(0, 8)}</span>
                      <Badge
                        tone={
                          rf.status === "REFUNDED"
                            ? "green"
                            : rf.status === "REFUND_FAILED" || rf.status === "REJECTED"
                            ? "red"
                            : "amber"
                        }
                      >
                        {rf.status}
                      </Badge>
                      <Badge tone={rf.refund_method === "wallet" ? "green" : "blue"}>
                        {rf.refund_method === "wallet" ? "CollegeBites Wallet" : "Original Payment Method"}
                      </Badge>
                    </div>
                    <div className="mt-1 text-xs text-slate-600">
                      {rf.reason}
                      {rf.failure_reason ? ` • ${rf.failure_reason}` : ""}
                    </div>
                    {(rf.provider_refund_id || rf.wallet_transaction_id) && (
                      <div className="mt-1 font-mono text-[10px] text-slate-400">
                        Ref: {rf.provider_refund_id || rf.wallet_transaction_id}
                      </div>
                    )}
                  </div>
                  <div className="text-right">
                    <div className="text-lg font-black text-slate-900">₹{rf.amount}</div>
                    <div className="text-[10px] text-slate-500">
                      {rf.requires_admin_approval
                        ? "Awaiting admin review"
                        : rf.completed_at
                        ? `Completed ${new Date(rf.completed_at).toLocaleDateString()}`
                        : rf.initiated_at
                        ? new Date(rf.initiated_at).toLocaleDateString()
                        : ""}
                    </div>
                  </div>
                </div>
                {["REFUND_PENDING", "REFUND_FAILED"].includes(rf.status) && (
                  <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2.5 text-xs">
                    <span className="font-semibold text-slate-600">Refund Method:</span>
                    <Button
                      size="sm"
                      variant={rf.refund_method === "wallet" ? "primary" : "outline"}
                      onClick={() => void handleSwitchRefundMethod(rf.id, "wallet")}
                    >
                      CollegeBites Wallet
                    </Button>
                    <Button
                      size="sm"
                      variant={rf.refund_method === "razorpay" ? "primary" : "outline"}
                      onClick={() => void handleSwitchRefundMethod(rf.id, "razorpay")}
                    >
                      Original Payment Method
                    </Button>
                  </div>
                )}
              </Card>
            ))}
          </div>
        )
      ) : viewMode === "receipts" ? (
        receiptsLoading ? (
          <BrandLoadingState message="Loading your private receipts..." />
        ) : filteredReceipts.length === 0 ? (
          <BrandEmptyState
            title="No paid receipts yet"
            description="Complete an order checkout to receive your private QR pickup receipt here."
            action={
              <Link to="/">
                <Button size="sm">Browse Menus →</Button>
              </Link>
            }
          />
        ) : (
          <div className="space-y-3">
            {filteredReceipts.map((r) => (
              <Card key={r.receipt_id} className="p-4 flex flex-wrap items-center justify-between gap-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-extrabold text-slate-900">{r.order_number}</span>
                    <span className="text-xs font-mono text-slate-500">{r.receipt_number}</span>
                    {r.pickup_token && <Badge tone="default">Token {r.pickup_token}</Badge>}
                    <Badge tone={r.order_status === "COMPLETED" || r.order_status === "READY" ? "green" : "blue"}>
                      Order: {r.order_status}
                    </Badge>
                    <Badge tone={r.payment_status === "CONFIRMED" ? "green" : "amber"}>
                      Payment: {r.payment_status}
                    </Badge>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    {r.canteen_name} / {r.counter_name} • {r.order_date} {r.order_time} •{" "}
                    {r.items.map((i) => `${i.quantity}x ${i.item_name}`).join(", ")}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <div className="mr-2 text-right">
                    <div className="font-extrabold text-slate-900">₹{r.total_paid}</div>
                    <div className="text-[11px] uppercase text-slate-500">{r.payment_method}</div>
                  </div>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={loadingReceiptId === r.receipt_id}
                    onClick={() => void handleViewPrivateReceipt(r.receipt_id)}
                  >
                    <Eye className="h-3.5 w-3.5" /> View Receipt
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => void handleDownloadPrivateReceiptPdf(r.receipt_id, r.order_number)}
                  >
                    <Download className="h-3.5 w-3.5" /> Download Receipt
                  </Button>
                  <Link to={`/orders/${r.order_number}`}>
                    <Button size="sm" variant="ghost">
                      Track <ArrowRight className="h-3.5 w-3.5" />
                    </Button>
                  </Link>
                </div>
              </Card>
            ))}
          </div>
        )
      ) : ordersLoading ? (
        <BrandLoadingState message="Loading your private order history..." />
      ) : filteredOrders.length === 0 ? (
        <BrandEmptyState
          title="No matching orders"
          description="Explore campus canteens to place your next meal order."
          action={
            <Link to="/">
              <Button size="sm">Browse menus →</Button>
            </Link>
          }
        />
      ) : (
        <div className="space-y-3">
          {filteredOrders.map((o) => (
            <Card key={o.id} className="p-4 flex flex-wrap items-center justify-between gap-4">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-extrabold text-slate-900">{o.order_number}</span>
                  {o.pickup_token_code && <Badge tone="default">Token {shortToken(o.pickup_token_code)}</Badge>}
                  <Badge tone={o.status === "COMPLETED" || o.status === "READY" ? "green" : "blue"}>
                    Order: {o.status}
                  </Badge>
                  <Badge tone={o.payment_status === "CONFIRMED" ? "green" : o.payment_status === "REFUNDED" ? "blue" : "amber"}>
                    Payment: {o.payment_status}
                  </Badge>
                  {o.refund_status && o.refund_status !== "NOT_REQUIRED" && (
                    <Badge tone={o.refund_status === "REFUNDED" || o.refund_status === "COMPLETED" ? "green" : o.refund_status === "REFUND_FAILED" ? "red" : "amber"}>
                      Refund: {o.refund_status}{o.refund_method ? ` (${o.refund_method})` : ""}{o.refund_amount ? ` ₹${o.refund_amount}` : ""}
                    </Badge>
                  )}
                </div>
                <div className="mt-1 text-xs text-slate-500">
                  {o.canteen_name} / {o.counter_name} • {new Date(o.created_at).toLocaleString()} •{" "}
                  {o.items.map((i) => `${i.quantity}x ${i.item_name}`).join(", ")}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="mr-2 text-right">
                  <div className="font-extrabold text-slate-900">₹{o.total_amount}</div>
                  <div className="text-[11px] uppercase text-slate-500">{o.payment_method}</div>
                </div>
                <Button size="sm" variant="ghost" onClick={() => void handleReorder(o)}>
                  <RotateCcw className="h-3.5 w-3.5" /> Reorder
                </Button>
                {o.payment_status === "CONFIRMED" && (
                  <>
                    <Button
                      size="sm"
                      variant="secondary"
                      disabled={loadingReceiptId === o.id}
                      onClick={() => void handleViewPrivateReceipt(o.id)}
                    >
                      <Eye className="h-3.5 w-3.5" /> View Receipt
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => void handleDownloadPrivateReceiptPdf(o.id, o.order_number)}
                    >
                      <Download className="h-3.5 w-3.5" /> Download Receipt
                    </Button>
                  </>
                )}
                <Link to={`/orders/${o.order_number}`}>
                  <Button size="sm" variant="outline">
                    {["CONFIRMED", "PAID", "PARTIALLY_REFUNDED"].includes(o.payment_status) && (!o.refund_status || o.refund_status === "REJECTED")
                      ? "Track / Refund"
                      : "Track"}{" "}
                    <ArrowRight className="h-3.5 w-3.5" />
                  </Button>
                </Link>
              </div>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={Boolean(selectedReceipt)}
        onClose={() => setSelectedReceipt(null)}
        title={`Private Receipt • ${selectedReceipt?.order_number || ""}`}
      >
        {selectedReceipt && (
          <ReceiptSlip
            receipt={selectedReceipt}
            onPrinted={() => void handleViewPrivateReceipt(selectedReceipt.order_number)}
          />
        )}
      </Modal>
    </div>
  );
};
