import axios from "axios";
import Constants from "expo-constants";
import { create } from "zustand";
import * as SecureStore from "expo-secure-store";
import { Platform } from "react-native";
import {
  stripSensitiveMobileFields,
  type MobileConnectivityMode,
} from "../utils/connectivity";

const API_URL =
  process.env.EXPO_PUBLIC_API_URL ||
  (Constants.expoConfig?.extra?.apiUrl as string | undefined) ||
  "http://127.0.0.1:8000/api/v1";

async function setSecure(key: string, val: string | null) {
  if (Platform.OS === "web") {
    if (val === null) localStorage.removeItem(key);
    else localStorage.setItem(key, val);
    return;
  }
  if (val === null) await SecureStore.deleteItemAsync(key);
  else await SecureStore.setItemAsync(key, val);
}

async function getSecure(key: string): Promise<string | null> {
  if (Platform.OS === "web") return localStorage.getItem(key);
  return await SecureStore.getItemAsync(key);
}

async function getSecureSafely(key: string): Promise<string | null> {
  try {
    return await getSecure(key);
  } catch (error) {
    console.warn(`Could not restore local app state for ${key}.`, error);
    return null;
  }
}

function parseStoredJson(raw: string | null, key: string): unknown {
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch (error) {
    console.warn(`Ignoring invalid local app state for ${key}.`, error);
    return null;
  }
}

export interface MobileUser {
  id: string;
  full_name: string;
  email?: string | null;
  phone?: string | null;
  roles: string[];
}

export interface PendingOrderIntent {
  idempotencyKey: string;
  payload: Record<string, any>;
  createdAt: string;
  status: "pending" | "syncing" | "submitted" | "conflict";
  lastError?: string;
}

function isMobileUser(value: unknown): value is MobileUser {
  if (!value || typeof value !== "object") return false;
  const user = value as Record<string, unknown>;
  return (
    typeof user.id === "string" &&
    typeof user.full_name === "string" &&
    Array.isArray(user.roles) &&
    user.roles.every((role) => typeof role === "string")
  );
}

function parseStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

function parseGuestTokens(value: unknown): Record<string, string> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return Object.fromEntries(
    Object.entries(value).filter(
      (entry): entry is [string, string] => typeof entry[1] === "string"
    )
  );
}

interface MobileState {
  accessToken: string | null;
  refreshToken: string | null;
  user: MobileUser | null;
  guestSessionId: string;
  selectedCanteenId: string | null;
  scannedQrCode: string | null;
  guestOrderTokens: Record<string, string>;
  cachedOrders: Record<string, any>;
  cachedReceipts: Record<string, any>;
  cachedCanteens: any[];
  cachedMenuByCanteen: Record<string, any[]>;
  pendingOrderIntents: PendingOrderIntent[];
  isOnline: boolean;
  connectivityMode: MobileConnectivityMode;
  lastOnlineAt: string | null;
  lastSyncAt: string | null;
  onboardingSeen: boolean;
  hydrated: boolean;

  hydrate: () => Promise<void>;
  setAuth: (access: string, refresh: string, user: MobileUser) => Promise<void>;
  logout: (skipServer?: boolean) => Promise<void>;
  setCanteen: (canteenId: string, qrCode?: string | null) => void;
  saveGuestOrderToken: (orderNumber: string, token: string) => void;
  saveCachedOrder: (orderNumber: string, orderObj: any) => void;
  saveCachedReceipt: (orderNumber: string, receiptObj: any) => void;
  saveCachedCanteens: (list: any[]) => void;
  saveCachedMenu: (canteenId: string, items: any[]) => void;
  enqueueOrderIntent: (payload: Record<string, any>, idempotencyKey: string) => PendingOrderIntent;
  updateOrderIntent: (idempotencyKey: string, patch: Partial<PendingOrderIntent>) => void;
  removeOrderIntent: (idempotencyKey: string) => void;
  setOnlineStatus: (online: boolean) => void;
  setConnectivityMode: (mode: MobileConnectivityMode) => void;
  markSyncedNow: () => void;
  markOnboardingSeen: () => Promise<void>;
}

const MAX_CACHED_ORDERS = 10;
let hydrationPromise: Promise<void> | null = null;

