import React, { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { QRCodeSVG } from "qrcode.react";
import {
  AlertTriangle,
  BellRing,
  CheckCircle2,
  Clock,
  Download,
  HelpCircle,
  Maximize2,
  PackageCheck,
  QrCode,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Utensils,
  XCircle,
} from "lucide-react";
import { api, getApiError } from "../../api/client";
import { shortToken } from "../../utils/token";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import { useOfflineStore } from "../../store/useOfflineStore";
import { fetchWithOfflineCache, readOfflineCache, saveOfflineCache } from "../../utils/offlineSync";
import type { Order, ReceiptSnapshot } from "../../types";
import { enableBrowserPushNotifications, playOrderAlertChime, showBrowserNotification } from "../../utils/notifications";
import { computeClockOffsetMs, computeServerSyncedCountdown, formatMmSs } from "../../utils/countdown";
import { BrandLoadingState, BrandLogo } from "../../components/branding/BrandLogo";
import { ReceiptSlip } from "../../components/receipt/ReceiptSlip";
import { Badge, Button, Card, ConfirmModal, Modal, useToast } from "../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../components/ui/RealtimeStatusBadge";
import { getPublicRazorpayKeyId, openRazorpayModal } from "../../utils/razorpay";
import { CustomQRCheckoutCard } from "../../components/payments/CustomQRCheckoutCard";

const LIFECYCLE_STEPS = [
  { key: "PAYMENT_PENDING", label: "Order Received" },
  { key: "QUEUED", label: "Preparing" },
  { key: "READY", label: "Ready for Pickup" },
  { key: "COLLECTED", label: "Collected" },
];

const OrderCountdownBar: React.FC<{
  order: Order;
  clockOffsetMs: number;
  onThresholdCrossed: () => void;
}> = React.memo(({ order, clockOffsetMs, onThresholdCrossed }) => {
  const isTerminal = ["COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(order.status);
  const isPrepComplete = isTerminal || order.status === "READY";
  const [nowMs, setNowMs] = useState(() => Date.now());
  const syncedStagesRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    if (isTerminal) return;
    const id = setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        setNowMs(Date.now());
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [isTerminal]);

  const snap = computeServerSyncedCountdown({
    status: order.status,
    paidAtIso: order.paid_at,
    confirmedAtIso: order.confirmed_at,
    createdAtIso: order.created_at,
    prepDeadlineIso: order.prep_deadline_at,
    estimatedPickupIso: order.estimated_pickup_at,
    isDelayed: Boolean(order.is_delayed),
    clockOffsetMs,
    nowMs,
  });

  const syncedServerNowMs = nowMs + clockOffsetMs;
  const qrExpiryIso = order.qr_expires_at || order.prep_deadline_at || null;
  const qrExpiryMs = qrExpiryIso ? new Date(qrExpiryIso).getTime() : snap.targetMs;
  const qrRemSecs = Math.max(0, Math.ceil((qrExpiryMs - syncedServerNowMs) / 1000));
  const isReadyAndQrExpired = order.status === "READY" && (Boolean(order.qr_is_expired) || qrRemSecs <= 0);
  const isReadyQrWarning5m = order.status === "READY" && !isReadyAndQrExpired && qrRemSecs <= 5 * 60;
  const isReadyQrWarning10m = order.status === "READY" && !isReadyAndQrExpired && qrRemSecs > 5 * 60 && qrRemSecs <= 10 * 60;

  // Trigger one authoritative backend sync when crossing 10:00, 05:00, or 00:00 so
  // warnings/delay flags persist immediately even without external cron workers.
  useEffect(() => {
    if (isPrepComplete) return;
    if (snap.stage === "warning_10m" && !order.warning_10_sent_at && !syncedStagesRef.current.has("warning_10m")) {
      syncedStagesRef.current.add("warning_10m");
      onThresholdCrossed();
    } else if (snap.stage === "warning_5m" && !order.warning_5_sent_at && !syncedStagesRef.current.has("warning_5m")) {
      syncedStagesRef.current.add("warning_5m");
      onThresholdCrossed();
    } else if (snap.stage === "delayed" && !order.is_delayed && !syncedStagesRef.current.has("delayed")) {
      syncedStagesRef.current.add("delayed");
      onThresholdCrossed();
    }
  }, [isPrepComplete, snap.stage, order.warning_10_sent_at, order.warning_5_sent_at, order.is_delayed, onThresholdCrossed]);

  const barTone =
    isReadyAndQrExpired
      ? "bg-red-600"
      : isReadyQrWarning5m
      ? "bg-orange-600"
      : isReadyQrWarning10m
      ? "bg-amber-500"
      : snap.stage === "ready" || snap.stage === "collected"
      ? "bg-emerald-500"
      : snap.stage === "delayed"
      ? "bg-red-600"
      : snap.stage === "warning_5m"
      ? "bg-orange-600"
      : snap.stage === "warning_10m"
      ? "bg-amber-500"
      : "bg-[#76010d]";

  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs font-semibold text-slate-700">
          {snap.stage === "ready" ? (
            isReadyAndQrExpired ? (
              <span className="text-red-700 font-extrabold">
                30-min QR pickup window ended — show your QR to staff at {order.counter_name} for authorized extension.
              </span>
            ) : (
              <span className="text-emerald-700 font-extrabold">
                Order READY at {order.counter_name}! QR valid for{" "}
                <strong className="font-mono text-sm">{formatMmSs(qrRemSecs)}</strong>{" "}
                (until {new Date(qrExpiryMs).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}).
              </span>
            )
          ) : snap.stage === "delayed" ? (
            <span className="text-red-700 font-extrabold">
              30-min target passed — Order marked DELAYED (still active in kitchen queue; QR stays valid).
            </span>
          ) : (
            <span>
              30-min QR &amp; Prep Validity:{" "}
              <strong className="font-mono text-sm text-[#380106]">{formatMmSs(qrRemSecs)}</strong> remaining{" "}
              <span className="text-slate-500">
                (Expires {new Date(qrExpiryMs).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})
              </span>
            </span>
          )}
        </div>
        <span
          className={`rounded-full px-2.5 py-0.5 text-xs font-black font-mono ${
            isReadyAndQrExpired || snap.stage === "delayed"
              ? "bg-red-100 text-red-800"
              : isReadyQrWarning5m || snap.stage === "warning_5m"
              ? "bg-orange-100 text-orange-800"
              : isReadyQrWarning10m || snap.stage === "warning_10m"
              ? "bg-amber-100 text-amber-800"
              : snap.stage === "ready"
              ? "bg-emerald-100 text-emerald-800"
              : "bg-[#fdf8f0] text-[#76010d]"
          }`}
        >
          {snap.stage === "ready"
            ? isReadyAndQrExpired
              ? "QR EXPIRED"
              : `READY • ${formatMmSs(qrRemSecs)}`
            : snap.stage === "delayed"
            ? "00:00 • DELAYED"
            : formatMmSs(qrRemSecs)}
        </span>
      </div>

      <div className="h-2.5 w-full rounded-full bg-slate-100 overflow-hidden">
        <div className={`h-full transition-all duration-500 ${barTone}`} style={{ width: `${snap.progressPct}%` }} />
      </div>

      {order.qr_extended_until && (
        <div className="flex items-start gap-2 rounded-xl border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-950">
          <ShieldCheck className="h-4 w-4 shrink-0 text-emerald-600 mt-0.5" />
          <span>
            <strong>Authorized QR Validity Extension Active:</strong> Valid until{" "}
            <strong>
              {new Date(order.qr_extended_until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
            </strong>
            {order.qr_extension_reason ? ` (${order.qr_extension_reason})` : ""}.
          </span>
        </div>
      )}
      {(isReadyQrWarning10m || isReadyQrWarning5m) && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 mt-0.5" />
          <span>
            <strong>Pickup QR Expiring Soon:</strong> Please collect your order at{" "}
            <strong>{order.counter_name}</strong> within <strong>{formatMmSs(qrRemSecs)}</strong>.
          </span>
        </div>
      )}
      {isReadyAndQrExpired && (
        <div className="flex items-start gap-2 rounded-xl border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-950">
          <AlertTriangle className="h-4 w-4 shrink-0 text-red-600 mt-0.5" />
          <span>
            <strong>QR 30-Minute Validity Ended:</strong> Present your token{" "}
            <strong>{order.pickup_token_code}</strong> and QR code at <strong>{order.counter_name}</strong> so
            authorized counter staff can verify and extend pickup.
          </span>
        </div>
      )}

      {snap.stage === "warning_10m" && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 mt-0.5" />
          <span>
            <strong>10-Minute Warning:</strong> Under 10 minutes left on the 30-minute preparation window. Your order
            remains queued for <strong>{order.counter_name}</strong>.
          </span>
        </div>
      )}
      {snap.stage === "warning_5m" && (
        <div className="flex items-start gap-2 rounded-xl border border-orange-300 bg-orange-50 px-3 py-2 text-xs text-orange-950">
          <AlertTriangle className="h-4 w-4 shrink-0 text-orange-600 mt-0.5" />
          <span>
            <strong>5-Minute Urgent Warning:</strong> Final 5 minutes remaining on the preparation target. The kitchen
            is finalizing your order for <strong>{order.counter_name}</strong>.
          </span>
        </div>
      )}
      {snap.stage === "delayed" && (
        <div className="flex items-start gap-2 rounded-xl border border-red-300 bg-red-50 px-3 py-2.5 text-xs text-red-950">
          <AlertTriangle className="h-4 w-4 shrink-0 text-red-600 mt-0.5" />
          <span>
            <strong>ORDER DELAYED:</strong> Preparation exceeded the 30-minute target. Your order stays prioritized in
            the active kitchen queue and your <strong>Pickup QR remains 100% valid</strong>. You will be alerted as soon
            as the kitchen marks it READY.
          </span>
        </div>
      )}
    </div>
  );
});

