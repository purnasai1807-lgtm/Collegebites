import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ArrowDownLeft, ArrowUpRight, RotateCcw, ShieldCheck, Wallet as WalletIcon } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useAppStore } from "../../store/useAppStore";
import { openRazorpayCustomCheckout } from "../../utils/razorpay";
import { Badge, Button, Card, Input, useToast } from "../../components/ui/Primitives";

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

const PRESET_AMOUNTS = ["50", "100", "200", "500"];

export const WalletPage: React.FC = () => {
  const { user } = useAppStore();
  const { pushToast } = useToast();
  const qc = useQueryClient();
  const [amountInput, setAmountInput] = useState("100");
  const [busy, setBusy] = useState(false);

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

  const refreshWallet = () => {
    qc.invalidateQueries({ queryKey: ["wallet"] });
    qc.invalidateQueries({ queryKey: ["wallet-transactions"] });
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

      <Card className="p-4 flex flex-wrap items-center justify-between gap-3 border-[#76010d]/20 bg-[#fdf8f0]">
        <div className="text-xs text-slate-700">
          <div className="font-extrabold text-[#380106]">Need a refund for a paid order?</div>
          <div>Submit a refund request and choose CollegeBites Wallet or Original Payment Method.</div>
        </div>
        <Link to="/orders?tab=refunds">
          <Button size="sm" variant="outline">
            <RotateCcw className="h-3.5 w-3.5" /> My Refunds
          </Button>
        </Link>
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
    </div>
  );
};
