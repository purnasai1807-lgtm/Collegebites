import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowDownLeft, ArrowUpRight, RotateCcw, ShieldCheck, Wallet as WalletIcon } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useAppStore } from "../../store/useAppStore";
import { openRazorpayCustomCheckout } from "../../utils/razorpay";
import { Badge, Button, Card, Input, Modal, useToast } from "../../components/ui/Primitives";

interface WalletData {
  id: string;
  user_id: string;
  balance: string;
  currency: string;
  spend_only: boolean;
  withdrawal_allowed: boolean;
  updated_at: string;
}

interface WalletTx {
  id: string;
  entry_type: "topup" | "purchase" | "refund";
  direction: "credit" | "debit";
  amount: string;
  balance_after: string;
  reference: string;
  order_id?: string | null;
  description?: string | null;
  created_at: string;
}

interface RefundableSources {
  wallet_balance: string;
  topups: Array<{
    id: string;
    amount: string;
    razorpay_order_id: string;
    razorpay_payment_id?: string | null;
    provider_refund_id?: string | null;
    status: string;
    created_at?: string | null;
    can_auto_refund: boolean;
    ineligible_reason?: string | null;
  }>;
  wallet_credits?: Array<{
    id: string;
    refund_reference: string;
    order_number?: string | null;
    amount: string;
    status: string;
    original_provider_payment_id?: string | null;
    can_auto_refund: boolean;
    ineligible_reason?: string | null;
  }>;
  orders: Array<{
    id: string;
    order_number: string;
    status: string;
    payment_method: string;
    total_amount: string;
    wallet_amount_applied: string;
    created_at?: string | null;
  }>;
}

const PRESET_AMOUNTS = ["50", "100", "200", "500"];