export const OrderTrackingPage: React.FC = () => {
  const { orderNumber } = useParams<{ orderNumber: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, accessToken, guestOrderTokens, saveGuestOrderToken, setSelectedCanteen } = useAppStore();
  const isOnline = useOfflineStore((s) => s.isOnline);
  const offlineCachedOrder = useMemo(
    () => (orderNumber && user?.id ? readOfflineCache<Order>(`order:${user.id}:${orderNumber}`) : null),
    [orderNumber, user?.id, isOnline]
  );

  const urlGuestToken = searchParams.get("guest_token") || undefined;
  useEffect(() => {
    if (orderNumber && urlGuestToken && guestOrderTokens[orderNumber] !== urlGuestToken) {
      saveGuestOrderToken(orderNumber, urlGuestToken);
    }
  }, [orderNumber, urlGuestToken, guestOrderTokens, saveGuestOrderToken]);

  const guestToken = (orderNumber ? guestOrderTokens[orderNumber] : undefined) || urlGuestToken;
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  const [qrModalOpen, setQrModalOpen] = useState(false);
  const [downloadingQr, setDownloadingQr] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selectingMethod, setSelectingMethod] = useState<string | null>(null);
  const [refundModalOpen, setRefundModalOpen] = useState(false);
  const [reqRefundMethod, setReqRefundMethod] = useState<"wallet" | "razorpay">("wallet");
  const [reqRefundReason, setReqRefundReason] = useState("");
  const qrCardSvgWrapRef = useRef<HTMLDivElement | null>(null);
  const [notifPerm, setNotifPerm] = useState<string>(() =>
    typeof window !== "undefined" && "Notification" in window ? Notification.permission : "unsupported"
  );
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const realtimeLiveRef = useRef(false);
  const prevTrackStateRef = useRef<{ status: string; delayed: number; warningStage: string | null; isDelayed: boolean } | null>(null);
  const effectiveToken = guestToken || undefined;
  const guestHeaders = effectiveToken ? { "X-Guest-Token": effectiveToken } : undefined;
  const canQueryOrder = Boolean(orderNumber && (accessToken || effectiveToken));

  const { data: order, error, refetch } = useQuery<Order>({
    queryKey: ["order", user?.id || "guest", orderNumber, effectiveToken],
    enabled: canQueryOrder,
    retry: false,
    queryFn: () =>
      fetchWithOfflineCache(`order:${user?.id || "guest"}:${orderNumber}`, async () => {
        const data: Order = (await api.get(`/orders/${encodeURIComponent(orderNumber!)}`, { headers: guestHeaders })).data;
        if (data?.server_time) {
          setClockOffsetMs(computeClockOffsetMs(data.server_time, Date.now()));
        }
        return data;
      }),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      if (st && ["COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(st)) return false;
      return !isOnline ? false : realtimeLiveRef.current ? 45000 : 8000;
    },
    refetchIntervalInBackground: false,
  });

  // Re-sync authoritative server time, order state & pending Razorpay capture on online reconnect or tab return
  useEffect(() => {
    if (!canQueryOrder) return;
    const handleResync = async () => {
      if (typeof navigator !== "undefined" && navigator.onLine === false) return;
      if (
        order?.id &&
        order.payment_method !== "custom_qr" &&
        order.payment_status !== "CONFIRMED" &&
        order.status === "PAYMENT_PENDING"
      ) {
        try {
          await api.post(`/payments/razorpay/sync/${order.id}`, {}, { headers: guestHeaders });
        } catch {
          // non-fatal; regular refetch runs immediately below
        }
      }
      void refetch();
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") void handleResync();
    };
    window.addEventListener("online", handleResync);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.removeEventListener("online", handleResync);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [canQueryOrder, refetch, order?.id, order?.payment_status, order?.status, guestHeaders]);

  const isTerminalOrder = Boolean(
    order?.status && ["COMPLETED", "CANCELLED", "REJECTED", "PAYMENT_FAILED"].includes(order.status)
  );

  const { status: orderSyncStatus, lastSyncedAt: orderLastSyncedAt } = useRealtimeSync<{ order?: Order }>({
    enabled: Boolean(order?.id && !isTerminalOrder && (accessToken || effectiveToken)),
    ssePath: order?.id ? `/realtime/orders/${order.id}/stream` : null,
    wsPath: order?.id ? `/ws/orders/${order.id}` : null,
    wsGuestToken: effectiveToken,
    queryKeys: [
      ["order", user?.id || "guest", orderNumber, effectiveToken],
      ["receipt", user?.id || "guest", orderNumber, effectiveToken],
    ],
    onSnapshot: (snap) => {
      if (snap?.order) {
        if (snap.order.server_time) {
          setClockOffsetMs(computeClockOffsetMs(snap.order.server_time, Date.now()));
        }
        if (orderNumber && user?.id) saveOfflineCache(`order:${user.id}:${orderNumber}`, snap.order);
        qc.setQueryData(["order", user?.id || "guest", orderNumber, effectiveToken], snap.order);
        if (snap.order.payment_status === "CONFIRMED") {
          qc.invalidateQueries({ queryKey: ["receipt", user?.id || "guest", orderNumber, effectiveToken] });
        }
      }
    },
  });
  realtimeLiveRef.current = orderSyncStatus === "live";

  const { data: receipt, refetch: refetchReceipt } = useQuery<ReceiptSnapshot>({
    queryKey: ["receipt", user?.id || "guest", orderNumber, effectiveToken],
    enabled: Boolean(canQueryOrder && order && order.payment_status === "CONFIRMED"),
    retry: false,
    queryFn: () =>
      fetchWithOfflineCache(`receipt:${user?.id || "guest"}:${orderNumber}`, async () =>
        (await api.get(`/tokens/receipts/${encodeURIComponent(orderNumber!)}`, { headers: guestHeaders })).data
      ),
  });

  // Real-time stream + WS handled by useRealtimeSync above

  const handleConfirmCancelOrder = async () => {
    if (!order) return;
    setBusy(true);
    try {
      await api.post(
        `/orders/${order.id}/cancel`,
        { reason: "Cancelled by customer before preparation" },
        { headers: guestHeaders }
      );
      pushToast("Order cancelled (payment record retained per policy)", "info");
      setConfirmCancelOpen(false);
      refetch();
    } catch (err) {
      pushToast(getApiError(err, "Cannot cancel order at this stage"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleSyncRazorpayStatus = async () => {
    if (!order) return;
    setBusy(true);
    try {
      const res = await api.post<Order>(`/payments/razorpay/sync/${order.id}`, {}, { headers: guestHeaders });
      if (res.data.payment_status === "CONFIRMED") {
        pushToast(`Payment verified! Pickup Token: ${res.data.pickup_token_code}`, "success");
        refetch();
        refetchReceipt();
      } else {
        pushToast("No captured Razorpay payment found yet. Complete payment or retry below.", "info");
        refetch();
      }
    } catch (err) {
      pushToast(getApiError(err, "Could not sync payment status"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleRetryOnlinePayment = async () => {
    if (!order) return;
    setBusy(true);
    try {
      const res = await api.post<Order>(
        `/payments/retry/${order.id}`,
        { payment_method: "razorpay" },
        { headers: guestHeaders }
      );
      const ordForModal =
        effectiveToken && !res.data.guest_access_token
          ? { ...res.data, guest_access_token: effectiveToken }
          : res.data;
      if (ordForModal.razorpay_order_id && getPublicRazorpayKeyId(ordForModal)) {
        const opened = await openRazorpayModal({
          order: ordForModal,
          onVerified: () => {
            pushToast("Payment verified! Pickup token issued.", "success");
            refetch();
            refetchReceipt();
          },
          onError: (err) => {
            pushToast(getApiError(err, "Razorpay payment failed"), "error");
            refetch();
          },
          onDismiss: () => pushToast("Payment window closed before completion.", "info"),
        });
        if (opened) return;
      }
      throw new Error("Live Razorpay checkout credentials are not configured in this environment.");
    } catch (err) {
      pushToast(getApiError(err, "Retry failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (!order) return;
    const prev = prevTrackStateRef.current;
    const curWarning = order.warning_stage || null;
    const curDelayed = Boolean(order.is_delayed);
    if (!prev) {
      // Opening an order after a warning/delay was already issued shows persistent banners
      // without firing a false fresh toast/chime for historical events.
      prevTrackStateRef.current = {
        status: order.status,
        delayed: order.delayed_minutes,
        warningStage: curWarning,
        isDelayed: curDelayed,
      };
      return;
    }
    if (prev.status !== order.status) {
      playOrderAlertChime(order.status === "READY");
      const msg =
        order.status === "READY"
          ? `Token ${order.pickup_token_code || order.order_number} is READY at ${order.counter_name}!`
          : order.status === "COMPLETED"
          ? `Order ${order.order_number} collected. Enjoy your meal!`
          : `Order ${order.order_number} is now ${order.status}`;
      pushToast(msg, order.status === "READY" ? "success" : "info");
      void showBrowserNotification(`Order ${order.status}`, msg, `/orders/${order.order_number}`);
    } else if (curDelayed && !prev.isDelayed) {
      playOrderAlertChime(true);
      const msg = `Token ${order.pickup_token_code || order.order_number} is marked DELAYED. It stays active in the kitchen queue and your QR remains valid.`;
      pushToast(msg, "info");
      void showBrowserNotification("Order Delayed", msg, `/orders/${order.order_number}`);
    } else if (curWarning && curWarning !== prev.warningStage && curWarning !== "delayed") {
      const minsLabel = curWarning === "warning_5m" ? "5 minutes" : "10 minutes";
      const msg = `Preparation update: under ${minsLabel} remaining on target for Token ${order.pickup_token_code || order.order_number}.`;
      pushToast(msg, "info");
    } else if (order.delayed_minutes > prev.delayed) {
      playOrderAlertChime(true);
      const msg = `Order ${order.order_number} delayed (+${order.delayed_minutes}m): ${order.delay_reason || ""}`;
      pushToast(msg, "info");
      void showBrowserNotification("Order Delayed", msg, `/orders/${order.order_number}`);
    }
    prevTrackStateRef.current = {
      status: order.status,
      delayed: order.delayed_minutes,
      warningStage: curWarning,
      isDelayed: curDelayed,
    };
  }, [order, pushToast]);

  if (!canQueryOrder) {
    return (
      <div className="mx-auto max-w-md px-4 py-12">
        <Card className="p-6 text-center space-y-4">
          <h1 className="text-lg font-extrabold text-slate-900">Sign In Required</h1>
          <p className="text-xs text-slate-600">
            Order status and receipts are strictly private to the owner account. Please sign in to view your orders.
          </p>
          <div className="flex justify-center gap-2">
            <Button onClick={() => navigate("/login")}>Sign In</Button>
            <Button variant="outline" onClick={() => navigate("/orders")}>
              My Orders &amp; Receipts
            </Button>
          </div>
        </Card>
      </div>
    );
  }

  if (error) {
    return (
      <div className="mx-auto max-w-md px-4 py-12">
        <Card className="p-6 text-center space-y-4">
          <h1 className="text-lg font-extrabold text-slate-900">Access Restricted</h1>
          <p className="text-xs text-slate-600">
            This order or receipt does not belong to your signed-in account or could not be found.
          </p>
          <div className="flex justify-center gap-2">
            <Button onClick={() => navigate("/orders")}>Go to My Receipts</Button>
            {!accessToken && (
              <Button variant="outline" onClick={() => navigate("/login")}>
                Sign In
              </Button>
            )}
          </div>
        </Card>
      </div>
    );
  }

  if (!order) {
    return <BrandLoadingState message="Loading order details..." />;
  }

  const currentStage =
    order.lifecycle_stage ||
    (order.status === "COMPLETED"
      ? "COLLECTED"
      : order.status === "READY"
      ? "READY"
      : order.payment_status === "CONFIRMED"
      ? "QUEUED"
      : "PAYMENT_PENDING");
  const currentStepIdx = Math.max(0, LIFECYCLE_STEPS.findIndex((s) => s.key === currentStage));
  const isRefundFlow =
    order.status === "PAYMENT_EXCEPTION" ||
    Boolean(order.refund_status && order.refund_status !== "NOT_REQUIRED");
  const isTerminalFail = ["CANCELLED", "REJECTED", "PAYMENT_FAILED", "PAYMENT_EXCEPTION"].includes(order.status);

  const handleReorderOrder = async () => {
    setBusy(true);
    try {
      const res = await api.post<{
        added_count: number;
        skipped_items?: { item_name: string; reason: string }[];
      }>(`/orders/${order.id}/reorder`, {}, { headers: guestHeaders });
      const added = Number(res.data?.added_count || 0);
      const skipped = res.data?.skipped_items || [];
      if (added === 0) {
        pushToast("These dishes are currently unavailable to reorder", "error");
        return;
      }
      setSelectedCanteen(order.canteen_id);
      qc.invalidateQueries({ queryKey: ["cart", order.canteen_id] });
      pushToast(
        skipped.length > 0
          ? `Added ${added} item(s) to cart (${skipped.length} unavailable item skipped).`
          : `Added ${added} item(s) to cart at current menu prices!`,
        "success"
      );
      navigate("/checkout");
    } catch (err) {
      pushToast(getApiError(err, "Could not reorder these items right now"), "error");
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadQrPng = async () => {
    if (!order?.qr_token_raw) return;
    setDownloadingQr(true);
    try {
      const res = await api.get(`/tokens/receipts/${encodeURIComponent(order.order_number)}/qr.png`, {
        responseType: "blob",
        headers: guestHeaders,
      });
      const url = URL.createObjectURL(res.data);
      const a = document.createElement("a");
      a.href = url;
      a.download = `CollegeBites-QR-${order.order_number}-${order.pickup_token_code || "Token"}.png`;
      a.click();
      URL.revokeObjectURL(url);
      pushToast("Pickup QR image downloaded!", "success");
    } catch {
      // Offline / fallback: rasterize the rendered SVG cleanly onto a white high-contrast PNG canvas
      try {
        const svgEl = qrCardSvgWrapRef.current?.querySelector("svg");
        if (!svgEl) throw new Error("QR SVG unavailable");
        const serialized = new XMLSerializer().serializeToString(svgEl);
        const svgBlob = new Blob([serialized], { type: "image/svg+xml;charset=utf-8" });
        const svgUrl = URL.createObjectURL(svgBlob);
        const img = new Image();
        await new Promise<void>((resolve, reject) => {
          img.onload = () => resolve();
          img.onerror = () => reject(new Error("QR rasterize failed"));
          img.src = svgUrl;
        });
        const canvas = document.createElement("canvas");
        canvas.width = 512;
        canvas.height = 512;
        const ctx = canvas.getContext("2d");
        if (!ctx) throw new Error("Canvas unavailable");
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(img, 24, 24, 464, 464);
        URL.revokeObjectURL(svgUrl);
        const pngUrl = canvas.toDataURL("image/png");
        const a = document.createElement("a");
        a.href = pngUrl;
        a.download = `CollegeBites-QR-${order.order_number}-${order.pickup_token_code || "Token"}.png`;
        a.click();
        pushToast("Pickup QR image downloaded!", "success");
      } catch (fallbackErr) {
        pushToast(getApiError(fallbackErr, "Could not download QR image"), "error");
      }
    } finally {
      setDownloadingQr(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl px-4 py-6 space-y-6">
      {/* Status Banner */}
      <Card className="p-6 no-print">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <BrandLogo size="md" className="hidden sm:inline-flex mt-0.5" />
            <div>
              <div className="text-xs font-bold uppercase text-slate-400">
                {order.canteen_name} • {order.counter_name}
              </div>
              <h1 className="text-2xl font-extrabold text-slate-900">Order {order.order_number}</h1>
              <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-600">
                <Badge tone={order.payment_status === "CONFIRMED" ? "green" : "amber"}>
                  Payment: {order.payment_status}
                </Badge>
                <Badge tone={isTerminalFail ? "red" : order.status === "READY" ? "green" : order.is_delayed ? "red" : "blue"}>
                  Status: {order.status === "COMPLETED" ? "COLLECTED" : order.is_delayed && order.status !== "READY" ? "DELAYED (IN QUEUE)" : order.status}
                </Badge>
                <RealtimeStatusBadge status={orderSyncStatus} lastSyncedAt={orderLastSyncedAt} />
                {!isOnline && offlineCachedOrder?.cachedAt && (
                  <Badge tone="amber">
                    Offline Snapshot ({new Date(offlineCachedOrder.cachedAt).toLocaleTimeString()})
                  </Badge>
                )}
                {order.is_delayed && order.status !== "READY" && order.status !== "COMPLETED" && (
                  <Badge tone="red">DELAYED • QR Valid</Badge>
                )}
                {order.delayed_minutes > 0 && (
                  <Badge tone="amber">
                    Delayed +{order.delayed_minutes}m ({order.delay_reason})
                  </Badge>
                )}
              </div>
            </div>
          </div>

          {!isRefundFlow && (order.token_id || order.pickup_token_code) && (
            <div className="flex items-center gap-3">
              <div className="rounded-2xl bg-[#380106] px-6 py-3 text-center text-white">
                <div className="text-[10px] font-bold uppercase tracking-widest text-[#fdedce]">
                  {order.payment_status === "CONFIRMED" ? "Payment successful! Your order is confirmed." : "Pickup Token"}
                </div>
                <div className="text-3xl sm:text-4xl font-black tracking-wider font-mono">
                  {shortToken(order.token_id || order.pickup_token_code)}
                </div>
                {order.payment_status === "CONFIRMED" && (
                  <div className="mt-1 text-[11px] font-bold text-emerald-300">
                    Payment Successful • PAID
                  </div>
                )}
              </div>
              {order.qr_token_raw && (
                <button
                  type="button"
                  onClick={() => setQrModalOpen(true)}
                  title="Tap to enlarge Pickup QR for scanning"
                  className="rounded-2xl border border-[#76010d]/20 bg-white p-2 text-center shadow-sm hover:border-[#76010d] transition"
                >
                  <QRCodeSVG value={order.qr_token_raw} size={84} level="M" includeMargin={true} />
                  <div className="text-[10px] font-extrabold text-[#76010d] mt-0.5 flex items-center justify-center gap-1">
                    <Maximize2 className="h-2.5 w-2.5" /> Enlarge QR
                  </div>
                </button>
              )}
            </div>
          )}
        </div>

        {/* Live Progress Timeline */}
        {!isTerminalFail ? (
          <div className="mt-6 space-y-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {LIFECYCLE_STEPS.map((step, idx) => {
                const reached = currentStepIdx >= idx;
                return (
                  <div
                    key={step.key}
                    className={`rounded-xl border p-2.5 text-center text-xs font-bold transition ${
                      reached
                        ? "border-emerald-500 bg-emerald-50 text-emerald-800"
                        : "border-slate-200 bg-slate-50 text-slate-400"
                    }`}
                  >
                    <div className="mx-auto mb-1 flex h-5 w-5 items-center justify-center rounded-full bg-white shadow-sm">
                      {reached ? <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" /> : <Clock className="h-3 w-3" />}
                    </div>
                    {step.label}
                  </div>
                );
              })}
            </div>
            {order.payment_status === "CONFIRMED" && order.status !== "COMPLETED" && (
              <div className="space-y-3">
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 rounded-2xl border border-[#76010d]/15 bg-[#fdf8f0] p-3">
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Counter Queue Position</div>
                    <div className="text-lg font-black text-[#5d010a]">
                      {order.status === "READY" ? "READY NOW" : order.queue_position ? `#${order.queue_position}` : "In Queue"}
                    </div>
                    <div className="text-[10px] text-slate-400">Live position for your counter</div>
                  </div>
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Orders Ahead at Counter</div>
                    <div className="text-lg font-black text-slate-900">
                      {order.status === "READY"
                        ? "0 orders"
                        : `${order.orders_ahead_count ?? 0} ${order.orders_ahead_count === 1 ? "order" : "orders"}`}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Assigned Pickup Counter</div>
                    <div className="text-sm font-bold text-slate-900 truncate">
                      {order.counter_name || "Main Counter"}
                    </div>
                  </div>
                  <div>
                    <div className="text-[10px] font-bold uppercase text-slate-500">Estimated Wait (Not Guaranteed)</div>
                    <div className="flex items-center gap-1.5">
                      <span className="text-lg font-black text-emerald-700">
                        {order.status === "READY"
                          ? "Ready now"
                          : (order as any).waiting_time_available === false
                          ? (order as any).waiting_time_message || "Estimated wait unavailable."
                          : order.dynamic_wait_minutes != null || order.estimated_prep_minutes > 0
                          ? `~${order.dynamic_wait_minutes ?? order.estimated_prep_minutes + order.delayed_minutes} min`
                          : "Estimated wait unavailable."}
                      </span>
                      {order.is_priority && <Badge tone="red">PRIORITY</Badge>}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      Last updated:{" "}
                      {(order as any).last_updated_at
                        ? new Date((order as any).last_updated_at).toLocaleTimeString()
                        : orderLastSyncedAt
                        ? new Date(orderLastSyncedAt).toLocaleTimeString()
                        : new Date(order.confirmed_at || order.created_at).toLocaleTimeString()}
                    </div>
                  </div>
                </div>
                <OrderCountdownBar
                  order={order}
                  clockOffsetMs={clockOffsetMs}
                  onThresholdCrossed={() => {
                    void refetch();
                  }}
                />
              </div>
            )}
          </div>
        ) : isRefundFlow ? (
          <div className="mt-5 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950 space-y-2">
            <div className="flex items-start gap-3">
              <AlertTriangle className="h-6 w-6 shrink-0 text-amber-600 mt-0.5" />
              <div className="space-y-1">
                <div className="font-extrabold">
                  {order.refund_message || "Your payment was received, but the item is no longer available. A refund has been initiated."}
                </div>
                <div className="flex flex-wrap gap-2 text-xs">
                  <Badge tone={order.refund_status === "REFUNDED" || order.refund_status === "COMPLETED" ? "green" : order.refund_status === "REFUND_FAILED" ? "red" : "amber"}>
                    Refund Status: {order.refund_status || "REFUND_PENDING"}
                  </Badge>
                  {order.refund_reference && (
                    <Badge tone="slate">Ref: {order.refund_reference}</Badge>
                  )}
                  {order.provider_refund_id && (
                    <Badge tone="slate">Gateway ID: {order.provider_refund_id}</Badge>
                  )}
                  {order.refund_amount && (
                    <Badge tone="blue">Amount: ₹{order.refund_amount}</Badge>
                  )}
                  {order.refund_method && (
                    <Badge tone="slate">
                      Method: {order.refund_method === "wallet" ? "CollegeBites Wallet" : "Original Payment Method"}
                    </Badge>
                  )}
                </div>
                {order.refund_reason && (
                  <p className="text-xs text-amber-900/80">{order.refund_reason}</p>
                )}
                {order.can_select_refund_method && order.refund_id && !order.is_guest && (
                  <div className="mt-3 rounded-xl border border-[#76010d]/25 bg-white p-3.5 space-y-2.5">
                    <div className="text-xs font-extrabold text-[#380106]">Choose your refund method</div>
                    <div className="grid gap-2 sm:grid-cols-2">
                      <button
                        type="button"
                        disabled={Boolean(selectingMethod)}
                        onClick={async () => {
                          setSelectingMethod("wallet");
                          try {
                            const res = await api.post(`/refunds/${order.refund_id}/select-method`, { method: "wallet" });
                            if (res.data?.status === "REFUNDED") {
                              pushToast("Refund credited instantly to your CollegeBites Wallet!", "success");
                              qc.invalidateQueries({ queryKey: ["wallet"] });
                              qc.invalidateQueries({ queryKey: ["wallet-transactions"] });
                            } else {
                              pushToast("Refund preference updated to CollegeBites Wallet (awaiting admin approval).", "info");
                            }
                            void refetch();
                          } catch (err) {
                            pushToast(getApiError(err, "Could not update refund method"), "error");
                          } finally {
                            setSelectingMethod(null);
                          }
                        }}
                        className="rounded-xl border border-[#76010d]/30 bg-[#fdf8f0] p-3 text-left transition hover:border-[#76010d]"
                      >
                        <div className="text-xs font-extrabold text-[#76010d]">
                          {selectingMethod === "wallet" ? "Crediting Wallet..." : "Option 1: CollegeBites Wallet"}
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-600">
                          Receive your refund as CollegeBites wallet credit for future orders.
                        </div>
                      </button>
                      <button
                        type="button"
                        disabled={Boolean(selectingMethod)}
                        onClick={async () => {
                          setSelectingMethod("razorpay");
                          try {
                            await api.post(`/refunds/${order.refund_id}/select-method`, { method: "razorpay" });
                            pushToast("Refund requested to your original payment method.", "info");
                            void refetch();
                          } catch (err) {
                            pushToast(getApiError(err, "Could not initiate Razorpay refund"), "error");
                          } finally {
                            setSelectingMethod(null);
                          }
                        }}
                        className="rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-slate-400"
                      >
                        <div className="text-xs font-extrabold text-slate-900">
                          {selectingMethod === "razorpay" ? "Submitting..." : "Option 2: Original Payment Method"}
                        </div>
                        <div className="mt-0.5 text-[11px] text-slate-600">
                          Receive your refund through your original payment method. Bank processing time applies.
                        </div>
                      </button>
                    </div>
                  </div>
                )}
                <p className="text-xs text-amber-900/80">
                  No pickup token was generated for this order. Your refund is tracked automatically until confirmed.
                </p>
              </div>
            </div>
          </div>
        ) : (
          <div className="mt-5 flex items-center gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">
            <XCircle className="h-6 w-6 shrink-0 text-red-600" />
            <div>
              <strong>Order {order.status}:</strong>{" "}
              {order.status === "PAYMENT_FAILED"
                ? "Payment unsuccessful. Your reservation will be released after payment status verification."
                : order.payment_status === "CONFIRMED"
                ? "Payment record retained. Contact the college finance office for any exceptional adjustment."
                : "No confirmed payment was recorded."}
            </div>
          </div>
        )}

        {order.status === "PAYMENT_PENDING" && order.reservation_expires_at && (
          <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs font-semibold text-amber-950">
            Your items are reserved. Complete payment within 5 minutes.{" "}
            <span className="font-mono text-amber-800">
              (Reserved until {new Date(order.reservation_expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})
            </span>
          </div>
        )}

        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
          {order.payment_method === "custom_qr" && (
            <div className="w-full mb-3">
              <CustomQRCheckoutCard
                orderNumber={order.order_number}
                orderId={order.id}
                guestToken={effectiveToken}
                onConfirmed={() => void refetch()}
              />
            </div>
          )}
          <div className="text-xs text-slate-500 flex flex-wrap items-center gap-3">
            <span className="inline-flex items-center gap-1">
              <Utensils className="h-4 w-4" /> Est. Prep: ~{order.estimated_prep_minutes + order.delayed_minutes} mins
            </span>
            {notifPerm !== "granted" && notifPerm !== "unsupported" && (
              <button
                type="button"
                onClick={async () => {
                  const res = await enableBrowserPushNotifications();
                  setNotifPerm(Notification.permission);
                  if (res.granted) pushToast("Live Ready alerts enabled for your browser!", "success");
                }}
                className="inline-flex items-center gap-1 rounded-full bg-[#fdf8f0] border border-[#76010d]/25 px-2.5 py-0.5 text-[11px] font-bold text-[#76010d]"
              >
                <BellRing className="h-3 w-3" /> Enable Ready Alerts
              </button>
            )}
          </div>
          <div className="flex flex-wrap gap-2">
            {order.failure_reason && (
              <div className="w-full rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-900">
                <div className="font-bold">{order.failure_reason}</div>
                {order.refund_message && (
                  <div className="mt-0.5 text-red-800">{order.refund_message}</div>
                )}
              </div>
            )}
            {!order.failure_reason && order.refund_message && (
              <div className="w-full rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs font-semibold text-emerald-900">
                {order.refund_message}
              </div>
            )}
            {order.payment_status !== "CONFIRMED" &&
              order.payment_method !== "custom_qr" &&
              order.failure_reason !== "Sorry, this item just sold out." &&
              ["PAYMENT_PENDING", "PAYMENT_FAILED"].includes(order.status) && (
              <>
                <Button size="sm" variant="primary" disabled={busy || !isOnline} onClick={() => void handleRetryOnlinePayment()}>
                  <RefreshCw className="h-3.5 w-3.5" /> Pay via Razorpay
                </Button>
                <Button size="sm" variant="outline" disabled={busy || !isOnline} onClick={() => void handleSyncRazorpayStatus()}>
                  Check Payment Status
                </Button>
              </>
            )}
            {order.payment_status === "CONFIRMED" && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={async () => {
                  try {
                    const invSuffix = effectiveToken
                      ? `?guest_access_token=${encodeURIComponent(effectiveToken)}`
                      : "";
                    const res = await api.get(`/invoices/${order.id}/pdf${invSuffix}`, {
                      responseType: "blob",
                    });
                    const url = URL.createObjectURL(res.data);
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = `Receipt-${order.order_number}.pdf`;
                    a.click();
                    URL.revokeObjectURL(url);
                  } catch (err) {
                    pushToast(getApiError(err, "Failed to download order receipt PDF"), "error");
                  }
                }}
              >
                <PackageCheck className="h-3.5 w-3.5" /> Order Receipt / Invoice PDF
              </Button>
            )}
            {order.items.length > 0 && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => void handleReorderOrder()}>
                <RotateCcw className="h-3.5 w-3.5" /> Reorder
              </Button>
            )}
            {user &&
              !order.is_guest &&
              ["CONFIRMED", "PAID", "PARTIALLY_REFUNDED"].includes(order.payment_status) &&
              (!order.refund_status || ["NOT_REQUIRED", "REJECTED"].includes(order.refund_status)) && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => {
                  setReqRefundMethod("wallet");
                  setReqRefundReason("");
                  setRefundModalOpen(true);
                }}
              >
                <RotateCcw className="h-3.5 w-3.5" /> Request Refund
              </Button>
            )}
            {["PAYMENT_PENDING", "PLACED", "ACCEPTED"].includes(order.status) && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => setConfirmCancelOpen(true)}>
                Cancel Order
              </Button>
            )}
            <Link to={`/support?order_id=${order.id}`}>
              <Button size="sm" variant="ghost">
                <HelpCircle className="h-4 w-4" /> Report Issue
              </Button>
            </Link>
          </div>
        </div>

        {order.status_history && order.status_history.length > 0 && (
          <div className="mt-4 border-t border-slate-100 pt-3">
            <div className="text-[11px] font-bold uppercase text-slate-400 mb-2">Order Activity Log</div>
            <div className="flex flex-wrap gap-2">
              {order.status_history.map((h) => (
                <div key={h.id} className="rounded-lg bg-slate-50 border border-slate-200/80 px-2.5 py-1 text-[11px] text-slate-700">
                  <strong>{h.to_status}</strong> •{" "}
                  {new Date(h.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
                  {h.reason ? ` (${h.reason})` : ""}
                </div>
              ))}
            </div>
          </div>
        )}
      </Card>

      {/* Dedicated Cream-Themed Customer Pickup QR Pass & Order Details */}
      {order.payment_status === "CONFIRMED" && order.qr_token_raw && (
        <Card className="p-5 sm:p-6 border-[#76010d]/20 bg-[#fdf8f0]/80 no-print">
          <div className="grid gap-6 md:grid-cols-12 items-center">
            <div className="md:col-span-5 flex flex-col items-center text-center space-y-3">
              <div className="inline-flex items-center gap-1.5 rounded-full bg-[#380106] px-3 py-1 text-[11px] font-extrabold uppercase tracking-wider text-[#fdedce]">
                <QrCode className="h-3.5 w-3.5" /> Official Customer Pickup QR
              </div>
              <div
                ref={qrCardSvgWrapRef}
                onClick={() => setQrModalOpen(true)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") setQrModalOpen(true);
                }}
                aria-label="Enlarge Customer Pickup QR code"
                className="cursor-pointer rounded-2xl border-2 border-[#76010d]/25 bg-white p-3.5 shadow-md hover:border-[#76010d] transition"
              >
                <QRCodeSVG
                  value={order.qr_token_raw}
                  size={196}
                  level="M"
                  includeMargin={true}
                />
              </div>
              <div className="flex flex-wrap items-center justify-center gap-2">
                <Button size="sm" variant="primary" onClick={() => setQrModalOpen(true)}>
                  <Maximize2 className="h-3.5 w-3.5" /> Enlarge QR
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={downloadingQr}
                  onClick={() => void handleDownloadQrPng()}
                >
                  <Download className="h-3.5 w-3.5" /> {downloadingQr ? "Saving..." : "Download QR"}
                </Button>
              </div>
              <div className="text-[11px] text-slate-600 max-w-xs">
                Persistent signed verification QR for Token{" "}
                <strong className="text-[#380106]">{order.pickup_token_code}</strong>. Stays identical across
                page refreshes and sign-ins.
              </div>
            </div>

            <div className="md:col-span-7 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#76010d]/15 pb-3">
                <div>
                  <div className="text-[11px] font-bold uppercase tracking-wider text-[#76010d]">
                    {order.canteen_name} • {order.counter_name || "Assigned Counter"}
                  </div>
                  <h2 className="text-lg font-extrabold text-slate-900">
                    Token {order.pickup_token_code} • {order.order_number}
                  </h2>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  <Badge tone="green">PAID ({order.payment_method.toUpperCase()})</Badge>
                  <Badge tone={order.status === "READY" ? "green" : order.status === "COMPLETED" ? "slate" : "amber"}>
                    {order.status === "COMPLETED" ? "COLLECTED" : order.status}
                  </Badge>
                </div>
              </div>

              {/* Order Items Summary */}
              <div className="rounded-xl border border-[#76010d]/15 bg-white p-3.5 space-y-2">
                <div className="flex items-center justify-between text-[11px] font-extrabold uppercase text-slate-500">
                  <span>Ordered Items ({order.items.reduce((acc, it) => acc + it.quantity, 0)})</span>
                  <span>Total Paid: ₹{order.total_amount}</span>
                </div>
                <div className="divide-y divide-slate-100 text-xs">
                  {order.items.map((it) => (
                    <div key={it.id} className="py-1.5 first:pt-0 last:pb-0">
                      <div className="flex items-center justify-between font-bold text-slate-900">
                        <span>
                          {it.quantity}× {it.item_name}
                          {it.variant_name ? ` (${it.variant_name})` : ""}
                        </span>
                        <span>₹{it.line_subtotal}</span>
                      </div>
                      {it.customizations?.length > 0 && (
                        <div className="pl-3 text-[11px] text-slate-500">
                          {it.customizations.map((c) => `${c.option_name}: ${c.option_value}`).join(" • ")}
                        </div>
                      )}
                      {it.special_instructions && (
                        <div className="pl-3 text-[11px] italic text-[#76010d]">
                          Note: {it.special_instructions}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* QR Expiration & Pickup Instructions */}
              <div className="grid gap-3 sm:grid-cols-2 text-xs">
                <div className="rounded-xl border border-[#76010d]/15 bg-white p-3 space-y-1">
                  <div className="text-[10px] font-extrabold uppercase tracking-wider text-[#76010d]">
                    QR Validity &amp; Server Timestamp
                  </div>
                  <div className="font-bold text-slate-900">
                    {order.status === "COMPLETED"
                      ? `Collected at ${new Date(order.completed_at || order.created_at).toLocaleTimeString([], {
                          hour: "2-digit",
                          minute: "2-digit",
                        })}`
                      : order.qr_expires_at || order.prep_deadline_at
                      ? `30-min Window • Valid until ${new Date(
                          order.qr_expires_at || order.prep_deadline_at!
                        ).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
                      : "30-minute validity from payment confirmation"}
                  </div>
                  <div className="text-[11px] text-slate-600">
                    {order.qr_extended_until
                      ? `Extended (${order.qr_extension_reason || "Authorized kitchen delay grace"}).`
                      : "Kitchen delays never invalidate your pickup QR."}
                  </div>
                </div>

                <div className="rounded-xl border border-[#76010d]/15 bg-white p-3 space-y-1">
                  <div className="text-[10px] font-extrabold uppercase tracking-wider text-[#76010d]">
                    Pickup Instructions
                  </div>
                  <ul className="space-y-0.5 text-[11px] text-slate-700 list-disc pl-4">
                    <li>Wait until status turns <strong>READY</strong>.</li>
                    <li>Proceed to <strong>{order.counter_name || "your assigned counter"}</strong>.</li>
                    <li>Present this QR screen (increase brightness or tap <strong>Enlarge QR</strong>).</li>
                    <li>Single-use verification — valid for one collection only.</li>
                  </ul>
                </div>
              </div>
            </div>
          </div>
        </Card>
      )}

      {/* Complete Printable Receipt & QR Code */}
      {receipt ? (
        <div className="space-y-2">
          <div className="flex items-center gap-2 px-1 no-print">
            <PackageCheck className="h-5 w-5 text-emerald-600" />
            <h2 className="text-lg font-extrabold text-slate-900">Official Digital Token Slip & Payment Receipt</h2>
          </div>
          <ReceiptSlip receipt={receipt} guestToken={effectiveToken} onPrinted={() => refetchReceipt()} />
        </div>
      ) : (
        <Card className="p-6 text-center text-sm text-slate-600 no-print">
          Pickup token, QR code, and complete receipt are generated automatically once backend payment confirmation succeeds.
        </Card>
      )}

      <Modal
        open={qrModalOpen && Boolean(order.qr_token_raw)}
        onClose={() => setQrModalOpen(false)}
        title={`Pickup Token ${order.pickup_token_code || ""} • ${order.counter_name || "Counter"}`}
      >
        {order.qr_token_raw && (
          <div className="flex flex-col items-center text-center space-y-4 py-2">
            <div className="rounded-2xl bg-[#380106] px-6 py-2.5 text-white">
              <div className="text-[10px] font-bold uppercase tracking-widest text-[#fdedce]">
                {order.canteen_name} • {order.counter_name}
              </div>
              <div className="text-4xl font-black tracking-wider">{order.pickup_token_code}</div>
            </div>
            <div className="rounded-2xl border-2 border-slate-200 bg-white p-4 shadow-inner">
              <QRCodeSVG value={order.qr_token_raw} size={272} level="M" includeMargin={true} />
            </div>
            <div className="space-y-1 text-xs text-slate-700">
              <div className="font-extrabold text-slate-900">
                Order {order.order_number} • Status: {order.status === "COMPLETED" ? "COLLECTED" : order.status}
              </div>
              {(order.qr_expires_at || order.prep_deadline_at) && order.status !== "COMPLETED" && (
                <div className="text-slate-600">
                  Valid until{" "}
                  <strong>
                    {new Date(order.qr_expires_at || order.prep_deadline_at!).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </strong>{" "}
                  (Kitchen delays never invalidate this QR)
                </div>
              )}
            </div>
            <div className="flex flex-wrap justify-center gap-2 w-full pt-1">
              <Button size="sm" variant="primary" disabled={downloadingQr} onClick={() => void handleDownloadQrPng()}>
                <Download className="h-3.5 w-3.5" /> {downloadingQr ? "Downloading..." : "Download QR PNG"}
              </Button>
              <Button size="sm" variant="outline" onClick={() => setQrModalOpen(false)}>
                Close
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <Modal
        open={refundModalOpen}
        onClose={() => setRefundModalOpen(false)}
        title={`Request Refund • ${order.order_number}`}
      >
        <div className="space-y-4 text-xs">
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-950">
            Your request for up to <strong>₹{order.total_amount}</strong> will be submitted for admin review (status: <strong>REFUND_PENDING</strong>). No money is deducted or credited until approved.
          </div>
          <div className="space-y-2">
            <div className="font-bold text-slate-900">Choose your refund method</div>
            <div className="grid gap-2 sm:grid-cols-2">
              <button
                type="button"
                onClick={() => setReqRefundMethod("wallet")}
                className={`rounded-xl border p-3 text-left transition ${
                  reqRefundMethod === "wallet"
                    ? "border-[#76010d] bg-[#fdf8f0] ring-1 ring-[#76010d]"
                    : "border-slate-200 bg-white hover:border-slate-300"
                }`}
              >
                <div className="font-extrabold text-[#76010d]">Option 1: CollegeBites Wallet</div>
                <div className="mt-0.5 text-[11px] text-slate-600">
                  Receive your refund as CollegeBites wallet credit for future orders once approved.
                </div>
              </button>
              <button
                type="button"
                onClick={() => setReqRefundMethod("razorpay")}
                className={`rounded-xl border p-3 text-left transition ${
                  reqRefundMethod === "razorpay"
                    ? "border-[#76010d] bg-[#fdf8f0] ring-1 ring-[#76010d]"
                    : "border-slate-200 bg-white hover:border-slate-300"
                }`}
              >
                <div className="font-extrabold text-slate-900">Option 2: Original Payment Method</div>
                <div className="mt-0.5 text-[11px] text-slate-600">
                  Receive your refund through your original payment method after approval. Bank processing time applies.
                </div>
              </button>
            </div>
          </div>
          <div className="space-y-2">
            <label className="block font-bold text-slate-900">Reason for Refund</label>
            <div className="flex flex-wrap gap-1.5">
              {["Item unavailable", "Wrong item received", "Order delayed", "Quality issue"].map((preset) => (
                <button
                  key={preset}
                  type="button"
                  onClick={() => setReqRefundReason(preset)}
                  className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:border-[#76010d]"
                >
                  {preset}
                </button>
              ))}
            </div>
            <textarea
              rows={3}
              value={reqRefundReason}
              onChange={(e) => setReqRefundReason(e.target.value)}
              placeholder="Explain why you are requesting a refund..."
              className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs text-slate-900 focus:border-[#76010d] focus:outline-none"
            />
          </div>
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="outline" onClick={() => setRefundModalOpen(false)}>Cancel</Button>
            <Button
              size="sm"
              variant="primary"
              disabled={busy || reqRefundReason.trim().length < 3}
              onClick={async () => {
                setBusy(true);
                try {
                  const res = await api.post("/refunds/request", {
                    order_id: order.id,
                    method: reqRefundMethod,
                    reason: reqRefundReason.trim(),
                  });
                  pushToast(`Refund request ${res.data?.refund_reference} submitted for admin review.`, "success");
                  setRefundModalOpen(false);
                  qc.invalidateQueries({ queryKey: ["my-refunds"] });
                  void refetch();
                } catch (err) {
                  pushToast(getApiError(err, "Could not submit refund request"), "error");
                } finally {
                  setBusy(false);
                }
              }}
            >
              {busy ? "Submitting..." : "Submit Refund Request"}
            </Button>
          </div>
        </div>
      </Modal>

      <ConfirmModal
        open={confirmCancelOpen}
        title={`Cancel Order ${order.order_number}?`}
        message="Are you sure you want to cancel this order? Note: Customer-cancelled paid orders are not refunded through the CollegeBites app. (Automatic refunds apply only on oversell or canteen/kitchen rejection.)"
        confirmLabel="Confirm Cancellation"
        busy={busy}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={handleConfirmCancelOrder}
      />
    </div>
  );
};
