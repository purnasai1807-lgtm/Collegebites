import React, { useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { AlertTriangle, CheckCircle2, Clock, QrCode, RefreshCw, ShieldAlert, XCircle } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { shortToken } from "../../utils/token";
import type { CustomQRConfigStatus, CustomQRPayment } from "../../types/customQr";
import { Badge, Button, Card, useToast } from "../ui/Primitives";

interface CustomQRCheckoutCardProps {
  orderNumber: string;
  orderId: string;
  guestToken?: string | null;
  onConfirmed?: () => void;
}

function formatCountdown(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

export const CustomQRCheckoutCard: React.FC<CustomQRCheckoutCardProps> = ({
  orderNumber,
  orderId,
  guestToken,
  onConfirmed,
}) => {
  const { pushToast } = useToast();
  const [payment, setPayment] = useState<CustomQRPayment | null>(null);
  const [config, setConfig] = useState<CustomQRConfigStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [remaining, setRemaining] = useState(0);

  const authHeaders = guestToken ? { "X-Guest-Token": guestToken } : undefined;

  const loadState = async () => {
    try {
      const [cfgRes, payRes] = await Promise.all([
        api.get<CustomQRConfigStatus>("/payments/custom-qr/config"),
        api.get<CustomQRPayment>(`/payments/custom-qr/orders/${orderNumber}`, { headers: authHeaders }),
      ]);
      setConfig(cfgRes.data);
      setPayment(payRes.data);
      setRemaining(payRes.data.remaining_seconds || 0);
      if (payRes.data.status === "SUCCESS") {
        onConfirmed?.();
      }
    } catch {
      // Quietly handle when not found / unconfigured
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderNumber]);

  // Countdown timer driven by server-provided expiry timestamp
  useEffect(() => {
    if (!payment || !["CREATED", "PENDING", "PROCESSING"].includes(payment.status)) return;
    if (!payment.expires_at) return;
    const targetMs = new Date(payment.expires_at).getTime();
    const tick = () => setRemaining(Math.max(0, Math.ceil((targetMs - Date.now()) / 1000)));
    tick();
    const id = setInterval(tick, 1000);
    return () => clearInterval(id);
  }, [payment]);

  // Bounded status polling only while awaiting payment confirmation
  useEffect(() => {
    if (!payment || !["PENDING", "PROCESSING"].includes(payment.status)) return;
    const id = setInterval(async () => {
      try {
        const res = await api.post<CustomQRPayment>(
          `/payments/custom-qr/orders/${orderId}/verify`,
          {},
          { headers: authHeaders }
        );
        setPayment(res.data);
        setRemaining(res.data.remaining_seconds || 0);
        if (res.data.status === "SUCCESS") {
          pushToast(`Payment verified! Token: ${res.data.pickup_token_id || ""}`, "success");
          onConfirmed?.();
        }
      } catch {
        // Keep polling gently if provider is transiently unreachable
      }
    }, 8000);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [payment?.status, orderId]);

  const handleVerifyNow = async () => {
    setBusy(true);
    try {
      const res = await api.post<CustomQRPayment>(
        `/payments/custom-qr/orders/${orderId}/verify`,
        {},
        { headers: authHeaders }
      );
      setPayment(res.data);
      setRemaining(res.data.remaining_seconds || 0);
      if (res.data.status === "SUCCESS") {
        pushToast("Payment verified successfully!", "success");
        onConfirmed?.();
      } else {
        pushToast(`Current status: ${res.data.status}. We never confirm payments without provider verification.`, "info");
      }
    } catch (err) {
      pushToast(getApiError(err, "Unable to verify payment status right now."), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleRegenerate = async () => {
    setBusy(true);
    try {
      const res = await api.post<CustomQRPayment>(
        `/payments/custom-qr/orders/${orderId}/regenerate`,
        {},
        { headers: authHeaders }
      );
      setPayment(res.data);
      setRemaining(res.data.remaining_seconds || 0);
      pushToast("Fresh dynamic UPI QR generated.", "success");
    } catch (err) {
      pushToast(getApiError(err, "Could not generate a new dynamic QR."), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleCancel = async () => {
    setBusy(true);
    try {
      const res = await api.post<CustomQRPayment>(
        `/payments/custom-qr/orders/${orderId}/cancel`,
        {},
        { headers: authHeaders }
      );
      setPayment(res.data);
      pushToast("Pending QR payment cancelled.", "info");
    } catch (err) {
      pushToast(getApiError(err, "Failed to cancel QR payment."), "error");
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <Card className="p-5 text-center text-xs text-slate-500">
        Loading Custom Dynamic UPI QR payment status...
      </Card>
    );
  }

  if (!payment) {
    return (
      <Card className="p-5 border-amber-200 bg-amber-50/70 space-y-2 text-xs text-amber-950">
        <div className="flex items-center gap-2 font-bold">
          <AlertTriangle className="h-4 w-4 text-amber-700" />
          Custom Dynamic UPI QR Activation Pending
        </div>
        <p>
          {config && !config.can_generate_qr
            ? "Custom Dynamic UPI QR provider API credentials are not yet configured on this server. No fake QR is displayed."
            : "No Custom Dynamic UPI QR payment record was found for this order."}
        </p>
      </Card>
    );
  }

  const isOpen = ["CREATED", "PENDING", "PROCESSING"].includes(payment.status);
  const isSuccess = payment.status === "SUCCESS";
  const isFailed = payment.status === "FAILED";
  const isExpired = payment.status === "EXPIRED" || (isOpen && Boolean(payment.expires_at) && remaining === 0);
  const isReview = payment.status === "REVIEW_REQUIRED";

  return (
    <Card className="p-5 space-y-4 border-slate-200">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <QrCode className="h-5 w-5 text-[#76010d]" />
          <div>
            <h2 className="text-sm font-extrabold text-slate-900">Custom Dynamic UPI QR Payment</h2>
            <div className="text-[11px] font-mono text-slate-500">Ref: {payment.merchant_reference}</div>
          </div>
        </div>
        <Badge
          tone={
            isSuccess
              ? "green"
              : isReview || isExpired
              ? "amber"
              : isFailed || payment.status === "CANCELLED"
              ? "red"
              : "blue"
          }
        >
          {payment.status}
        </Badge>
      </div>

      <div className="flex flex-wrap items-center justify-between rounded-xl bg-[#380106] px-4 py-3 text-white">
        <div>
          <div className="text-[11px] text-[#fdedce]/80">Exact Payable Amount</div>
          <div className="text-2xl font-extrabold">₹{payment.amount}</div>
        </div>
        {isOpen && payment.expires_at && (
          <div className="flex items-center gap-1.5 rounded-lg bg-white/10 px-3 py-1.5 text-xs font-mono font-bold">
            <Clock className="h-4 w-4 text-amber-300" />
            {remaining > 0 ? `Expires in ${formatCountdown(remaining)}` : "Expired"}
          </div>
        )}
      </div>

      {isSuccess && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4 text-xs text-emerald-950 space-y-1">
          <div className="flex items-center gap-2 font-extrabold text-sm">
            <CheckCircle2 className="h-5 w-5 text-emerald-600" /> Payment Verified &amp; Confirmed
          </div>
          {payment.pickup_token_id && (
            <div className="font-mono text-2xl font-black text-emerald-900">{shortToken(payment.pickup_token_id)}</div>
          )}
          {payment.provider_transaction_reference && (
            <div className="font-mono text-[11px] text-emerald-800">
              Provider Txn Ref: {payment.provider_transaction_reference}
            </div>
          )}
        </div>
      )}

      {isReview && (
        <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950 flex items-start gap-2">
          <ShieldAlert className="h-4 w-4 text-amber-700 shrink-0 mt-0.5" />
          <div>
            <b>Payment Under Admin Review:</b> {payment.review_reason || "Discrepancy detected. Administrator will verify."}
          </div>
        </div>
      )}

      {(isFailed || payment.status === "CANCELLED") && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-800 flex items-start gap-2">
          <XCircle className="h-4 w-4 text-red-600 shrink-0 mt-0.5" />
          <div>
            <b>Payment {payment.status}:</b> {payment.failure_reason || "Payment did not complete. You can regenerate a fresh QR."}
          </div>
        </div>
      )}

      {isOpen && !isExpired && (
        <div className="grid gap-4 sm:grid-cols-2 items-center">
          <div className="flex flex-col items-center justify-center rounded-xl border border-slate-200 bg-white p-4">
            {payment.qr_image_url ? (
              <img
                src={payment.qr_image_url}
                alt={`Dynamic UPI QR for ${payment.order_number}`}
                className="h-48 w-48 object-contain"
              />
            ) : payment.qr_payload ? (
              <QRCodeSVG value={payment.qr_payload} size={192} includeMargin level="M" />
            ) : (
              <div className="h-48 w-48 flex flex-col items-center justify-center text-center text-xs text-amber-800 bg-amber-50 rounded-lg p-3">
                <AlertTriangle className="h-6 w-6 mb-2 text-amber-600" />
                Activation pending: no provider QR payload received yet.
              </div>
            )}
            {payment.qr_reference && (
              <div className="mt-2 font-mono text-[10px] text-slate-500">QR Ref: {payment.qr_reference}</div>
            )}
          </div>
          <div className="space-y-2 text-xs text-slate-700">
            <div className="font-bold text-slate-900">How to pay with UPI</div>
            <ol className="list-decimal pl-4 space-y-1">
              <li>Open any UPI app (GPay, PhonePe, Paytm, BHIM, etc.).</li>
              <li>Scan this order-specific fixed-amount dynamic QR code.</li>
              <li>Verify the payee and exact amount <b>₹{payment.amount}</b>.</li>
              <li>Complete payment — status updates automatically once verified by our backend.</li>
            </ol>
            <p className="rounded-lg bg-slate-50 p-2 text-[11px] text-slate-500">
              Scanning the QR does not mark an order paid. Pickup tokens are issued strictly after backend verification.
              Never share your UPI PIN or OTP.
            </p>
          </div>
        </div>
      )}

      <div className="flex flex-wrap gap-2">
        {!isSuccess && (
          <Button size="sm" variant="primary" disabled={busy} onClick={() => void handleVerifyNow()}>
            <RefreshCw className={`h-3.5 w-3.5 mr-1 ${busy ? "animate-spin" : ""}`} />
            Check Payment Status
          </Button>
        )}
        {(isFailed || isExpired || payment.status === "CANCELLED") && (
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => void handleRegenerate()}>
            Generate Fresh QR
          </Button>
        )}
        {isOpen && (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void handleCancel()}>
            Cancel Attempt
          </Button>
        )}
      </div>
    </Card>
  );
};