export const WalletPage: React.FC = () => {
  const { user } = useAppStore();
  const { pushToast } = useToast();
  const qc = useQueryClient();
  const [amountInput, setAmountInput] = useState("100");
  const [busy, setBusy] = useState(false);

  // Double-verified instant auto-refund modal state
  const [autoRefundTarget, setAutoRefundTarget] = useState<
    | { kind: "topup"; id: string; label: string; amount: string }
    | { kind: "credit"; id: string; label: string; amount: string }
    | { kind: "order"; id: string; label: string; amount: string }
    | null
  >(null);
  const [refundMethod, setRefundMethod] = useState<"wallet" | "razorpay">("razorpay");
  const [confirmChecked, setConfirmChecked] = useState(false);
  const [confirmText, setConfirmText] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [refundStep, setRefundStep] = useState<1 | 2>(1);

  const { data: wallet, isLoading: walletLoading } = useQuery<WalletData>({
    queryKey: ["wallet", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/wallet")).data,
  });

  const { data: txs = [], isLoading: txLoading } = useQuery<WalletTx[]>({
    queryKey: ["wallet-transactions", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/wallet/transactions?limit=100")).data,
  });

  const { data: refundable, refetch: refetchRefundable } = useQuery<RefundableSources>({
    queryKey: ["wallet-refundable-sources", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/wallet/refundable-sources")).data,
  });

  const refreshWallet = () => {
    qc.invalidateQueries({ queryKey: ["wallet"] });
    qc.invalidateQueries({ queryKey: ["wallet-transactions"] });
    qc.invalidateQueries({ queryKey: ["my-orders"] });
    qc.invalidateQueries({ queryKey: ["my-refunds"] });
    void refetchRefundable();
  };

  const openAutoRefundModal = (
    target:
      | { kind: "topup"; id: string; label: string; amount: string }
      | { kind: "credit"; id: string; label: string; amount: string }
      | { kind: "order"; id: string; label: string; amount: string }
  ) => {
    setAutoRefundTarget(target);
    setRefundMethod(target.kind === "order" ? "wallet" : "razorpay");
    setConfirmChecked(false);
    setConfirmText("");
    setConfirmPassword("");
    setRefundStep(1);
  };

  const executeDoubleVerifiedAutoRefund = async () => {
    if (!autoRefundTarget) return;
    if (!confirmChecked || confirmText.trim().toUpperCase() !== "REFUND" || !confirmPassword) {
      pushToast("Complete all double-verification checks before confirming.", "error");
      return;
    }
    setBusy(true);
    try {
      if (autoRefundTarget.kind === "topup") {
        const res = await api.post(`/wallet/topups/${autoRefundTarget.id}/refund`, {
          confirm_checked: confirmChecked,
          confirmation_text: confirmText.trim(),
          password: confirmPassword,
        });
        pushToast(res.data?.message || `₹${autoRefundTarget.amount} refund initiated.`, "success");
      } else if (autoRefundTarget.kind === "credit") {
        const res = await api.post(`/wallet/credits/${autoRefundTarget.id}/refund-to-source`, {
          confirm_checked: confirmChecked,
          confirmation_text: confirmText.trim(),
          password: confirmPassword,
        });
        pushToast(res.data?.message || `₹${autoRefundTarget.amount} sent back to original payment method.`, "success");
      } else {
        const res = await api.post("/refunds/self-cancel-refund", {
          order_id: autoRefundTarget.id,
          method: refundMethod,
          confirm_checked: confirmChecked,
          confirmation_text: confirmText.trim(),
          password: confirmPassword,
          reason: "Customer double-verified auto-refund from Wallet",
        });
        pushToast(
          res.data?.status === "REFUNDED"
            ? refundMethod === "wallet"
              ? `₹${res.data?.amount} credited instantly to your CollegeBites Wallet!`
              : `₹${res.data?.amount} refunded directly to your original payment method!`
            : `Refund status: ${res.data?.status}. Track it in My Refunds.`,
          "success"
        );
      }
      setAutoRefundTarget(null);
      refreshWallet();
    } catch (err) {
      pushToast(getApiError(err, "Automatic refund failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleTopup = async () => {
    const parsed = Number(amountInput);
    if (!Number.isFinite(parsed) || parsed < 1 || parsed > 50000) {
      pushToast("Enter a valid amount between ₹1 and ₹50,000.", "error");
      return;
    }
    setBusy(true);
    try {
      const res = await api.post("/wallet/topups", { amount: parsed.toFixed(2) });
      const topup = res.data;
      if (topup.razorpay_order_id && topup.razorpay_key_id && !String(topup.razorpay_order_id).startsWith("order_test_")) {
        const opened = await openRazorpayCustomCheckout({
          razorpayOrderId: topup.razorpay_order_id,
          razorpayKeyId: topup.razorpay_key_id,
          amountInr: topup.amount,
          description: "CollegeBites Wallet Top-up",
          prefill: {
            name: user?.full_name,
            email: user?.email || undefined,
            contact: user?.phone || undefined,
          },
          verifyEndpoint: "/wallet/topups/verify",
          extraBody: { topup_id: topup.id },
          onVerified: () => {
            refreshWallet();
            pushToast(`₹${topup.amount} added to your wallet!`, "success");
          },
          onError: (err) => pushToast(getApiError(err, "Top-up verification failed"), "error"),
        });
        if (opened) return;
      }
      pushToast(
        `Top-up order ${topup.razorpay_order_id} created. Wallet is credited only after server verifies Razorpay payment.`,
        "info"
      );
    } catch (err) {
      pushToast(getApiError(err, "Could not initiate wallet top-up"), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 space-y-6">
      <div className="rounded-2xl bg-gradient-to-br from-[#380106] via-[#5d010a] to-[#76010d] p-6 text-white">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-white/15">
              <WalletIcon className="h-6 w-6 text-[#fdedce]" />
            </div>
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-[#fdedce]/80">
                CollegeBites Wallet (Spend-Only)
              </div>
              <div className="text-3xl font-black">
                {walletLoading ? "Loading..." : `₹${wallet?.balance ?? "0.00"}`}
              </div>
            </div>
          </div>
          <div className="rounded-xl bg-white/10 px-3 py-2 text-[11px] text-[#fdedce] flex items-center gap-1.5">
            <ShieldCheck className="h-4 w-4 shrink-0" />
            <span>For CollegeBites orders only • No withdrawals</span>
          </div>
        </div>
      </div>

      <Card className="p-5 space-y-4">
        <div>
          <h2 className="font-extrabold text-slate-900">Top Up with Razorpay</h2>
          <p className="text-xs text-slate-500 mt-0.5">
            Your balance is credited automatically only after our server verifies the Razorpay payment.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {PRESET_AMOUNTS.map((amt) => (
            <button
              key={amt}
              type="button"
              onClick={() => setAmountInput(amt)}
              className={`rounded-lg border px-3 py-1.5 text-xs font-bold transition ${
                amountInput === amt
                  ? "border-[#76010d] bg-[#fdf8f0] text-[#76010d]"
                  : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
              }`}
            >
              +₹{amt}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Input
            type="number"
            min="1"
            max="50000"
            step="0.01"
            value={amountInput}
            onChange={(e) => setAmountInput(e.target.value)}
            placeholder="Amount (₹)"
            className="w-40"
          />
          <Button variant="primary" disabled={busy} onClick={handleTopup}>
            {busy ? "Creating Top-up..." : `Add ₹${amountInput || "0"} via Razorpay`}
          </Button>
        </div>
        <p className="text-[11px] text-slate-500">
          Note: Separate from Meal Plans and Loyalty Points. Wallet credits cannot be withdrawn or transferred.
        </p>
      </Card>

      <Card className="p-5 space-y-4 border-[#76010d]/25 bg-[#fdf8f0]">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="font-extrabold text-[#380106] flex items-center gap-2">
              <RotateCcw className="h-4 w-4 text-[#76010d]" />
              Instant Auto-Refund (Double Verified)
            </h2>
            <p className="text-xs text-slate-600 mt-0.5">
              Refund unspent Razorpay wallet top-ups back to your original payment method, or cancel &amp; auto-refund eligible pre-preparation orders instantly after 2-step verification + password check.
            </p>
          </div>
          <Link to="/orders?tab=refunds">
            <Button size="sm" variant="outline">
              <RotateCcw className="h-3.5 w-3.5" /> My Refunds History
            </Button>
          </Link>
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          {/* Unspent Razorpay Top-ups */}
          <div className="rounded-xl border border-[#76010d]/15 bg-white p-3.5 space-y-2.5">
            <div className="text-xs font-extrabold text-slate-900">
              Unspent Razorpay Wallet Top-Ups ({refundable?.topups?.length ?? 0})
            </div>
            {(refundable?.topups || []).length === 0 ? (
              <div className="text-[11px] text-slate-500">No confirmed Razorpay top-ups found.</div>
            ) : (
              <div className="space-y-2">
                {(refundable?.topups || []).map((t) => (
                  <div key={t.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50 p-2.5 text-xs">
                    <div>
                      <div className="font-extrabold text-slate-900">₹{t.amount}</div>
                      <div className="font-mono text-[10px] text-slate-500">{t.razorpay_order_id}</div>
                      {t.ineligible_reason && (
                        <div className="text-[10px] text-amber-700 mt-0.5">{t.ineligible_reason}</div>
                      )}
                    </div>
                    {t.can_auto_refund ? (
                      <Button
                        size="sm"
                        variant="primary"
                        disabled={busy}
                        onClick={() =>
                          openAutoRefundModal({
                            kind: "topup",
                            id: t.id,
                            label: `Top-up ${t.razorpay_order_id}`,
                            amount: t.amount,
                          })
                        }
                      >
                        Refund Now
                      </Button>
                    ) : t.status === "REFUND_PROCESSING" ? (
                      <div className="flex flex-col items-end gap-1">
                        <Badge tone="amber">{t.status}</Badge>
                        {t.provider_refund_id && (
                          <span className="font-mono text-[10px] text-slate-600">{t.provider_refund_id}</span>
                        )}
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={busy}
                          onClick={async () => {
                            setBusy(true);
                            try {
                              const r = await api.post(`/wallet/topups/${t.id}/sync-refund`);
                              pushToast(r.data?.message || `Status: ${r.data?.status}`, r.data?.status === "REFUNDED" ? "success" : "info");
                              refreshWallet();
                            } catch (err) {
                              pushToast(getApiError(err, "Could not check Razorpay status"), "error");
                            } finally {
                              setBusy(false);
                            }
                          }}
                        >
                          Check Status
                        </Button>
                      </div>
                    ) : (
                      <Badge tone={t.status === "REFUNDED" ? "green" : "amber"}>{t.status}</Badge>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Pre-preparation Paid Orders */}
          <div className="rounded-xl border border-[#76010d]/15 bg-white p-3.5 space-y-2.5">
            <div className="text-xs font-extrabold text-slate-900">
              Pre-Preparation Paid Orders ({refundable?.orders?.length ?? 0})
            </div>
            {(refundable?.orders || []).length === 0 ? (
              <div className="text-[11px] text-slate-500">
                No pre-preparation paid orders right now. Orders already preparing or completed can request review from Order Tracking.
              </div>
            ) : (
              <div className="space-y-2">
                {(refundable?.orders || []).map((o) => (
                  <div key={o.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50 p-2.5 text-xs">
                    <div>
                      <div className="font-extrabold text-slate-900">
                        {o.order_number} • ₹{o.total_amount}
                      </div>
                      <div className="text-[10px] text-slate-500">
                        Status: {o.status} • Paid via {o.payment_method}
                      </div>
                    </div>
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={busy}
                      onClick={() =>
                        openAutoRefundModal({
                          kind: "order",
                          id: o.id,
                          label: `Order ${o.order_number}`,
                          amount: o.total_amount,
                        })
                      }
                    >
                      Cancel &amp; Refund
                    </Button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Remaining unspent wallet refunds (repeat refund to original payment method) */}
        {(refundable?.wallet_credits || []).length > 0 && (
          <div className="rounded-xl border border-[#76010d]/15 bg-white p-3.5 space-y-2.5">
            <div className="text-xs font-extrabold text-slate-900">
              Remaining Wallet Refund Credits ({refundable?.wallet_credits?.length ?? 0})
            </div>
            <p className="text-[11px] text-slate-500">
              Amounts refunded into your wallet earlier that remain unspent can be sent back to your original payment method. Once used for a purchase, they cannot be refunded.
            </p>
            <div className="grid gap-2 md:grid-cols-2">
              {(refundable?.wallet_credits || []).map((c) => (
                <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-100 bg-slate-50 p-2.5 text-xs">
                  <div>
                    <div className="font-extrabold text-slate-900">₹{c.amount} • {c.order_number || c.refund_reference}</div>
                    <div className="font-mono text-[10px] text-slate-500">{c.refund_reference}</div>
                    {c.ineligible_reason && (
                      <div className="text-[10px] text-amber-700 mt-0.5">{c.ineligible_reason}</div>
                    )}
                  </div>
                  {c.can_auto_refund ? (
                    <Button
                      size="sm"
                      variant="primary"
                      disabled={busy}
                      onClick={() =>
                        openAutoRefundModal({
                          kind: "credit",
                          id: c.id,
                          label: `Wallet Refund ${c.refund_reference}`,
                          amount: c.amount,
                        })
                      }
                    >
                      Refund to Source
                    </Button>
                  ) : (
                    <Badge tone={c.status === "REFUNDED" ? "green" : "amber"}>{c.status}</Badge>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>

      <Card className="p-5 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-extrabold text-slate-900">Transaction Ledger</h2>
          <Badge tone="blue">{txs.length} entries</Badge>
        </div>
        {txLoading ? (
          <div className="py-6 text-center text-xs text-slate-500">Loading ledger...</div>
        ) : txs.length === 0 ? (
          <div className="py-6 text-center text-xs text-slate-400">
            No wallet transactions yet. Top up above or receive automatic credits from oversell/rejection refunds.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200 text-[10px] font-bold uppercase text-slate-500">
                <tr>
                  <th className="py-2 pr-3">Date</th>
                  <th className="py-2 pr-3">Type</th>
                  <th className="py-2 pr-3">Description &amp; Reference</th>
                  <th className="py-2 pr-3 text-right">Amount</th>
                  <th className="py-2 text-right">Balance After</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {txs.map((t) => {
                  const isCredit = t.direction === "credit";
                  return (
                    <tr key={t.id}>
                      <td className="py-2.5 pr-3 whitespace-nowrap text-slate-500">
                        {new Date(t.created_at).toLocaleString()}
                      </td>
                      <td className="py-2.5 pr-3">
                        <Badge tone={t.entry_type === "refund" ? "green" : t.entry_type === "topup" ? "blue" : "amber"}>
                          {t.entry_type}
                        </Badge>
                      </td>
                      <td className="py-2.5 pr-3">
                        <div className="font-semibold text-slate-800">{t.description || t.entry_type}</div>
                        <div className="font-mono text-[10px] text-slate-400">{t.reference}</div>
                      </td>
                      <td className={`py-2.5 pr-3 text-right font-extrabold whitespace-nowrap ${isCredit ? "text-emerald-700" : "text-red-700"}`}>
                        <span className="inline-flex items-center gap-0.5">
                          {isCredit ? <ArrowDownLeft className="h-3 w-3" /> : <ArrowUpRight className="h-3 w-3" />}
                          {isCredit ? "+" : "-"}₹{t.amount}
                        </span>
                      </td>
                      <td className="py-2.5 text-right font-bold text-slate-900 whitespace-nowrap">
                        ₹{t.balance_after}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Modal
        open={Boolean(autoRefundTarget)}
        onClose={() => !busy && setAutoRefundTarget(null)}
        title={`Double-Verified Auto-Refund • ${autoRefundTarget?.label || ""}`}
      >
        {autoRefundTarget && (
          <div className="space-y-4 text-xs">
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-950">
              <div className="font-extrabold">Step {refundStep} of 2 — Automatic Refund of ₹{autoRefundTarget.amount}</div>
              <div className="mt-0.5 text-[11px]">
                {autoRefundTarget.kind === "topup"
                  ? "This unspent Razorpay top-up will be debited from your wallet and sent directly back to your original payment method via Razorpay."
                  : "This order will be cancelled immediately, its pickup QR/token revoked, and the amount refunded automatically."}
              </div>
            </div>

            {refundStep === 1 ? (
              <>
                {autoRefundTarget.kind === "order" ? (
                  <div className="grid gap-2 sm:grid-cols-2">
                    <button
                      type="button"
                      onClick={() => setRefundMethod("wallet")}
                      className={`rounded-xl border p-3 text-left transition ${
                        refundMethod === "wallet"
                          ? "border-[#76010d] bg-[#fdf8f0] ring-1 ring-[#76010d]"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <div className="font-extrabold text-[#76010d]">CollegeBites Wallet</div>
                      <div className="text-[11px] text-slate-600 mt-0.5">Instant credit for future orders.</div>
                    </button>
                    <button
                      type="button"
                      onClick={() => setRefundMethod("razorpay")}
                      className={`rounded-xl border p-3 text-left transition ${
                        refundMethod === "razorpay"
                          ? "border-[#76010d] bg-[#fdf8f0] ring-1 ring-[#76010d]"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <div className="font-extrabold text-slate-900">Original Payment Method</div>
                      <div className="text-[11px] text-slate-600 mt-0.5">Sent via Razorpay (bank timing applies).</div>
                    </button>
                  </div>
                ) : (
                  <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-[11px] text-slate-700">
                    Destination: <strong>Original Payment Method (Razorpay)</strong> — bank processing time applies.
                  </div>
                )}
                <div className="flex justify-end gap-2">
                  <Button size="sm" variant="outline" onClick={() => setAutoRefundTarget(null)}>Cancel</Button>
                  <Button size="sm" variant="primary" onClick={() => setRefundStep(2)}>
                    Continue to Double Verification →
                  </Button>
                </div>
              </>
            ) : (
              <div className="space-y-3">
                <label className="flex items-start gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={confirmChecked}
                    onChange={(e) => setConfirmChecked(e.target.checked)}
                    className="mt-0.5"
                  />
                  <span>
                    I double-confirm that I want to automatically refund <strong>₹{autoRefundTarget.amount}</strong>
                    {autoRefundTarget.kind === "order" ? " and permanently cancel this order & pickup token" : " back to my original payment method"}.
                  </span>
                </label>

                <div>
                  <label className="mb-1 block font-bold text-slate-700">
                    Type <span className="font-mono text-[#76010d]">REFUND</span> to confirm
                  </label>
                  <Input
                    value={confirmText}
                    onChange={(e) => setConfirmText(e.target.value)}
                    placeholder="Type REFUND"
                  />
                </div>

                <div>
                  <label className="mb-1 block font-bold text-slate-700">Enter your account password</label>
                  <Input
                    type="password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    placeholder="Your CollegeBites password"
                  />
                </div>

                <div className="flex justify-between gap-2 pt-1">
                  <Button size="sm" variant="outline" disabled={busy} onClick={() => setRefundStep(1)}>
                    ← Back
                  </Button>
                  <Button
                    size="sm"
                    variant="primary"
                    disabled={busy || !confirmChecked || confirmText.trim().toUpperCase() !== "REFUND" || !confirmPassword}
                    onClick={() => void executeDoubleVerifiedAutoRefund()}
                  >
                    {busy ? "Sending Refund..." : `Confirm & Auto-Refund ₹${autoRefundTarget.amount}`}
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
};
