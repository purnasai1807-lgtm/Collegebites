import React, { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, CreditCard, ShieldAlert, Trash2 } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { useAppStore } from "../../store/useAppStore";
import { useOfflineStore } from "../../store/useOfflineStore";
import type { Canteen, CartSummary, CollegeSettings, Order } from "../../types";
import { BrandEmptyState, BrandLogo } from "../../components/branding/BrandLogo";
import { Badge, Button, Card, Input, InputPromptModal, Modal, Select, useToast } from "../../components/ui/Primitives";
import { openRazorpayModal, getPublicRazorpayKeyId } from "../../utils/razorpay";
import type { CustomQRConfigStatus } from "../../types/customQr";
import {
  fetchWithOfflineCache,
  flushSyncQueue,
  listOfflineOrderIntents,
  removeOfflineOrderIntent,
  saveOfflineOrderIntent,
} from "../../utils/offlineSync";

export const CheckoutPage: React.FC = () => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const {
    user,
    selectedCanteenId,
    selectedCounterId,
    selectedTableId,
    scannedLocationQrCode,
    saveGuestOrderToken,
  } = useAppStore();

  const { data: college } = useQuery<CollegeSettings>({
    queryKey: ["college-settings"],
    queryFn: () => fetchWithOfflineCache("college:settings", async () => (await api.get("/canteens/college")).data),
  });

  const { data: rawCanteens = [] } = useQuery<Canteen[]>({
    queryKey: ["canteens"],
    queryFn: () =>
      fetchWithOfflineCache("canteens", async () => {
        const data = (await api.get("/canteens")).data;
        return Array.isArray(data) ? data : [];
      }),
  });
  const canteens = Array.isArray(rawCanteens) ? rawCanteens : [];

  const activeCanteen = useMemo(
    () => canteens.find((c) => c.id === selectedCanteenId) || canteens[0],
    [canteens, selectedCanteenId]
  );

  const { data: cart, refetch: refetchCart } = useQuery<CartSummary>({
    queryKey: ["cart", activeCanteen?.id],
    enabled: Boolean(activeCanteen?.id),
    queryFn: () =>
      fetchWithOfflineCache(`cart:${activeCanteen!.id}`, async () =>
        (await api.get(`/carts?canteen_id=${activeCanteen!.id}`)).data
      ),
    refetchInterval: () => (typeof navigator !== "undefined" && navigator.onLine === false ? false : 25_000),
  });

  const { data: rawSlots = [] } = useQuery<any[]>({
    queryKey: ["pickup-slots", activeCanteen?.id],
    enabled: Boolean(activeCanteen?.id),
    queryFn: () =>
      fetchWithOfflineCache(`slots:${activeCanteen!.id}`, async () => {
        const data = (await api.get(`/orders/slots/${activeCanteen!.id}`)).data;
        return Array.isArray(data) ? data : [];
      }),
  });
  const slots = Array.isArray(rawSlots) ? rawSlots : [];

  const [slotId, setSlotId] = useState("");
  const [selectedMethod, setSelectedMethod] = useState<"razorpay" | "wallet" | "split" | "custom_qr">("razorpay");
  const paymentMethod = selectedMethod === "split" ? "razorpay" : selectedMethod;
  const { data: wallet } = useQuery<{ balance: string; currency: string; spend_only: boolean }>({
    queryKey: ["wallet", user?.id],
    enabled: Boolean(user?.id),
    queryFn: async () => (await api.get("/wallet")).data,
  });
  const walletBalanceNum = Number(wallet?.balance ?? 0);
  const cartTotalNum = Number(cart?.total_amount ?? 0);
  const walletInsufficient = Boolean(user) && walletBalanceNum < cartTotalNum;
  const splitEligible = Boolean(user) && walletBalanceNum > 0 && walletBalanceNum < cartTotalNum && (cartTotalNum - walletBalanceNum) >= 1;
  const splitRemainingInr = splitEligible ? (cartTotalNum - walletBalanceNum).toFixed(2) : "0.00";
  const { data: customQrConfig } = useQuery<CustomQRConfigStatus>({
    queryKey: ["custom-qr-config"],
    staleTime: 60_000,
    queryFn: async () => (await api.get("/payments/custom-qr/config")).data,
  });
  const [orderType, setOrderType] = useState<"pickup" | "dine_in" | "qr_table">(
    selectedTableId ? "qr_table" : "pickup"
  );
  const [acceptedPolicy, setAcceptedPolicy] = useState(false);

  // Guest contact state (direct guest checkout without OTP)
  const [guestName, setGuestName] = useState("");
  const [guestEmail, setGuestEmail] = useState("");
  const [guestPhone, setGuestPhone] = useState("");

  // Gateway Checkout Sheet / Note modal state
  const [pendingOrder, setPendingOrder] = useState<Order | null>(null);
  const [noteModalItem, setNoteModalItem] = useState<{ id: string; note: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const isOnline = useOfflineStore((s) => s.isOnline);
  const connectivityMode = useOfflineStore((s) => s.connectivityMode);
  const [intentRev, setIntentRev] = useState(0);
  const savedOrderIntents = useMemo(() => listOfflineOrderIntents(), [intentRev, isOnline, connectivityMode]);
  const getOrCreateCheckoutIdemKey = useAppStore((s) => s.getOrCreateCheckoutIdemKey);
  const clearCheckoutIdemKey = useAppStore((s) => s.clearCheckoutIdemKey);

  const updateItemQty = async (cartItemId: string, newQty: number) => {
    try {
      const targetItem = cart?.items.find((x) => x.id === cartItemId);
      if (targetItem && newQty > targetItem.quantity && targetItem.available_portions != null) {
        const totalForFood = (cart?.items || [])
          .filter((x) => x.food_item_id === targetItem.food_item_id)
          .reduce((s, x) => s + (x.id === cartItemId ? newQty : x.quantity), 0);
        if (totalForFood > targetItem.available_portions) {
          pushToast(`Only ${targetItem.available_portions} left of ${targetItem.item_name}.`, "error");
          return;
        }
      }
      await api.patch(`/carts/items/${cartItemId}`, { quantity: newQty });
      refetchCart();
    } catch (err) {
      pushToast(getApiError(err), "error");
    }
  };

  const submitItemNote = async (nextNote: string) => {
    if (!noteModalItem) return;
    setBusy(true);
    try {
      await api.patch(`/carts/items/${noteModalItem.id}`, { special_instructions: nextNote.trim() || "" });
      refetchCart();
      setNoteModalItem(null);
      pushToast("Item customization updated", "success");
    } catch (err) {
      pushToast(getApiError(err), "error");
    } finally {
      setBusy(false);
    }
  };

  const placeOrder = async () => {
    if (!activeCanteen || !cart || cart.items.length === 0) return;
    if (!acceptedPolicy) {
      return pushToast("Please acknowledge the college cancellation & payment policy", "error");
    }
    const cartSig = `${activeCanteen.id}:${cart.total_amount}:${cart.items
      .map((i) => `${i.id}:${i.quantity}`)
      .join(",")}:${paymentMethod}`;
    const checkoutIdemKey = getOrCreateCheckoutIdemKey(cartSig);
    const checkoutPayload = {
      canteen_id: activeCanteen.id,
      counter_id: selectedCounterId || null,
      table_id: selectedTableId || null,
      location_qr_code: scannedLocationQrCode || null,
      pickup_slot_id: slotId || null,
      order_type: orderType,
      order_channel: scannedLocationQrCode ? ("qr" as const) : ("web" as const),
      payment_method: paymentMethod,
      idempotency_key: checkoutIdemKey,
      guest_name: !user ? guestName : null,
      guest_phone: !user && guestPhone.trim() ? guestPhone.trim() : null,
      guest_email: !user && guestEmail.trim() ? guestEmail.trim() : null,
      accepted_policy: acceptedPolicy,
    };
    if (connectivityMode !== "ONLINE" || !isOnline || (typeof navigator !== "undefined" && navigator.onLine === false)) {
      saveOfflineOrderIntent(checkoutIdemKey, checkoutPayload);
      setIntentRev((n) => n + 1);
      pushToast(
        "Order intent saved offline. It will synchronize automatically when internet returns; no payment or QR has been confirmed.",
        "info"
      );
      return;
    }
    setBusy(true);
    try {
      if (selectedMethod === "custom_qr") {
        if (!customQrConfig?.can_generate_qr) {
          pushToast(
            "Custom Dynamic UPI QR activation is pending (API credentials not yet configured). Please use Razorpay.",
            "info"
          );
          return;
        }
        const cqrRes = await api.post<{
          order_id: string;
          order_number: string;
          guest_access_token?: string | null;
          payment: { status: string };
        }>(
          "/payments/custom-qr/checkout",
          {
            canteen_id: activeCanteen.id,
            order_type: orderType === "dine_in" || orderType === "qr_table" ? orderType : "pickup",
            idempotency_key: checkoutIdemKey,
            guest_name: !user ? guestName : null,
            guest_phone: !user && guestPhone.trim() ? guestPhone.trim() : null,
            guest_email: !user && guestEmail.trim() ? guestEmail.trim() : null,
            accepted_policy: acceptedPolicy,
            use_cart: true,
          },
          { headers: { "X-Idempotency-Key": checkoutIdemKey } }
        );
        clearCheckoutIdemKey();
        if (cqrRes.data.guest_access_token) {
          saveGuestOrderToken(cqrRes.data.order_number, cqrRes.data.guest_access_token);
        }
        qc.invalidateQueries({ queryKey: ["cart", activeCanteen.id] });
        navigate(`/orders/${cqrRes.data.order_number}`);
        return;
      }
      const res = await api.post<Order>(
        "/orders/checkout",
        checkoutPayload,
        { headers: { "X-Idempotency-Key": checkoutIdemKey } }
      );

      clearCheckoutIdemKey();
      const ord = res.data;
      if (ord.guest_access_token) {
        saveGuestOrderToken(ord.order_number, ord.guest_access_token);
      }
      qc.invalidateQueries({ queryKey: ["cart", activeCanteen.id] });

      if (selectedMethod === "wallet") {
        const paidRes = await api.post<Order>(`/payments/wallet/pay/${ord.id}`);
        qc.invalidateQueries({ queryKey: ["wallet"] });
        qc.invalidateQueries({ queryKey: ["wallet-transactions"] });
        const paidOrd = paidRes.data;
        if (paidOrd.status === "PAYMENT_FAILED") {
          pushToast(paidOrd.failure_reason || "Sorry, this item just sold out.", "error");
        } else {
          pushToast(`Wallet payment confirmed! Token: ${paidOrd.pickup_token_code}`, "success");
        }
        navigate(`/orders/${paidOrd.order_number}`);
        return;
      }

      let ordWithToken: Order = ord.guest_access_token ? ord : { ...ord };
      if (selectedMethod === "split") {
        const splitRes = await api.post<Order>(`/payments/split/pay/${ord.id}`, {
          wallet_amount: Number(walletBalanceNum.toFixed(2)),
        });
        qc.invalidateQueries({ queryKey: ["wallet"] });
        qc.invalidateQueries({ queryKey: ["wallet-transactions"] });
        ordWithToken = splitRes.data;
        pushToast(
          `₹${ordWithToken.wallet_amount_applied || walletBalanceNum.toFixed(2)} applied from wallet. Complete the remaining ₹${splitRemainingInr} via Razorpay.`,
          "info"
        );
      }
      if (ordWithToken.razorpay_order_id && getPublicRazorpayKeyId(ordWithToken)) {
        const opened = await openRazorpayModal({
          order: ordWithToken,
          prefill: !user
            ? {
                name: guestName.trim() || undefined,
                email: guestEmail.trim() || undefined,
                contact: guestPhone.trim() || undefined,
              }
            : { name: user.full_name, email: user.email || undefined, contact: user.phone || undefined },
          description: `${college?.college_name || "CollegeBites"} • ${ordWithToken.order_number}`,
          onVerified: (verified) => {
            if (verified.status === "PAYMENT_EXCEPTION" || (verified.refund_status && verified.refund_status !== "NOT_REQUIRED")) {
              pushToast(
                "Your payment was received, but the item is no longer available. A refund has been initiated.",
                "info"
              );
            } else {
              pushToast(`Payment successful! Your order is confirmed. Token: ${verified.pickup_token_code}`, "success");
            }
            setPendingOrder(null);
            navigate(`/orders/${verified.order_number}`);
          },
          onError: (err) => {
            pushToast(getApiError(err, "Razorpay payment failed"), "error");
            navigate(`/orders/${ordWithToken.order_number}`);
          },
          onDismiss: () => {
            pushToast("Razorpay checkout closed. You can complete or retry payment on your order page.", "info");
            navigate(`/orders/${ordWithToken.order_number}`);
          },
        });
        if (opened) return;
      }
      setPendingOrder(ordWithToken);
    } catch (err) {
      pushToast(getApiError(err, "Checkout failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const launchGatewayCheckout = async () => {
    if (!pendingOrder) return;
    if (pendingOrder.razorpay_order_id && getPublicRazorpayKeyId(pendingOrder)) {
      const opened = await openRazorpayModal({
        order: pendingOrder,
        description: `${college?.college_name || "CollegeBites"} • ${pendingOrder.order_number}`,
        onVerified: (verified) => {
          if (verified.status === "PAYMENT_EXCEPTION" || (verified.refund_status && verified.refund_status !== "NOT_REQUIRED")) {
            pushToast(
              "Your payment was received, but the item is no longer available. A refund has been initiated.",
              "info"
            );
          } else {
            pushToast(`Payment successful! Your order is confirmed. Token: ${verified.pickup_token_code}`, "success");
          }
          setPendingOrder(null);
          navigate(`/orders/${verified.order_number}`);
        },
        onError: (err) => pushToast(getApiError(err, "Payment verification failed"), "error"),
        onDismiss: () => pushToast("Payment window closed before completion.", "info"),
      });
      if (opened) return;
    }
    pushToast("Razorpay public key is not configured in this environment.", "error");
  };

  const syncPendingPaymentStatus = async () => {
    if (!pendingOrder) return;
    setBusy(true);
    try {
      const headers = pendingOrder.guest_access_token
        ? { "X-Guest-Token": pendingOrder.guest_access_token }
        : undefined;
      const res = await api.post<Order>(`/payments/razorpay/sync/${pendingOrder.id}`, {}, { headers });
      if (res.data.status === "PAYMENT_EXCEPTION" || (res.data.refund_status && res.data.refund_status !== "NOT_REQUIRED")) {
        pushToast(
          "Your payment was received, but the item is no longer available. A refund has been initiated.",
          "info"
        );
        setPendingOrder(null);
        navigate(`/orders/${res.data.order_number}`);
      } else if (res.data.payment_status === "CONFIRMED") {
        pushToast(`Payment successful! Your order is confirmed. Token: ${res.data.pickup_token_code}`, "success");
        setPendingOrder(null);
        navigate(`/orders/${res.data.order_number}`);
      } else {
        pushToast("No captured Razorpay payment found yet. Complete payment or check order status.", "info");
      }
    } catch (err) {
      pushToast(getApiError(err, "Could not sync Razorpay payment status"), "error");
    } finally {
      setBusy(false);
    }
  };

  const simulatePaymentFailure = async () => {
    if (!pendingOrder) return;
    setBusy(true);
    try {
      const gTok = pendingOrder.guest_access_token
        ? `?guest_token=${encodeURIComponent(pendingOrder.guest_access_token)}`
        : "";
      await api.post(`/payments/razorpay/fail${gTok}`, {
        order_id: pendingOrder.id,
        razorpay_order_id: pendingOrder.razorpay_order_id,
        reason: "Customer cancelled payment on Razorpay gateway",
      });
      pushToast("Payment unsuccessful. Your reservation will be released after payment status verification.", "error");
      setPendingOrder(null);
      navigate(`/orders/${pendingOrder.order_number}`);
    } catch (err) {
      pushToast(getApiError(err), "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {!cart || cart.items.length === 0 ? (
        <div className="mx-auto max-w-xl px-4 py-14">
          <BrandEmptyState
            title={pendingOrder ? "Complete Your Payment" : "Your Cart is Empty"}
            description={
              pendingOrder
                ? `Order ${pendingOrder.order_number} is created and awaiting payment verification.`
                : "Browse our campus canteens and add delicious items first."
            }
            action={!pendingOrder ? <Button onClick={() => navigate("/")}>Explore Menu</Button> : undefined}
          />
        </div>
      ) : (
        <div className="mx-auto max-w-6xl px-4 py-6">
      <div className="mb-6 flex items-center gap-3">
        <BrandLogo size="sm" />
        <h1 className="text-2xl font-extrabold text-slate-900">Checkout • {activeCanteen?.name}</h1>
      </div>

      {connectivityMode !== "ONLINE" && (
        <div className="mb-4 rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950">
          <b>{connectivityMode.replace(/_/g, " ")}:</b> Online Razorpay payments require an active internet connection.
          You can still save an offline order intent — it will submit idempotently when internet returns without creating duplicate orders.
        </div>
      )}

      {savedOrderIntents.length > 0 && (
        <Card className="mb-4 p-4 border-indigo-200 bg-indigo-50/50 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-extrabold text-indigo-950">
              Saved Offline Order Intents ({savedOrderIntents.length})
            </div>
            {connectivityMode === "ONLINE" && (
              <Button
                size="sm"
                variant="primary"
                onClick={async () => {
                  await flushSyncQueue(qc);
                  setIntentRev((n) => n + 1);
                  pushToast("Synchronized saved order intents", "success");
                }}
              >
                Sync Saved Intents Now
              </Button>
            )}
          </div>
          {savedOrderIntents.map((intent) => (
            <div
              key={intent.idempotencyKey}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-white border border-indigo-100 px-3 py-2 text-xs"
            >
              <div>
                <div className="font-mono text-[11px] font-bold text-slate-800">{intent.idempotencyKey}</div>
                <div className="text-[11px] text-slate-500">
                  Saved {new Date(intent.createdAt).toLocaleTimeString()} • Status: <b>{intent.status}</b>
                  {intent.lastError ? ` • ${intent.lastError}` : ""}
                </div>
              </div>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  removeOfflineOrderIntent(intent.idempotencyKey);
                  setIntentRev((n) => n + 1);
                }}
              >
                Dismiss
              </Button>
            </div>
          ))}
        </Card>
      )}

      {cart.validation_errors.length > 0 && (
        <div className="mb-4 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-800">
          {cart.validation_errors.map((e, i) => (
            <div key={i}>• {e}</div>
          ))}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2 space-y-5">
          {/* Items */}
          <Card className="p-5 space-y-3">
            <h2 className="font-bold text-slate-900">Order Items ({cart.items.length})</h2>
            {cart.items.map((it) => (
              <div key={it.id} className="flex items-start justify-between gap-3 border-b border-slate-100 pb-3 last:border-none">
                <div>
                  <div className="font-bold text-sm text-slate-900">
                    {it.item_name} {it.variant_name ? `(${it.variant_name})` : ""}
                  </div>
                  <div className="text-xs text-slate-500">₹{it.unit_price} base</div>
                  {it.customizations.map((c, idx) => (
                    <div key={idx} className="text-[11px] text-slate-500">
                      + {c.option_name}: {c.option_value} {Number(c.total_price) > 0 ? `(₹${c.total_price})` : ""}
                    </div>
                  ))}
                  {it.special_instructions && (
                    <div className="text-[11px] italic text-slate-500">Note: {it.special_instructions}</div>
                  )}
                  <button
                    type="button"
                    onClick={() => setNoteModalItem({ id: it.id, note: it.special_instructions || "" })}
                    className="mt-0.5 text-[11px] font-semibold text-[#76010d] hover:underline"
                  >
                    {it.special_instructions ? "Edit note" : "+ Add kitchen note"}
                  </button>
                </div>
                <div className="flex items-center gap-3">
                  <div className="flex items-center gap-2 rounded-lg border border-slate-200 px-2 py-1 text-xs font-bold">
                    <button type="button" onClick={() => updateItemQty(it.id, it.quantity - 1)}>
                      -
                    </button>
                    <span>{it.quantity}</span>
                    <button type="button" onClick={() => updateItemQty(it.id, it.quantity + 1)}>
                      +
                    </button>
                  </div>
                  <span className="font-bold text-sm text-slate-900 w-16 text-right">₹{it.line_subtotal}</span>
                  <button
                    type="button"
                    onClick={() => updateItemQty(it.id, 0)}
                    className="text-slate-400 hover:text-red-600"
                    aria-label="Remove item"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>
            ))}
          </Card>

          {/* Guest Details */}
          {!user && (
            <Card className="p-5 space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-bold text-slate-900">Guest Ordering Details</h2>
                <Badge tone="blue">Direct Guest Checkout</Badge>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="guest-name" className="mb-1 block text-xs font-bold text-slate-700">Your Name *</label>
                  <Input id="guest-name" value={guestName} onChange={(e) => setGuestName(e.target.value)} placeholder="Visitor / Student Name" />
                </div>
                <div>
                  <label htmlFor="guest-phone" className="mb-1 block text-xs font-bold text-slate-700">Mobile Number (Order Contact) *</label>
                  <Input
                    id="guest-phone"
                    value={guestPhone}
                    onChange={(e) => setGuestPhone(e.target.value)}
                    placeholder="+919876543210"
                  />
                </div>
              </div>
              <div>
                <label htmlFor="guest-email" className="mb-1 block text-xs font-bold text-slate-700">
                  Email Address for Order Receipts (Optional)
                </label>
                <Input
                  id="guest-email"
                  type="email"
                  value={guestEmail}
                  onChange={(e) => setGuestEmail(e.target.value)}
                  placeholder="you@college.edu"
                />
              </div>
            </Card>
          )}

          {/* Pickup Slot & Payment Method */}
          <Card className="p-5 space-y-4">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-bold text-slate-700">Order Type</label>
                <Select value={orderType} onChange={(e) => setOrderType(e.target.value as any)}>
                  <option value="pickup">Self Pickup at Counter</option>
                  <option value="dine_in">Dine-in</option>
                  {selectedTableId && <option value="qr_table">Table QR Order</option>}
                </Select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-bold text-slate-700">Pickup Slot (Optional)</label>
                <Select value={slotId} onChange={(e) => setSlotId(e.target.value)}>
                  <option value="">Immediate (~{cart.estimated_prep_minutes} mins)</option>
                  {slots.map((s) => (
                    <option key={s.id} value={s.id} disabled={s.available_count <= 0}>
                      {s.slot_date} {s.start_time.slice(0, 5)}–{s.end_time.slice(0, 5)} ({s.available_count} left)
                    </option>
                  ))}
                </Select>
              </div>
            </div>

            <div>
              <div className="mb-2 flex items-center justify-between">
                <label className="text-xs font-bold text-slate-700">Online Payment Gateway</label>
                <Badge tone="green">Razorpay Verified • Online Only</Badge>
              </div>
              {activeCanteen?.allow_online_payment && (college?.razorpay_enabled ?? true) ? (
                <button
                  type="button"
                  onClick={() => setSelectedMethod("razorpay")}
                  className={`w-full rounded-xl border p-3.5 text-left text-xs font-bold transition ${
                    selectedMethod === "razorpay"
                      ? "border-[#76010d] bg-[#fdf8f0] text-[#380106] ring-1 ring-[#76010d]"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-2">
                      <CreditCard className="h-4 w-4 text-[#76010d]" />
                      <span>Razorpay Standard Checkout</span>
                    </span>
                    {selectedMethod === "razorpay" && <Badge tone="green">Selected</Badge>}
                  </div>
                  <div className="mt-1 font-normal text-slate-600">
                    UPI Apps (GPay, PhonePe, Paytm), UPI QR, Cards &amp; Netbanking • Server-verified HMAC signature
                  </div>
                </button>
              ) : (
                <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-800">
                  Razorpay online checkout is currently disabled for this canteen.
                </div>
              )}

              {user && (
                <button
                  type="button"
                  onClick={() => setSelectedMethod("wallet")}
                  className={`mt-2 w-full rounded-xl border p-3.5 text-left text-xs font-bold transition ${
                    selectedMethod === "wallet"
                      ? "border-[#76010d] bg-[#fdf8f0] text-[#380106] ring-1 ring-[#76010d]"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span>CollegeBites Wallet (Spend-Only)</span>
                    <Badge tone={walletInsufficient ? "red" : "green"}>
                      Balance: ₹{wallet?.balance ?? "0.00"}
                    </Badge>
                  </div>
                  <div className="mt-1 font-normal text-slate-600">
                    {walletInsufficient
                      ? "Insufficient wallet balance for this order. Top up from your Wallet page or pay with Razorpay."
                      : "Instant atomic payment — balance is debited and stock is deducted in a single transaction."}
                  </div>
                </button>
              )}

              {splitEligible && (
                <button
                  type="button"
                  onClick={() => setSelectedMethod("split")}
                  className={`mt-2 w-full rounded-xl border p-3.5 text-left text-xs font-bold transition ${
                    selectedMethod === "split"
                      ? "border-[#76010d] bg-[#fdf8f0] text-[#380106] ring-1 ring-[#76010d]"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span>Split Payment: Wallet + Razorpay</span>
                    <Badge tone="blue">₹{walletBalanceNum.toFixed(2)} + ₹{splitRemainingInr}</Badge>
                  </div>
                  <div className="mt-1 font-normal text-slate-600">
                    Use your ₹{walletBalanceNum.toFixed(2)} wallet balance now and pay the remaining ₹{splitRemainingInr} via Razorpay. Wallet debit is restored automatically if Razorpay fails.
                  </div>
                </button>
              )}

              <button
                type="button"
                onClick={() => setSelectedMethod("custom_qr")}
                className={`mt-2 w-full rounded-xl border p-3.5 text-left text-xs font-bold transition ${
                  selectedMethod === "custom_qr"
                    ? "border-[#76010d] bg-[#fdf8f0] text-[#380106] ring-1 ring-[#76010d]"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span>Custom Dynamic UPI QR</span>
                  <Badge tone={customQrConfig?.can_generate_qr ? "blue" : "amber"}>
                    {customQrConfig?.can_generate_qr ? "Ready" : "Activation Pending"}
                  </Badge>
                </div>
                <div className="mt-1 font-normal text-slate-600">
                  {customQrConfig?.can_generate_qr
                    ? "Order-specific fixed-amount dynamic UPI QR verified on backend before issuing your token."
                    : "Provider API credentials are not yet configured. No fake QR is shown — use Razorpay above to complete payment."}
                </div>
              </button>
            </div>
          </Card>
        </div>

        {/* Summary & Policy */}
        <div className="space-y-4">
          <Card className="p-5 space-y-4">
            <h2 className="font-bold text-slate-900">Bill Summary (Server Verified)</h2>

            <div className="space-y-2 border-t border-slate-100 pt-3 text-sm">
              <div className="flex justify-between text-slate-600">
                <span>Order Subtotal</span>
                <span>₹{cart.subtotal_amount}</span>
              </div>
              <div className="flex justify-between border-t border-slate-200 pt-2 text-lg font-extrabold text-slate-900">
                <span>Final Payable Amount</span>
                <span>₹{cart.total_amount}</span>
              </div>
              <p className="text-[11px] text-slate-500">
                Listed prices are inclusive of applicable statutory taxes. No additional checkout tax or extra charges.
              </p>
            </div>

            {/* College Cancellation & Payment Policy */}
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950 space-y-2">
              <div className="flex items-center gap-1.5 font-bold">
                <ShieldAlert className="h-4 w-4 text-amber-700 shrink-0" /> College Payment & Cancellation Policy
              </div>
              <p className="leading-relaxed text-[11px]">{college?.cancellation_policy_text}</p>
              <label className="flex items-start gap-2 font-semibold cursor-pointer">
                <input
                  type="checkbox"
                  checked={acceptedPolicy}
                  onChange={(e) => setAcceptedPolicy(e.target.checked)}
                  className="mt-0.5 rounded border-amber-400"
                />
                <span>I acknowledge the college payment policy (no cancellation refunds; automatic refund on oversell or canteen/kitchen rejection).</span>
              </label>
            </div>

            {!isOnline && (
              <div className="rounded-xl border border-red-200 bg-red-50 p-3 text-xs font-semibold text-red-800">
                Offline Mode: Order submission and payment processing are locked until internet connectivity is restored to prevent unverified or duplicate charges.
              </div>
            )}

            <Button
              variant="primary"
              size="lg"
              className="w-full"
              disabled={busy || cart.validation_errors.length > 0 || (selectedMethod === "wallet" && walletInsufficient)}
              onClick={placeOrder}
            >
              {!isOnline
                ? "Save Order Intent for Reconnection"
                : busy
                ? "Processing..."
                : selectedMethod === "wallet"
                ? walletInsufficient
                  ? "Insufficient Wallet Balance"
                  : `Pay ₹${cart.total_amount} with Wallet`
                : selectedMethod === "split"
                ? `Use ₹${walletBalanceNum.toFixed(2)} Wallet + Pay ₹${splitRemainingInr} Razorpay`
                : selectedMethod === "custom_qr"
                ? customQrConfig?.can_generate_qr
                  ? `Pay ₹${cart.total_amount} via Dynamic UPI QR`
                  : "Custom UPI QR Activation Pending"
                : `Pay ₹${cart.total_amount} with Razorpay`}
            </Button>
          </Card>
        </div>
      </div>
    </div>
      )}

      {/* Razorpay Checkout Modal */}
      <Modal
        open={Boolean(pendingOrder)}
        onClose={() => {}}
        title="Razorpay Online Checkout"
      >
        {pendingOrder && (
          <div className="space-y-4" data-order-id={pendingOrder.id} data-order-number={pendingOrder.order_number}>
            <div className="rounded-xl bg-[#380106] p-4 text-white flex items-center justify-between">
              <div className="flex items-center gap-3">
                <BrandLogo size="sm" variant="dark" />
                <div>
                  <div className="text-xs text-[#fdedce]/80">CollegeBites • {pendingOrder.order_number}</div>
                  <div className="text-2xl font-extrabold">₹{pendingOrder.total_amount}</div>
                </div>
              </div>
              <Badge tone="amber">RZP: {pendingOrder.razorpay_order_id}</Badge>
            </div>

            <div className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-xs font-semibold text-amber-950">
              Your items are reserved. Complete payment within 5 minutes.
              {pendingOrder.reservation_expires_at && (
                <span className="ml-1 font-mono text-amber-800">
                  (Expires at {new Date(pendingOrder.reservation_expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })})
                </span>
              )}
            </div>

            <div className="rounded-xl bg-slate-50 border border-slate-200 p-3 text-xs text-slate-600 flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-amber-600 shrink-0 mt-0.5" />
              <span>
                {getPublicRazorpayKeyId(pendingOrder)
                  ? "Backend independently verifies Razorpay HMAC signature and amount/currency before issuing your Pickup Token, QR code & digital receipt."
                  : "Razorpay gateway API credentials (RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET) are not configured on this server yet. Add your Razorpay Test or Live keys in deployment environment settings to open Razorpay Checkout."}
              </span>
            </div>

            <div className="flex flex-wrap gap-2">
              {getPublicRazorpayKeyId(pendingOrder) && (
                <Button variant="success" className="flex-1" disabled={busy} onClick={launchGatewayCheckout}>
                  Pay ₹{pendingOrder.total_amount} via Razorpay
                </Button>
              )}
              <Button
                variant={getPublicRazorpayKeyId(pendingOrder) ? "outline" : "primary"}
                className={getPublicRazorpayKeyId(pendingOrder) ? undefined : "flex-1"}
                disabled={busy}
                onClick={() => navigate(`/orders/${pendingOrder.order_number}`)}
              >
                View Order Status
              </Button>
              <Button variant="outline" disabled={busy || !isOnline} onClick={() => void syncPendingPaymentStatus()}>
                Check Payment Status
              </Button>
              <Button variant="outline" disabled={busy} onClick={simulatePaymentFailure}>
                Cancel / Fail
              </Button>
            </div>
          </div>
        )}
      </Modal>

      <InputPromptModal
        open={Boolean(noteModalItem)}
        title="Kitchen Preparation Instructions"
        label="Special Note for this Dish"
        defaultValue={noteModalItem?.note || ""}
        placeholder="e.g. Extra crispy, pack chutney separately"
        submitLabel="Save Note"
        busy={busy}
        onCancel={() => setNoteModalItem(null)}
        onSubmit={submitItemNote}
      />
    </>
  );
};