export const useMobileStore = create<MobileState>((set, get) => ({
  accessToken: null,
  refreshToken: null,
  user: null,
  guestSessionId: "cb-mob-" + Math.random().toString(36).slice(2),
  selectedCanteenId: null,
  scannedQrCode: null,
  guestOrderTokens: {},
  cachedOrders: {},
  cachedReceipts: {},
  cachedCanteens: [],
  cachedMenuByCanteen: {},
  pendingOrderIntents: [],
  isOnline: true,
  connectivityMode: "ONLINE",
  lastOnlineAt: new Date().toISOString(),
  lastSyncAt: null,
  onboardingSeen: false,
  hydrated: false,

  hydrate: () => {
    if (get().hydrated) return Promise.resolve();
    if (hydrationPromise) return hydrationPromise;

    hydrationPromise = (async () => {
      const [
        access,
        refresh,
        userRaw,
        guestTokRaw,
        guestSess,
        orderKeysRaw,
        onboardingRaw,
        canteensRaw,
        menuKeysRaw,
        pendingIntentsRaw,
      ] = await Promise.all([
        getSecureSafely("cb_access"),
        getSecureSafely("cb_refresh"),
        getSecureSafely("cb_user"),
        getSecureSafely("cb_guest_tokens"),
        getSecureSafely("cb_guest_session"),
        getSecureSafely("cb_order_keys"),
        getSecureSafely("cb_onboarding_seen"),
        getSecureSafely("cb_cached_canteens"),
        getSecureSafely("cb_cached_menu_keys"),
        getSecureSafely("cb_pending_order_intents"),
      ]);

      let finalGuestSess = guestSess;
      if (!finalGuestSess) {
        finalGuestSess = "cb-mob-" + Math.random().toString(36).slice(2) + Date.now().toString(36);
        await setSecure("cb_guest_session", finalGuestSess).catch((error) => {
          console.warn("Could not persist the guest session identifier.", error);
        });
      }

      const parsedUser = parseStoredJson(userRaw, "cb_user");
      const parsedCanteens = parseStoredJson(canteensRaw, "cb_cached_canteens");
      const parsedOrders = parseStringArray(parseStoredJson(orderKeysRaw, "cb_order_keys"));
      const parsedMenus = parseStringArray(parseStoredJson(menuKeysRaw, "cb_cached_menu_keys"));
      const pendingIntentsParsed = parseStoredJson(pendingIntentsRaw, "cb_pending_order_intents");
      const parsedPendingIntents = Array.isArray(pendingIntentsParsed)
        ? pendingIntentsParsed
            .filter((entry: any) => entry && typeof entry.idempotencyKey === "string" && entry.payload)
            .slice(-20)
            .map((entry: any) => ({
              idempotencyKey: entry.idempotencyKey,
              payload: entry.payload,
              createdAt: entry.createdAt || new Date().toISOString(),
              status: entry.status === "syncing" ? "pending" : entry.status,
              lastError: entry.lastError,
            }))
        : [];
      const parsedGuestTokens = parseGuestTokens(parseStoredJson(guestTokRaw, "cb_guest_tokens"));

      const validUser = isMobileUser(parsedUser) ? parsedUser : null;
      const loadedCanteens = Array.isArray(parsedCanteens) ? parsedCanteens : [];
      const loadedOrders: Record<string, any> = {};
      const loadedReceipts: Record<string, any> = {};
      await Promise.all(
        parsedOrders.slice(-MAX_CACHED_ORDERS).map(async (ordNo) => {
          const cachedOrder = parseStoredJson(await getSecureSafely(`cb_order_${ordNo}`), `cb_order_${ordNo}`);
          if (cachedOrder && typeof cachedOrder === "object" && !Array.isArray(cachedOrder)) {
            loadedOrders[ordNo] = cachedOrder;
          }
          const cachedReceipt = parseStoredJson(await getSecureSafely(`cb_rec_${ordNo}`), `cb_rec_${ordNo}`);
          if (cachedReceipt && typeof cachedReceipt === "object" && !Array.isArray(cachedReceipt)) {
            loadedReceipts[ordNo] = cachedReceipt;
          }
        })
      );

      const loadedMenus: Record<string, any[]> = {};
      await Promise.all(
        parsedMenus.slice(-4).map(async (cid) => {
          const cachedMenu = parseStoredJson(
            await getSecureSafely(`cb_cached_menu_${cid}`),
            `cb_cached_menu_${cid}`
          );
          if (Array.isArray(cachedMenu)) loadedMenus[cid] = cachedMenu;
        })
      );

      set({
        accessToken: access,
        refreshToken: refresh,
        user: validUser,
        guestSessionId: finalGuestSess,
        guestOrderTokens: parsedGuestTokens,
        cachedOrders: loadedOrders,
        cachedReceipts: loadedReceipts,
        cachedCanteens: loadedCanteens,
        cachedMenuByCanteen: loadedMenus,
        pendingOrderIntents: parsedPendingIntents,
        onboardingSeen: onboardingRaw === "true",
        hydrated: true,
      });

      if (access) {
        void revalidateStoredSession(access, refresh).catch((error) => {
          console.warn("Could not revalidate the stored mobile session.", error);
        });
      }
    })().finally(() => {
      hydrationPromise = null;
    });

    return hydrationPromise;
  },
  markOnboardingSeen: async () => {
    set({ onboardingSeen: true });
    await setSecure("cb_onboarding_seen", "true").catch(() => {});
  },
  setAuth: async (access, refresh, user) => {
    await setSecure("cb_access", access);
    await setSecure("cb_refresh", refresh);
    await setSecure("cb_user", JSON.stringify(user));
    set({ accessToken: access, refreshToken: refresh, user });
  },
  logout: async (skipServer = false) => {
    const token = get().accessToken;
    if (!skipServer && token) {
      await axios.post(`${API_URL}/auth/logout`, {}, { headers: { Authorization: `Bearer ${token}` } }).catch(() => {});
    }
    await setSecure("cb_access", null);
    await setSecure("cb_refresh", null);
    await setSecure("cb_user", null);
    set({ accessToken: null, refreshToken: null, user: null });
  },
  setCanteen: (selectedCanteenId, scannedQrCode = null) => set({ selectedCanteenId, scannedQrCode }),
  saveGuestOrderToken: (orderNumber, token) => {
    const entries = Object.entries({ ...get().guestOrderTokens, [orderNumber]: token }).slice(-20);
    const next = Object.fromEntries(entries);
    set({ guestOrderTokens: next });
    setSecure("cb_guest_tokens", JSON.stringify(next)).catch(() => {});
  },
  saveCachedOrder: (orderNumber, orderObj) => {
    const nextMap = { ...get().cachedOrders, [orderNumber]: orderObj };
    const existingKeys = Object.keys(nextMap);
    const evicted = existingKeys.slice(0, Math.max(0, existingKeys.length - MAX_CACHED_ORDERS));
    const keptKeys = existingKeys.slice(-MAX_CACHED_ORDERS);
    evicted.forEach((k) => {
      delete nextMap[k];
      setSecure(`cb_order_${k}`, null).catch(() => {});
    });
    // Store compact snapshot to stay well below SecureStore's 2KB limit per item
    const compact = {
      id: orderObj.id,
      order_number: orderObj.order_number,
      canteen_id: orderObj.canteen_id,
      canteen_name: orderObj.canteen_name,
      counter_name: orderObj.counter_name,
      status: orderObj.status,
      payment_status: orderObj.payment_status,
      payment_method: orderObj.payment_method,
      subtotal_amount: orderObj.subtotal_amount,
      discount_amount: orderObj.discount_amount,
      tax_amount: orderObj.tax_amount,
      total_amount: orderObj.total_amount,
      pickup_token_code: orderObj.pickup_token_code,
      qr_token_raw: orderObj.qr_token_raw,
      guest_name: orderObj.guest_name,
      items: (orderObj.items || []).slice(0, 12).map((i: any) => ({
        id: i.id,
        item_name: i.item_name,
        variant_name: i.variant_name,
        quantity: i.quantity,
        line_subtotal: i.line_subtotal,
      })),
    };
    set({ cachedOrders: nextMap });
    setSecure(`cb_order_${orderNumber}`, JSON.stringify(stripSensitiveMobileFields(compact))).catch(() => {});
    setSecure("cb_order_keys", JSON.stringify(keptKeys)).catch(() => {});
  },
  saveCachedReceipt: (orderNumber, receiptObj) => {
    if (!orderNumber || !receiptObj) return;
    const compact = stripSensitiveMobileFields({
      receipt_number: receiptObj.receipt_number,
      order_number: receiptObj.order_number,
      pickup_token: receiptObj.pickup_token,
      canteen_name: receiptObj.canteen_name,
      counter_name: receiptObj.counter_name,
      order_date: receiptObj.order_date,
      order_time: receiptObj.order_time,
      payment_status: receiptObj.payment_status,
      payment_method: receiptObj.payment_method,
      total_paid: receiptObj.total_paid,
      qr_payload: receiptObj.qr_payload,
      is_reprint: receiptObj.is_reprint,
      reprint_count: receiptObj.reprint_count,
      items: (receiptObj.items || []).slice(0, 10).map((it: any) => ({
        item_name: it.item_name,
        quantity: it.quantity,
        unit_price: it.unit_price,
        line_subtotal: it.line_subtotal,
      })),
    });
    const nextRecs = { ...get().cachedReceipts, [orderNumber]: compact };
    set({ cachedReceipts: nextRecs });
    const serialized = JSON.stringify(compact);
    if (serialized.length <= 1950) {
      setSecure(`cb_rec_${orderNumber}`, serialized).catch(() => {});
    }
  },
  saveCachedCanteens: (list) => {
    const compact = (list || []).slice(0, 10).map((c: any) => ({
      id: c.id,
      name: c.name,
      slug: c.slug,
      location: c.location,
      crowd_level: c.crowd_level,
      estimated_wait_minutes: c.estimated_wait_minutes,
    }));
    set({ cachedCanteens: compact });
    setSecure("cb_cached_canteens", JSON.stringify(compact)).catch(() => {});
  },
  saveCachedMenu: (canteenId, items) => {
    const compact = (items || []).slice(0, 12).map((i: any) => ({
      id: i.id,
      name: i.name,
      base_price: i.base_price,
      is_available: i.is_available,
      veg_type: i.veg_type,
      prep_time_minutes: i.prep_time_minutes,
      category_name: i.category_name,
    }));
    const nextMap = { ...get().cachedMenuByCanteen, [canteenId]: compact };
    set({ cachedMenuByCanteen: nextMap });
    const serialized = JSON.stringify(compact);
    if (serialized.length <= 1900) {
      setSecure(`cb_cached_menu_${canteenId}`, serialized).catch(() => {});
      setSecure("cb_cached_menu_keys", JSON.stringify(Object.keys(nextMap).slice(-4))).catch(() => {});
    }
  },
  enqueueOrderIntent: (payload, idempotencyKey) => {
    const existing = get().pendingOrderIntents.find((intent) => intent.idempotencyKey === idempotencyKey);
    if (existing) return existing;
    const intent: PendingOrderIntent = {
      idempotencyKey,
      payload,
      createdAt: new Date().toISOString(),
      status: "pending",
    };
    const next = [...get().pendingOrderIntents, intent].slice(-20);
    set({ pendingOrderIntents: next });
    setSecure("cb_pending_order_intents", JSON.stringify(next)).catch(() => {});
    return intent;
  },
  updateOrderIntent: (idempotencyKey, patch) => {
    const next = get().pendingOrderIntents.map((intent) =>
      intent.idempotencyKey === idempotencyKey ? { ...intent, ...patch } : intent
    );
    set({ pendingOrderIntents: next });
    setSecure("cb_pending_order_intents", JSON.stringify(next)).catch(() => {});
  },
  removeOrderIntent: (idempotencyKey) => {
    const next = get().pendingOrderIntents.filter((intent) => intent.idempotencyKey !== idempotencyKey);
    set({ pendingOrderIntents: next });
    setSecure("cb_pending_order_intents", JSON.stringify(next)).catch(() => {});
  },
  setOnlineStatus: (isOnline) =>
    set((prev) => ({
      isOnline,
      connectivityMode: isOnline
        ? prev.connectivityMode === "LOCAL_NETWORK_ONLY"
          ? "LOCAL_NETWORK_ONLY"
          : "ONLINE"
        : "COMPLETELY_OFFLINE",
      lastOnlineAt: isOnline ? new Date().toISOString() : prev.lastOnlineAt,
    })),
  setConnectivityMode: (connectivityMode) =>
    set((prev) => ({
      connectivityMode,
      isOnline: connectivityMode !== "COMPLETELY_OFFLINE",
      lastOnlineAt: connectivityMode !== "COMPLETELY_OFFLINE" ? new Date().toISOString() : prev.lastOnlineAt,
    })),
  markSyncedNow: () => set({ lastSyncAt: new Date().toISOString() }),
}));

