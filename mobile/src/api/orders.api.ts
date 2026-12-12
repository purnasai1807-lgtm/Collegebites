import axios from "axios";
import { getMobileApiError, mobileApi } from "./client";
import { useMobileStore } from "../store/useMobileStore";

export const ordersApi = {
  getPickupSlots: async (canteenId: string) =>
    (await mobileApi.get(`/orders/slots/${encodeURIComponent(canteenId)}`)).data,

  checkout: async (
    payload: {
      canteen_id: string;
      counter_id?: string | null;
      location_qr_code?: string | null;
      pickup_slot_id?: string | null;
      order_type?: "pickup" | "dine_in" | "walk_in" | "kiosk" | "qr_table";
      order_channel?: "web" | "mobile" | "qr" | "pos" | "kiosk";
      payment_method: "razorpay";
      idempotency_key: string;
      guest_name?: string | null;
      guest_phone?: string | null;
      guest_email?: string | null;
      notes?: string | null;
      accepted_policy: boolean;
    },
    idempotencyKey: string
  ) =>
    (
      await mobileApi.post("/orders/checkout", payload, {
        headers: { "X-Idempotency-Key": idempotencyKey },
      })
    ).data,

  listMyOrders: async () => (await mobileApi.get("/orders/my")).data,

  getOrder: async (orderIdOrNumber: string, guestToken?: string) => {
    const suffix = guestToken ? `?guest_token=${encodeURIComponent(guestToken)}` : "";
    return (await mobileApi.get(`/orders/${encodeURIComponent(orderIdOrNumber)}${suffix}`)).data;
  },

  lookupGuestOrders: async (orderNumber: string, guestContact: string) =>
    (
      await mobileApi.post("/orders/guest/lookup", {
        order_number: orderNumber,
        guest_contact: guestContact,
      })
    ).data,

  cancelOrder: async (orderId: string, reason: string, guestToken?: string) => {
    const suffix = guestToken ? `?guest_token=${encodeURIComponent(guestToken)}` : "";
    return (await mobileApi.post(`/orders/${encodeURIComponent(orderId)}/cancel${suffix}`, { reason })).data;
  },

  reorder: async (orderId: string, guestToken?: string) => {
    const suffix = guestToken ? `?guest_token=${encodeURIComponent(guestToken)}` : "";
    return (await mobileApi.post(`/orders/${encodeURIComponent(orderId)}/reorder${suffix}`, {})).data;
  },

  syncPendingOrderIntents: async (): Promise<{ submitted: number; remaining: number }> => {
    const store = useMobileStore.getState();
    if (!store.isOnline) return { submitted: 0, remaining: store.pendingOrderIntents.length };

    let submitted = 0;
    for (const intent of store.pendingOrderIntents.filter((item) => item.status === "pending")) {
      store.updateOrderIntent(intent.idempotencyKey, { status: "syncing" });
      try {
        await ordersApi.checkout(
          intent.payload as Parameters<typeof ordersApi.checkout>[0],
          intent.idempotencyKey
        );
        store.removeOrderIntent(intent.idempotencyKey);
        submitted += 1;
      } catch (error: unknown) {
        const status = axios.isAxiosError(error) ? error.response?.status : undefined;
        if (!axios.isAxiosError(error) || !error.response) {
          store.updateOrderIntent(intent.idempotencyKey, {
            status: "pending",
            lastError: "Waiting for network reconnection.",
          });
          break;
        }
        if (status === 409) {
          store.updateOrderIntent(intent.idempotencyKey, {
            status: "conflict",
            lastError: "An order with this idempotency key already exists.",
          });
        } else {
          store.updateOrderIntent(intent.idempotencyKey, {
            status: "pending",
            lastError: getMobileApiError(error, "Server rejected the order intent."),
          });
        }
      }
    }
    return {
      submitted,
      remaining: useMobileStore.getState().pendingOrderIntents.length,
    };
  },
};