async function revalidateStoredSession(access: string, refresh: string | null): Promise<void> {
  const isCurrentSession = () => {
    const state = useMobileStore.getState();
    return state.accessToken === access && state.refreshToken === refresh;
  };

  try {
    const response = await axios.get(`${API_URL}/auth/me`, {
      headers: { Authorization: `Bearer ${access}` },
      timeout: 6000,
    });
    if (!isCurrentSession()) return;
    useMobileStore.setState({ user: response.data, isOnline: true });
    await setSecure("cb_user", JSON.stringify(response.data));
    return;
  } catch (error) {
    const status = axios.isAxiosError(error) ? error.response?.status : undefined;
    if (!axios.isAxiosError(error) || !error.response) {
      useMobileStore.getState().setOnlineStatus(false);
      return;
    }
    if (status !== 401) return;
  }

  if (!refresh) {
    if (isCurrentSession()) await useMobileStore.getState().logout(true);
    return;
  }

  try {
    const response = await axios.post(
      `${API_URL}/auth/refresh`,
      { refresh_token: refresh },
      { timeout: 6000 }
    );
    if (!isCurrentSession()) return;
    await useMobileStore.getState().setAuth(
      response.data.access_token,
      response.data.refresh_token,
      response.data.user
    );
    useMobileStore.getState().setOnlineStatus(true);
  } catch (error) {
    const status = axios.isAxiosError(error) ? error.response?.status : undefined;
    if ([400, 401, 403].includes(status ?? 0)) {
      if (isCurrentSession()) await useMobileStore.getState().logout(true);
    } else if (!axios.isAxiosError(error) || !error.response) {
      useMobileStore.getState().setOnlineStatus(false);
    }
  }
}
