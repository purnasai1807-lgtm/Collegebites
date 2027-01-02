import React, { Suspense, lazy, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Html5Qrcode, Html5QrcodeSupportedFormats } from "html5-qrcode";
import { QRCodeSVG } from "qrcode.react";
import { AlertTriangle, Camera, CheckCircle2, Clock, Printer, QrCode, Search, Star, Trash2, Volume2, VolumeX, XCircle } from "lucide-react";
import { api, getApiError } from "../../api/client";
import { shortToken } from "../../utils/token";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import { useOfflineStore } from "../../store/useOfflineStore";
import { executeOrQueueSafeMutation, fetchWithOfflineCache } from "../../utils/offlineSync";
import type { Canteen, FoodItem, Order } from "../../types";
import { playOrderAlertChime, showBrowserNotification } from "../../utils/notifications";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { Badge, Button, Card, Input, InputPromptModal, Modal, Select, useToast } from "../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../components/ui/RealtimeStatusBadge";

const ProductionManagementTab = lazy(() =>
  import("./components/ProductionManagementTab").then((m) => ({ default: m.ProductionManagementTab }))
);
const KitchenPrinterDashboardTab = lazy(() =>
  import("./components/KitchenPrinterDashboardTab").then((m) => ({ default: m.KitchenPrinterDashboardTab }))
);

function formatClockSeconds(totalSecs: number): string {
  const safe = Math.max(0, Math.floor(totalSecs));
  const m = Math.floor(safe / 60);
  const s = safe % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export const KitchenDisplayPage: React.FC = () => {
  const qc = useQueryClient();
  const { pushToast } = useToast();
  const { user, accessToken, selectedCanteenId } = useAppStore();
  const isCollegeWide = Boolean(user?.roles?.some((r) => r === "super_admin" || r === "college_admin"));

  const { data: canteens = [] } = useQuery<Canteen[]>({
    queryKey: ["canteens"],
    staleTime: 60_000,
    queryFn: () => fetchWithOfflineCache("canteens", async () => (await api.get("/canteens")).data),
  });

  const [canteenId, setCanteenId] = useState<string>(isCollegeWide ? "" : user?.assigned_canteen_id || selectedCanteenId || "");
  const activeCanteenId =
    !isCollegeWide && user?.assigned_canteen_id ? user.assigned_canteen_id : canteenId || canteens[0]?.id || "";
  const unifiedFeedCanteenId = isCollegeWide ? canteenId : activeCanteenId;
  const [kitchenId, setKitchenId] = useState("");
  const [stationId, setStationId] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [delayedOnly, setDelayedOnly] = useState(false);
  const [includeStale, setIncludeStale] = useState(false);
  const [kdsView, setKdsView] = useState<"orders" | "grouped" | "production" | "printer_recovery">("orders");
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [qrScanInput, setQrScanInput] = useState("");
  const [qrScanBusy, setQrScanBusy] = useState(false);
  const [qrCameraActive, setQrCameraActive] = useState(false);
  const [lastQrResult, setLastQrResult] = useState<{
    valid: boolean;
    result_code: string;
    message: string;
  } | null>(null);
  const qrInputRef = useRef<HTMLInputElement | null>(null);
  const qrCameraRef = useRef<Html5Qrcode | null>(null);
  const qrCameraDecodeLockRef = useRef<boolean>(false);
  const [clockOffsetMs, setClockOffsetMs] = useState(0);
  const [delayModalOrder, setDelayModalOrder] = useState<Order | null>(null);
  const [delayMins, setDelayMins] = useState(10);
  const [delayReason, setDelayReason] = useState("High kitchen load");
  const [assignOrderTarget, setAssignOrderTarget] = useState<Order | null>(null);
  const [assignStationId, setAssignStationId] = useState("");
  const [assignStaffId, setAssignStaffId] = useState("");
  const [rejectOrderTarget, setRejectOrderTarget] = useState<Order | null>(null);
  const [busy, setBusy] = useState(false);
  const [showAvailabilityModal, setShowAvailabilityModal] = useState(false);
  const [availModalTab, setAvailModalTab] = useState<"dishes" | "ingredients">("dishes");
  const [showWasteModal, setShowWasteModal] = useState(false);
  const [kdsWasteMode, setKdsWasteMode] = useState<"prep" | "food_waste" | "ingredient_waste">("prep");
  const [kdsFoodId, setKdsFoodId] = useState("");
  const [kdsInvId, setKdsInvId] = useState("");
  const [kdsPrepSession, setKdsPrepSession] = useState("all_day");
  const [kdsWasteQty, setKdsWasteQty] = useState("10");
  const [kdsWasteReason, setKdsWasteReason] = useState("Unsold end of session");
  const [kdsStaffId, setKdsStaffId] = useState("");
  const [nowMs, setNowMs] = useState(() => Date.now());

  const prevPlacedIds = useRef<Set<string>>(new Set());
  const initialLoadedRef = useRef(false);

  useEffect(() => {
    const id = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      setNowMs(Date.now());
    }, 1000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    return () => {
      qrCameraRef.current?.stop().catch(() => {});
    };
  }, []);

  useEffect(() => {
    prevPlacedIds.current.clear();
    initialLoadedRef.current = false;
  }, [activeCanteenId]);

  const { data: canteenDetail } = useQuery<Canteen>({
    queryKey: ["kitchen-canteen-detail", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    staleTime: 60_000,
    queryFn: async () => (await api.get(`/canteens/${activeCanteenId}`)).data,
  });

  const { status: kdsSyncStatus, lastSyncedAt: kdsLastSyncedAt } = useRealtimeSync<{ orders?: Order[] }>({
    enabled: Boolean(accessToken),
    ssePath: unifiedFeedCanteenId
      ? `/realtime/staff/orders/stream?canteen_id=${unifiedFeedCanteenId}&for_kitchen=true`
      : `/realtime/staff/orders/stream?for_kitchen=true`,
    wsPath: activeCanteenId ? `/ws/kitchen/${activeCanteenId}` : null,
    queryKeys: [["kitchen-orders", unifiedFeedCanteenId || "all", kitchenId, stationId, includeStale], ["kitchen-stations", activeCanteenId]],
    onSnapshot: (snap) => {
      if (snap?.orders) {
        const seenIds = new Set<string>();
        const serviceWindowCutoffMs = Date.now() - 28 * 3600 * 1000;
        const activeOnly = snap.orders.filter((o) => {
          if (!o.id || seenIds.has(o.id)) return false;
          seenIds.add(o.id);
          if (o.payment_status !== "CONFIRMED") return false;
          if (!["PLACED", "ACCEPTED", "PREPARING", "READY"].includes(o.status)) return false;
          if (!includeStale && new Date(o.created_at).getTime() < serviceWindowCutoffMs) return false;
          if (kitchenId && o.kitchen_id !== kitchenId) return false;
          if (stationId && !o.items.some((it) => it.station_id === stationId)) return false;
          return true;
        });
        qc.setQueryData(["kitchen-orders", unifiedFeedCanteenId || "all", kitchenId, stationId, includeStale], activeOnly);
      } else {
        qc.invalidateQueries({ queryKey: ["kitchen-orders"] });
      }
    },
  });

  const { data: stations = [] } = useQuery<any[]>({
    queryKey: ["kitchen-stations", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    staleTime: 15_000,
    queryFn: async () => (await api.get(`/kitchen/canteens/${activeCanteenId}/stations`)).data,
    refetchInterval: kdsSyncStatus === "live" ? 45000 : 12000,
    refetchIntervalInBackground: false,
  });

  const { data: kitchenStaff = [] } = useQuery<any[]>({
    queryKey: ["kitchen-staff-list", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    staleTime: 60_000,
    queryFn: async () => (await api.get(`/kitchen/canteens/${activeCanteenId}/staff`)).data,
  });

  const isOnline = useOfflineStore((s) => s.isOnline);
  const { data: orders = [], refetch } = useQuery<Order[]>({
    queryKey: ["kitchen-orders", unifiedFeedCanteenId || "all", kitchenId, stationId, includeStale],
    enabled: Boolean(accessToken),
    queryFn: () =>
      fetchWithOfflineCache(`kds:${unifiedFeedCanteenId || "all"}:${kitchenId}:${stationId}:${includeStale ? "stale" : "live"}`, async () => {
        const qs = new URLSearchParams();
        if (unifiedFeedCanteenId) qs.set("canteen_id", unifiedFeedCanteenId);
        if (kitchenId) qs.set("kitchen_id", kitchenId);
        if (stationId) qs.set("station_id", stationId);
        if (includeStale) qs.set("include_stale", "true");
        const q = qs.toString() ? `?${qs.toString()}` : "";
        const data: Order[] = (await api.get(`/kitchen/orders${q}`)).data;
        if (data[0]?.server_time) {
          setClockOffsetMs(new Date(data[0].server_time).getTime() - Date.now());
        }
        return data;
      }),
    refetchInterval: !isOnline ? false : kdsSyncStatus === "live" ? 30000 : 8000,
    refetchIntervalInBackground: false,
  });

  const { data: groupedBoardItems = [], isLoading: groupedBoardLoading, refetch: refetchGroupedBoard } = useQuery<any[]>({
    queryKey: ["kitchen-grouped-board", activeCanteenId, includeStale],
    enabled: Boolean(activeCanteenId && kdsView === "grouped"),
    queryFn: () =>
      fetchWithOfflineCache(`kds-grouped:${activeCanteenId}:${includeStale ? "stale" : "live"}`, async () =>
        (await api.get(`/kitchen/canteens/${activeCanteenId}/grouped-items${includeStale ? "?include_stale=true" : ""}`)).data
      ),
    refetchInterval: !isOnline ? false : kdsSyncStatus === "live" ? 20000 : 8000,
    refetchIntervalInBackground: false,
  });

  const { data: menuItems = [], refetch: refetchMenu } = useQuery<FoodItem[]>({
    queryKey: ["kitchen-menu", activeCanteenId],
    enabled: Boolean(activeCanteenId && showAvailabilityModal),
    refetchInterval: showAvailabilityModal ? 15000 : false,
    refetchIntervalInBackground: false,
    queryFn: async () => (await api.get(`/menus/canteens/${activeCanteenId}/items?include_inactive=false`)).data,
  });

  const { data: ingredients = [], refetch: refetchIngredients } = useQuery<any[]>({
    queryKey: ["kitchen-ingredients", activeCanteenId],
    enabled: Boolean(activeCanteenId && showAvailabilityModal),
    queryFn: async () => (await api.get(`/kitchen/canteens/${activeCanteenId}/ingredients`)).data,
  });

  // Sound + visual alert on new PLACED orders (works even when queue goes 0 -> 1)
  useEffect(() => {
    const placedOrders = orders.filter((o) => o.status === "PLACED");
    const placedIds = new Set(placedOrders.map((o) => o.id));
    if (!initialLoadedRef.current) {
      prevPlacedIds.current = placedIds;
      initialLoadedRef.current = true;
      return;
    }
    const newArrivals = placedOrders.filter((o) => !prevPlacedIds.current.has(o.id));
    if (newArrivals.length > 0) {
      if (soundEnabled) playOrderAlertChime(true);
      const first = newArrivals[0];
      pushToast(
        `New kitchen order ${first.pickup_token_code || first.order_number} (${first.items.length} items)`,
        "info"
      );
      void showBrowserNotification(
        `New Kitchen Order • ${first.pickup_token_code || first.order_number}`,
        `${first.items.map((i) => `${i.quantity}x ${i.item_name}`).join(", ")}`,
        "/kitchen"
      );
    }
    prevPlacedIds.current = placedIds;
  }, [orders, soundEnabled, pushToast]);

  // Real-time stream + WS handled by useRealtimeSync above

  const submitKitchenQrScan = async (rawPayload: string) => {
    const trimmed = rawPayload.trim();
    if (!trimmed || qrScanBusy) return;
    setQrScanBusy(true);
    try {
      const outcome = await executeOrQueueSafeMutation({
        method: "POST",
        url: "/kitchen/qr/scan-ready",
        data: { qr_payload: trimmed },
        category: "kitchen_status",
        label: "Mark Order READY via Kitchen QR",
        invalidateKeys: [["kitchen-orders"], ["operational-token-board"]],
      });
      if (outcome.queued) {
        setLastQrResult({
          valid: true,
          result_code: "QUEUED_OFFLINE",
          message: "Offline mode: Kitchen QR READY scan queued safely and will sync automatically when network returns.",
        });
        pushToast("Kitchen QR READY scan queued for automatic sync on reconnect", "info");
        return;
      }
      const data = outcome.data;
      setLastQrResult({ valid: Boolean(data.valid), result_code: data.result_code, message: data.message });
      if (data.valid) {
        if (soundEnabled) playOrderAlertChime(false);
        pushToast(data.message || "Order marked READY!", "success");
        await refetch();
        qc.invalidateQueries({ queryKey: ["operational-token-board"] });
      } else {
        pushToast(data.message || "Kitchen QR scan rejected", data.already_ready ? "info" : "error");
      }
    } catch (err) {
      const msg = getApiError(err, "Kitchen QR validation failed");
      setLastQrResult({ valid: false, result_code: "ERROR", message: msg });
      pushToast(msg, "error");
    } finally {
      setQrScanBusy(false);
      setQrScanInput("");
      setTimeout(() => qrInputRef.current?.focus(), 60);
    }
  };

  const stopKitchenCamera = async () => {
    const inst = qrCameraRef.current;
    qrCameraRef.current = null;
    if (inst) {
      try {
        if (inst.isScanning) {
          await inst.stop();
        }
      } catch {
        // ignore
      }
      try {
        inst.clear();
      } catch {
        // ignore
      }
    }
    qrCameraDecodeLockRef.current = false;
    setQrCameraActive(false);
  };

  const startKitchenCamera = async () => {
    await stopKitchenCamera();
    setQrCameraActive(true);
    qrCameraDecodeLockRef.current = false;
    await new Promise((resolve) => window.requestAnimationFrame(() => window.setTimeout(resolve, 40)));
    try {
      let cams: Array<{ id: string; label?: string }> = [];
      try {
        cams = await Html5Qrcode.getCameras();
      } catch {
        cams = [];
      }
      const html5Qr = new Html5Qrcode("cb-kitchen-qr-reader", {
        formatsToSupport: [Html5QrcodeSupportedFormats.QR_CODE],
        experimentalFeatures: { useBarCodeDetectorIfSupported: true },
        verbose: false,
      });
      qrCameraRef.current = html5Qr;
      const rearCam = cams.find((c) => /back|rear|environment/i.test(c.label || ""))?.id;
      const targets: Array<string | MediaTrackConstraints> = [];
      if (rearCam) targets.push(rearCam);
      targets.push({ facingMode: "environment" });
      if (cams[0]?.id && cams[0].id !== rearCam) targets.push(cams[0].id);
      targets.push({ facingMode: "user" });

      const cfg = {
        fps: 12,
        qrbox: (vw: number, vh: number) => {
          const edge = Math.max(130, Math.min(240, Math.floor(Math.min(vw || 220, vh || 220) * 0.78)));
          return { width: edge, height: edge };
        },
      };
      const onDecoded = (decodedText: string) => {
        if (qrCameraDecodeLockRef.current) return;
        const clean = (decodedText || "").trim();
        if (!clean) return;
        qrCameraDecodeLockRef.current = true;
        void stopKitchenCamera().then(() => {
          void submitKitchenQrScan(clean);
        });
      };

      let started = false;
      for (const target of targets) {
        try {
          await html5Qr.start(target, cfg, onDecoded, () => {});
          started = true;
          break;
        } catch {
          // try next camera constraint
        }
      }
      if (!started) throw new Error("No camera available");
    } catch {
      await stopKitchenCamera();
      pushToast("Camera unavailable or permission denied; use USB QR scanner or paste Kitchen QR.", "error");
    }
  };

  const submitDelay = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!delayModalOrder) return;
    try {
      const outcome = await executeOrQueueSafeMutation({
        method: "POST",
        url: `/kitchen/orders/${delayModalOrder.id}/report-delay`,
        data: {
          additional_minutes: delayMins,
          reason: delayReason,
        },
        category: "kitchen_status",
        label: `Report +${delayMins}m delay for ${delayModalOrder.pickup_token_code || delayModalOrder.order_number}`,
        invalidateKeys: [["kitchen-orders"]],
      });
      pushToast(
        outcome.queued
          ? "Offline: Delay update queued safely for automatic sync"
          : "Delay reported and customer notified",
        "info"
      );
      setDelayModalOrder(null);
      if (!outcome.queued) refetch();
    } catch (err) {
      pushToast(getApiError(err), "error");
    }
  };

  const syncedNowMs = nowMs + clockOffsetMs;

  const overdueCount = useMemo(() => {
    return orders.filter((o) => {
      if (o.status === "READY") return false;
      if (o.is_delayed) return true;
      const deadlineIso = o.prep_deadline_at || o.estimated_pickup_at;
      if (deadlineIso) return syncedNowMs >= new Date(deadlineIso).getTime();
      const elapsedSecs = (syncedNowMs - new Date(o.confirmed_at || o.created_at).getTime()) / 1000;
      return elapsedSecs > 30 * 60;
    }).length;
  }, [orders, syncedNowMs]);

  const delayedCount = orders.filter((o) => o.is_delayed || o.delayed_minutes > 0).length;

  const filteredOrders = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const seen = new Set<string>();
    return [...orders]
      .filter((o) => {
        if (!o.id || seen.has(o.id)) return false;
        seen.add(o.id);
        return true;
      })
      .sort((a, b) => {
        const delayDiff = Number(Boolean(b.is_delayed)) - Number(Boolean(a.is_delayed));
        if (delayDiff !== 0) return delayDiff;
        const prioDiff = Number(Boolean(b.is_priority)) - Number(Boolean(a.is_priority));
        if (prioDiff !== 0) return prioDiff;
        return new Date(a.paid_at || a.confirmed_at || a.created_at).getTime() - new Date(b.paid_at || b.confirmed_at || b.created_at).getTime();
      })
      .filter((o) => {
        if (delayedOnly) {
          const deadlineIso = o.prep_deadline_at || o.estimated_pickup_at;
          const pastDeadline = deadlineIso ? syncedNowMs >= new Date(deadlineIso).getTime() : false;
          if (!o.is_delayed && o.delayed_minutes === 0 && !pastDeadline) return false;
        }
        if (!q) return true;
        return (
          (o.pickup_token_code || "").toLowerCase().includes(q) ||
          o.order_number.toLowerCase().includes(q) ||
          (o.counter_name || "").toLowerCase().includes(q) ||
          o.items.some((i) => i.item_name.toLowerCase().includes(q))
        );
      });
  }, [orders, delayedOnly, searchQuery, syncedNowMs]);

  const kitchenQueueOrders = useMemo(
    () => filteredOrders.filter((o) => ["PLACED", "ACCEPTED", "PREPARING"].includes(o.status)),
    [filteredOrders]
  );
  const readyOrders = useMemo(() => filteredOrders.filter((o) => o.status === "READY"), [filteredOrders]);

  const cycleItemPrepStatus = async (itemId: string, current?: string) => {
    const next = current === "PENDING" || !current ? "PREPARING" : current === "PREPARING" ? "READY" : "PENDING";
    try {
      const outcome = await executeOrQueueSafeMutation({
        method: "POST",
        url: `/kitchen/order-items/${itemId}/prep-status`,
        data: { prep_status: next },
        category: "kitchen_status",
        label: `Set item prep status → ${next}`,
        invalidateKeys: [["kitchen-orders"]],
      });
      if (outcome.queued) {
        pushToast(`Offline: Item status (${next}) queued for automatic sync`, "info");
      } else {
        refetch();
      }
    } catch (err) {
      pushToast(getApiError(err), "error");
    }
  };

  return (
    <div className="mx-auto max-w-[1440px] px-4 py-5 space-y-4">
      <div className="cb-ops-bar">
        <div className="flex items-center gap-3 min-w-0">
          <BrandLogo size="md" variant="dark" />
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-lg sm:text-xl font-extrabold tracking-tight">Kitchen Display System (KDS)</h1>
              <RealtimeStatusBadge status={kdsSyncStatus} lastSyncedAt={kdsLastSyncedAt} darkSurface />
              {overdueCount > 0 && (
                <Badge tone="red">
                  <AlertTriangle className="h-3 w-3" />
                  {overdueCount} Overdue
                </Badge>
              )}
            </div>
            <p className="text-xs text-[#fdedce]/80">
              {orders.length} active orders • {delayedCount} marked delayed
            </p>
          </div>
        </div>
        <div className="cb-ops-controls">
          <Button size="sm" variant="outline" onClick={() => setShowAvailabilityModal(true)}>
            <AlertTriangle className="h-3.5 w-3.5 text-amber-600" /> Availability
          </Button>
          <Button size="sm" variant="outline" onClick={() => setShowWasteModal(true)}>
            <Trash2 className="h-3.5 w-3.5 text-red-500" /> Prep &amp; Waste
          </Button>
          <Button
            size="sm"
            variant={soundEnabled ? "primary" : "outline"}
            onClick={() => {
              setSoundEnabled(!soundEnabled);
              if (!soundEnabled) playOrderAlertChime();
            }}
          >
            {soundEnabled ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
            {soundEnabled ? "Sound ON" : "Muted"}
          </Button>
        </div>
      </div>

      {/* Unified Filter & View Bar */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-3 shadow-sm space-y-2.5">
        <div className="cb-tab-rail pb-0">
          <Button size="sm" variant={kdsView === "orders" ? "secondary" : "ghost"} onClick={() => setKdsView("orders")}>
            Live Order Board ({orders.length})
          </Button>
          <Button size="sm" variant={kdsView === "grouped" ? "secondary" : "ghost"} onClick={() => setKdsView("grouped")}>
            Item-Grouped KDS View
          </Button>
          <Button size="sm" variant={kdsView === "production" ? "secondary" : "ghost"} onClick={() => setKdsView("production")}>
            Production Planning, Recipes &amp; Batches
          </Button>
          <Button size="sm" variant={kdsView === "printer_recovery" ? "secondary" : "ghost"} onClick={() => setKdsView("printer_recovery")}>
            <Printer className="h-3.5 w-3.5" /> Auto Printer &amp; Recovery
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2.5">
          <div className="relative flex-1 min-w-[160px] max-w-xs">
            <Search className="absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
            <Input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search Token / Order..."
              className="h-8 pl-8 py-0 text-xs rounded-lg"
            />
          </div>
          <Select
            value={unifiedFeedCanteenId}
            disabled={!isCollegeWide && Boolean(user?.assigned_canteen_id)}
            onChange={(e) => {
              setCanteenId(e.target.value);
              setKitchenId("");
              setStationId("");
            }}
            className="h-8 w-44 py-0 text-xs rounded-lg"
          >
            {isCollegeWide && <option value="">All Cafeteria Orders</option>}
            {canteens.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          {stations.length > 0 && (
            <Select
              value={stationId}
              onChange={(e) => setStationId(e.target.value)}
              className="h-8 w-40 py-0 text-xs rounded-lg"
            >
              <option value="">All Stations</option>
              {stations.map((s: any) => (
                <option key={s.id} value={s.id}>
                  {s.name} ({s.pending_units} items)
                </option>
              ))}
            </Select>
          )}
          {canteenDetail?.kitchens && canteenDetail.kitchens.length > 0 && (
            <Select
              value={kitchenId}
              onChange={(e) => setKitchenId(e.target.value)}
              className="h-8 w-36 py-0 text-xs rounded-lg"
            >
              <option value="">All Kitchens</option>
              {canteenDetail.kitchens.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.name}
                </option>
              ))}
            </Select>
          )}
          <Button
            size="sm"
            variant={delayedOnly ? "danger" : "outline"}
            onClick={() => setDelayedOnly((v) => !v)}
          >
            Delayed/SLA ({delayedCount + overdueCount})
          </Button>
          <Button
            size="sm"
            variant={includeStale ? "secondary" : "outline"}
            onClick={() => setIncludeStale((v) => !v)}
            title="Show uncollected active tickets from previous days"
          >
            {includeStale ? "Showing Prior-Day" : "Prior-Day Tickets"}
          </Button>
        </div>
      </div>

      {kdsView === "printer_recovery" ? (
        <Suspense fallback={<Card className="p-6 text-center text-xs text-slate-500">Loading kitchen printer dashboard...</Card>}>
          <KitchenPrinterDashboardTab activeCanteenId={activeCanteenId} />
        </Suspense>
      ) : kdsView === "production" ? (
        <Suspense fallback={<Card className="p-6 text-center text-xs text-slate-500">Loading production management...</Card>}>
          <ProductionManagementTab activeCanteenId={activeCanteenId} />
        </Suspense>
      ) : kdsView === "grouped" ? (
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="font-extrabold text-sm text-slate-900">Live Item-Grouped Kitchen Preparation View</h2>
            <Button size="sm" variant="outline" onClick={() => refetchGroupedBoard()}>Refresh</Button>
          </div>
          {groupedBoardLoading ? (
            <div className="text-xs text-slate-500 py-8 text-center">Loading consolidated kitchen items...</div>
          ) : groupedBoardItems.length === 0 ? (
            <div className="text-xs text-slate-500 py-8 text-center">No active orders pending preparation.</div>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {groupedBoardItems.map((g, idx) => (
                <Card key={idx} className="p-4 space-y-2 border-slate-200">
                  <div className="flex items-center justify-between gap-2">
                    <div className="font-extrabold text-sm text-slate-900">
                      {g.item_name} {g.variant_name ? `(${g.variant_name})` : ""}
                    </div>
                    <Badge tone="red">×{g.total_quantity}</Badge>
                  </div>
                  <div className="flex flex-wrap gap-1.5 text-xs">
                    <Badge tone="amber">Pending: {g.pending_quantity}</Badge>
                    <Badge tone="blue">Preparing: {g.preparing_quantity}</Badge>
                    <Badge tone="green">Ready: {g.ready_quantity}</Badge>
                  </div>
                  <div className="text-[11px] text-slate-600">
                    Active Orders: {(g.orders || []).map((o: any) => `${o.order_number} (×${o.quantity})`).join(", ")}
                  </div>
                </Card>
              ))}
            </div>
          )}
        </Card>
      ) : (
      <div className="space-y-4">
        {/* Phase 4: USB HID + Camera Kitchen QR Scanner Bar (Confirms READY without manual Accept/Start Prep) */}
        <Card className="p-4 border-[#76010d]/25 bg-white">
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex items-center gap-2.5">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#380106] text-[#fdedce] shrink-0">
                <QrCode className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-sm font-extrabold text-slate-900">Scan Kitchen QR to Confirm READY</h2>
                <p className="text-xs text-slate-500">
                  Paid orders enter the kitchen queue automatically. After preparation, scan the Kitchen QR (USB scanner or camera) to mark READY.
                </p>
              </div>
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void submitKitchenQrScan(qrScanInput);
              }}
              className="flex flex-wrap items-center gap-2 lg:min-w-[440px]"
            >
              <Input
                ref={qrInputRef}
                value={qrScanInput}
                onChange={(e) => setQrScanInput(e.target.value)}
                placeholder="Scan Kitchen QR (CBK...) with USB scanner..."
                className="flex-1 min-w-[230px] font-mono text-xs"
                autoFocus
                disabled={qrScanBusy}
              />
              <Button type="submit" size="sm" variant="primary" disabled={qrScanBusy || !qrScanInput.trim()}>
                {qrScanBusy ? "Validating..." : "Confirm READY"}
              </Button>
              {!qrCameraActive ? (
                <Button type="button" size="sm" variant="outline" onClick={startKitchenCamera}>
                  <Camera className="h-4 w-4" /> Camera
                </Button>
              ) : (
                <Button type="button" size="sm" variant="danger" onClick={stopKitchenCamera}>
                  Stop Camera
                </Button>
              )}
            </form>
          </div>
          <div
            id="cb-kitchen-qr-reader"
            className={
              qrCameraActive
                ? "mt-3 min-h-[220px] max-w-xs overflow-hidden rounded-xl border-2 border-[#76010d] bg-slate-950"
                : "hidden"
            }
          />
          {lastQrResult && (
            <div
              className={`mt-3 flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-semibold ${
                lastQrResult.valid
                  ? "border-emerald-300 bg-emerald-50 text-emerald-900"
                  : lastQrResult.result_code === "ALREADY_READY"
                  ? "border-amber-300 bg-amber-50 text-amber-900"
                  : "border-red-300 bg-red-50 text-red-900"
              }`}
            >
              {lastQrResult.valid ? (
                <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
              ) : (
                <XCircle className="h-4 w-4 text-red-600 shrink-0" />
              )}
              <span>{lastQrResult.message}</span>
            </div>
          )}
        </Card>

        <div className="grid gap-4 lg:grid-cols-3">
          {/* Unified Automated Kitchen Queue (2/3 width) */}
          <div className="lg:col-span-2 rounded-2xl border border-slate-200 bg-slate-100/70 p-3 space-y-3 min-h-[420px]">
            <div className="flex items-center justify-between px-1">
              <h2 className="font-extrabold text-sm text-slate-900">
                Active Kitchen Preparation Queue (Paid Orders)
              </h2>
              <Badge tone="amber">{kitchenQueueOrders.length}</Badge>
            </div>
            {kitchenQueueOrders.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white/70 py-14 text-center text-xs text-slate-500">
                No paid orders waiting in kitchen preparation queue.
              </div>
            ) : (
              <div className="grid gap-3 md:grid-cols-2">
                {kitchenQueueOrders.map((o) => {
                  const startIso = o.paid_at || o.confirmed_at || o.created_at;
                  const elapsedSecs = Math.max(0, (syncedNowMs - new Date(startIso).getTime()) / 1000);
                  const deadlineMs = o.prep_deadline_at
                    ? new Date(o.prep_deadline_at).getTime()
                    : new Date(startIso).getTime() + 30 * 60 * 1000;
                  const remainingSecs = Math.max(0, Math.floor((deadlineMs - syncedNowMs) / 1000));
                  const isDelayedOrder = Boolean(o.is_delayed) || remainingSecs <= 0;
                  return (
                    <Card
                      key={o.id}
                      className={`p-4 space-y-3 ${
                        isDelayedOrder
                          ? "border-red-500 ring-2 ring-red-500/30 bg-red-50/40"
                          : o.is_priority
                          ? "border-amber-500 ring-2 ring-amber-400/30 bg-amber-50/30"
                          : "border-slate-200 bg-white"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-3xl font-black tracking-tight text-slate-900 font-mono">
                              {shortToken(o.pickup_token_code) || o.order_number}
                            </span>
                            {isDelayedOrder ? (
                              <Badge tone="red">DELAYED</Badge>
                            ) : (
                              <Badge tone="amber">QUEUED</Badge>
                            )}
                            {o.is_priority && (
                              <Badge tone="red">
                                <Star className="h-3 w-3 inline fill-current mr-0.5" /> RUSH
                              </Badge>
                            )}
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] font-bold text-[#76010d]">
                            <span className="rounded bg-[#fdedce] px-2 py-0.5 text-[#380106]">
                              {o.counter_name || "Assigned Counter"}
                            </span>
                            <span className="text-slate-500 font-medium">{o.order_number}</span>
                          </div>
                          <div className="mt-0.5 text-[11px] text-slate-500">
                            Paid: {new Date(startIso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
                          </div>
                        </div>
                        <div className="text-right space-y-1 shrink-0">
                          <Badge tone={isDelayedOrder ? "red" : remainingSecs <= 300 ? "amber" : "slate"}>
                            <Clock className="h-3 w-3" /> {isDelayedOrder ? "00:00" : formatClockSeconds(remainingSecs)} left
                          </Badge>
                          <div className="text-[10px] font-semibold text-slate-500">
                            Elapsed: {formatClockSeconds(elapsedSecs)}
                          </div>
                          <div>
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  const outcome = await executeOrQueueSafeMutation({
                                    method: "POST",
                                    url: `/kitchen/orders/${o.id}/priority`,
                                    data: { is_priority: !o.is_priority },
                                    category: "kitchen_status",
                                    label: `${!o.is_priority ? "Prioritize" : "Unprioritize"} ${o.pickup_token_code || o.order_number}`,
                                    invalidateKeys: [["kitchen-orders"]],
                                  });
                                  if (outcome.queued) {
                                    pushToast("Offline: Priority update queued for sync", "info");
                                  } else {
                                    refetch();
                                  }
                                } catch (err) {
                                  pushToast(getApiError(err), "error");
                                }
                              }}
                              className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-bold ${
                                o.is_priority ? "bg-red-100 text-red-700" : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                              }`}
                            >
                              <Star className={`h-2.5 w-2.5 ${o.is_priority ? "fill-current" : ""}`} />
                              {o.is_priority ? "Priority" : "Bump"}
                            </button>
                          </div>
                        </div>
                      </div>

                      <div className="flex items-start justify-between gap-3 border-y border-slate-100 py-2.5">
                        <div className="space-y-1.5 text-xs flex-1">
                          {o.items.map((it) => {
                            const prepState = it.prep_status || "PENDING";
                            return (
                              <div key={it.id} className="space-y-0.5">
                                <div className="flex items-start justify-between gap-2">
                                  <div className="font-bold text-slate-900">
                                    {it.quantity}× {it.item_name} {it.variant_name ? `(${it.variant_name})` : ""}
                                  </div>
                                  <button
                                    type="button"
                                    onClick={() => cycleItemPrepStatus(it.id, prepState)}
                                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold shrink-0 ${
                                      prepState === "READY"
                                        ? "bg-emerald-100 text-emerald-800"
                                        : prepState === "PREPARING"
                                        ? "bg-amber-100 text-amber-800"
                                        : "bg-slate-100 text-slate-600 hover:bg-slate-200"
                                    }`}
                                    title="Click to toggle item prep state"
                                  >
                                    {prepState}
                                  </button>
                                </div>
                                {it.customizations.map((c) => (
                                  <div key={c.id} className="pl-3 text-slate-600">
                                    • {c.option_name}: {c.option_value}
                                  </div>
                                ))}
                                {it.special_instructions && (
                                  <div className="pl-3 font-semibold text-[#76010d]">Note: {it.special_instructions}</div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                        {o.kitchen_qr_payload && (
                          <div className="flex flex-col items-center rounded-xl border border-slate-200 bg-white p-2 shrink-0">
                            <QRCodeSVG value={o.kitchen_qr_payload} size={92} level="M" includeMargin={true} />
                            <span className="mt-1 text-[9px] font-extrabold uppercase tracking-wide text-[#76010d]">
                              Kitchen QR
                            </span>
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="text-[11px] font-semibold text-slate-500">
                          Scan Kitchen QR to mark READY
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                          <Button size="sm" variant="outline" onClick={() => setDelayModalOrder(o)}>
                            Note Delay
                          </Button>
                          <Button
                            size="sm"
                            variant="ghost"
                            title="Download KOT ESC/POS Thermal Ticket"
                            onClick={async () => {
                              try {
                                const stParam = stationId ? `&station_id=${stationId}` : "";
                                const res = await api.get(`/printing/kitchen-ticket/${o.order_number}/escpos?width=80mm${stParam}`);
                                pushToast(`KOT prepared (${res.data.item_count} items, ${res.data.byte_length} bytes)`, "success");
                              } catch (err) {
                                pushToast(getApiError(err, "KOT export failed"), "error");
                              }
                            }}
                          >
                            <Printer className="h-3.5 w-3.5" /> KOT
                          </Button>
                          {o.status === "PLACED" && (
                            <Button size="sm" variant="danger" onClick={() => setRejectOrderTarget(o)}>
                              Cancel
                            </Button>
                          )}
                        </div>
                      </div>
                    </Card>
                  );
                })}
              </div>
            )}
          </div>

          {/* Ready for Pickup Column (1/3 width) */}
          <div className="rounded-2xl border border-emerald-200 bg-emerald-50/40 p-3 space-y-3 min-h-[420px]">
            <div className="flex items-center justify-between px-1">
              <h2 className="font-extrabold text-sm text-emerald-900">Ready for Pickup</h2>
              <Badge tone="green">{readyOrders.length}</Badge>
            </div>
            {readyOrders.length === 0 ? (
              <div className="rounded-xl border border-dashed border-emerald-200 bg-white/70 py-14 text-center text-xs text-slate-500">
                No READY orders awaiting pickup scan.
              </div>
            ) : (
              readyOrders.map((o) => {
                const readyIso = o.ready_at || o.confirmed_at || o.created_at;
                const waitingPickupSecs = Math.max(0, (syncedNowMs - new Date(readyIso).getTime()) / 1000);
                return (
                  <Card key={o.id} className="p-3.5 space-y-2 border-emerald-300 bg-white">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-1.5">
                          <span className="text-2xl font-black font-mono text-slate-900">
                            {shortToken(o.pickup_token_code) || o.order_number}
                          </span>
                          <Badge tone="green">READY</Badge>
                        </div>
                        <div className="text-[11px] font-bold text-[#76010d]">
                          {o.counter_name} • {o.order_number}
                        </div>
                      </div>
                      <Badge tone="slate">
                        <Clock className="h-3 w-3" /> {formatClockSeconds(waitingPickupSecs)}
                      </Badge>
                    </div>
                    <div className="text-xs text-slate-700 space-y-0.5">
                      {o.items.map((it) => (
                        <div key={it.id} className="font-semibold">
                          {it.quantity}× {it.item_name} {it.variant_name ? `(${it.variant_name})` : ""}
                        </div>
                      ))}
                    </div>
                  </Card>
                );
              })
            )}
          </div>
        </div>
      </div>
      )}

      {/* Report Delay Modal */}
      <Modal
        open={Boolean(delayModalOrder)}
        onClose={() => setDelayModalOrder(null)}
        title={`Report Delay • ${shortToken(delayModalOrder?.pickup_token_code)}`}
      >
        <form onSubmit={submitDelay} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-bold text-slate-700">Additional Minutes</label>
            <Input type="number" min={1} max={120} value={delayMins} onChange={(e) => setDelayMins(Number(e.target.value))} />
          </div>
          <div>
            <label className="mb-1 block text-xs font-bold text-slate-700">Reason</label>
            <Input value={delayReason} onChange={(e) => setDelayReason(e.target.value)} required />
          </div>
          <Button type="submit" variant="primary" className="w-full">
            Update ETA & Notify Customer
          </Button>
        </form>
      </Modal>

      {/* Assign Station / Chef Modal */}
      <Modal
        open={Boolean(assignOrderTarget)}
        onClose={() => setAssignOrderTarget(null)}
        title={`Assign Station / Chef • ${shortToken(assignOrderTarget?.pickup_token_code)}`}
      >
        {assignOrderTarget && (
          <div className="space-y-4 text-xs">
            {stations.length > 0 && (
              <div>
                <label className="mb-1 block font-bold text-slate-700">Kitchen Station</label>
                <Select value={assignStationId} onChange={(e) => setAssignStationId(e.target.value)}>
                  <option value="">General / Unchanged</option>
                  {stations.map((s: any) => (
                    <option key={s.id} value={s.id}>
                      {s.name} ({s.pending_units} pending items)
                    </option>
                  ))}
                </Select>
              </div>
            )}
            {kitchenStaff.length > 0 && (
              <div>
                <label className="mb-1 block font-bold text-slate-700">Assign Chef / Staff</label>
                <Select value={assignStaffId} onChange={(e) => setAssignStaffId(e.target.value)}>
                  <option value="">Select staff member (optional)</option>
                  {kitchenStaff.map((st: any) => (
                    <option key={st.user_id} value={st.user_id}>
                      {st.full_name} ({st.designation})
                    </option>
                  ))}
                </Select>
              </div>
            )}
            <Button
              variant="primary"
              className="w-full"
              disabled={!assignStationId && !assignStaffId}
              onClick={async () => {
                try {
                  await api.post(`/kitchen/orders/${assignOrderTarget.id}/assign`, {
                    station_id: assignStationId || null,
                    staff_user_id: assignStaffId || null,
                    role_scope: "kitchen",
                  });
                  pushToast(`Assigned ${assignOrderTarget.pickup_token_code || assignOrderTarget.order_number}`, "success");
                  setAssignOrderTarget(null);
                  refetch();
                } catch (err) {
                  pushToast(getApiError(err), "error");
                }
              }}
            >
              Confirm Assignment
            </Button>
          </div>
        )}
      </Modal>

      {/* Unavailable Item & Ingredient Modal */}
      <Modal
        open={showAvailabilityModal}
        onClose={() => setShowAvailabilityModal(false)}
        title="Kitchen Availability & Ingredient Reporting"
      >
        <div className="space-y-3">
          <div className="flex gap-2">
            <Button
              size="sm"
              variant={availModalTab === "dishes" ? "primary" : "outline"}
              onClick={() => setAvailModalTab("dishes")}
            >
              Dishes ({menuItems.length})
            </Button>
            <Button
              size="sm"
              variant={availModalTab === "ingredients" ? "primary" : "outline"}
              onClick={() => setAvailModalTab("ingredients")}
            >
              Ingredients ({ingredients.length})
            </Button>
          </div>
          <div className="space-y-2 max-h-96 overflow-y-auto">
            {availModalTab === "dishes"
              ? menuItems.map((item) => (
                  <div key={item.id} className="flex items-center justify-between rounded-xl border border-slate-200 p-3 text-xs">
                    <div>
                      <div className="font-bold text-slate-900">{item.name}</div>
                      <div className="text-slate-500">₹{item.base_price}</div>
                    </div>
                    <Button
                      size="sm"
                      variant={item.is_available ? "success" : "danger"}
                      onClick={async () => {
                        try {
                          await api.post(`/kitchen/items/${item.id}/unavailable`, {
                            is_available: !item.is_available,
                            reason: "Toggled from Kitchen Display",
                          });
                          refetchMenu();
                        } catch (err) {
                          pushToast(getApiError(err), "error");
                        }
                      }}
                    >
                      {item.is_available ? "Available" : "Unavailable"}
                    </Button>
                  </div>
                ))
              : ingredients.map((ing) => (
                  <div
                    key={ing.inventory_item_id}
                    className="flex items-center justify-between rounded-xl border border-slate-200 p-3 text-xs"
                  >
                    <div>
                      <div className="font-bold text-slate-900">{ing.name}</div>
                      <div className="text-slate-500">
                        On hand: {ing.current_quantity} {ing.unit}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        variant={Number(ing.current_quantity) <= 0 || ing.is_available === false ? "danger" : "outline"}
                        disabled={Number(ing.current_quantity) <= 0 || ing.is_available === false}
                        onClick={async () => {
                          try {
                            await api.post(`/kitchen/ingredients/${ing.inventory_item_id}/unavailable`, {
                              reason: "Reported exhausted from Kitchen Display",
                            });
                            pushToast(`Reported ${ing.name} unavailable & notified Inventory Manager`, "info");
                            refetchIngredients();
                            refetchMenu();
                          } catch (err) {
                            pushToast(getApiError(err), "error");
                          }
                        }}
                      >
                        {Number(ing.current_quantity) <= 0 || ing.is_available === false ? "Reported Out" : "Report Out"}
                      </Button>
                      {ing.is_available === false && Number(ing.current_quantity) > 0 && (
                        <Button
                          size="sm"
                          variant="success"
                          onClick={async () => {
                            try {
                              await api.post(`/kitchen/ingredients/${ing.inventory_item_id}/restore`);
                              pushToast(`Restored ${ing.name}`, "success");
                              refetchIngredients();
                              refetchMenu();
                            } catch (err) {
                              pushToast(getApiError(err), "error");
                            }
                          }}
                        >
                          Restore
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
          </div>
        </div>
      </Modal>

      {/* Kitchen Food Prep & Waste Quick Modal */}
      <Modal
        open={showWasteModal}
        onClose={() => setShowWasteModal(false)}
        title="Kitchen Food Prep & Wastage Logging"
      >
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap gap-1.5">
            <Button
              size="sm"
              variant={kdsWasteMode === "prep" ? "primary" : "outline"}
              onClick={() => setKdsWasteMode("prep")}
            >
              Log Prepared Batch
            </Button>
            <Button
              size="sm"
              variant={kdsWasteMode === "food_waste" ? "danger" : "outline"}
              onClick={() => setKdsWasteMode("food_waste")}
            >
              Cooked Food Waste
            </Button>
            <Button
              size="sm"
              variant={kdsWasteMode === "ingredient_waste" ? "danger" : "outline"}
              onClick={() => setKdsWasteMode("ingredient_waste")}
            >
              Ingredient Waste
            </Button>
          </div>
          {kdsWasteMode === "ingredient_waste" ? (
            <Select value={kdsInvId || ingredients[0]?.inventory_item_id || ""} onChange={(e) => setKdsInvId(e.target.value)}>
              {ingredients.map((ing) => (
                <option key={ing.inventory_item_id} value={ing.inventory_item_id}>
                  {ing.name} ({ing.current_quantity} {ing.unit})
                </option>
              ))}
            </Select>
          ) : (
            <Select value={kdsFoodId || menuItems[0]?.id || ""} onChange={(e) => setKdsFoodId(e.target.value)}>
              {menuItems.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name}
                </option>
              ))}
            </Select>
          )}
          {kdsWasteMode === "prep" && (
            <Select value={kdsPrepSession} onChange={(e) => setKdsPrepSession(e.target.value)}>
              <option value="all_day">All Day Batch</option>
              <option value="breakfast">Breakfast</option>
              <option value="lunch">Lunch</option>
              <option value="evening">Evening</option>
              <option value="dinner">Dinner</option>
            </Select>
          )}
          <Input
            type="number"
            min="0.1"
            step={kdsWasteMode === "ingredient_waste" ? "0.01" : "1"}
            value={kdsWasteQty}
            onChange={(e) => setKdsWasteQty(e.target.value)}
            placeholder={kdsWasteMode === "ingredient_waste" ? "Quantity wasted" : "Portions"}
          />
          {kitchenStaff.length > 0 && (
            <Select value={kdsStaffId} onChange={(e) => setKdsStaffId(e.target.value)}>
              <option value="">Responsible Staff (Optional)</option>
              {kitchenStaff.map((st: any) => (
                <option key={st.user_id} value={st.user_id}>
                  {st.full_name} ({st.designation})
                </option>
              ))}
            </Select>
          )}
          {kdsWasteMode !== "prep" && (
            <Input
              value={kdsWasteReason}
              onChange={(e) => setKdsWasteReason(e.target.value)}
              placeholder="Waste reason (unsold, burnt, spilled, expired)"
            />
          )}
          <Button
            variant={kdsWasteMode === "prep" ? "primary" : "danger"}
            className="w-full"
            onClick={async () => {
              if (!activeCanteenId) return;
              try {
                if (kdsWasteMode === "prep") {
                  const targetFood = kdsFoodId || menuItems[0]?.id;
                  if (!targetFood) return;
                  await api.post("/inventory/food-prep", {
                    canteen_id: activeCanteenId,
                    food_item_id: targetFood,
                    meal_session: kdsPrepSession,
                    prepared_quantity: Math.max(0, Math.round(Number(kdsWasteQty || 0))),
                    responsible_staff_id: kdsStaffId || null,
                  });
                  pushToast("Prepared batch quantity logged", "success");
                } else if (kdsWasteMode === "food_waste") {
                  const targetFood = kdsFoodId || menuItems[0]?.id;
                  if (!targetFood) return;
                  await api.post("/inventory/wastage", {
                    canteen_id: activeCanteenId,
                    food_item_id: targetFood,
                    quantity: Math.max(1, Math.round(Number(kdsWasteQty || 1))),
                    reason: kdsWasteReason,
                    operation_type: "unsold",
                    responsible_staff_id: kdsStaffId || null,
                  });
                  pushToast("Cooked food wastage recorded", "success");
                } else {
                  const targetInv = kdsInvId || ingredients[0]?.inventory_item_id;
                  if (!targetInv) return;
                  await api.post("/inventory/wastage", {
                    inventory_item_id: targetInv,
                    quantity: Math.abs(Number(kdsWasteQty || 1)),
                    reason: kdsWasteReason,
                    operation_type: "wastage",
                    responsible_staff_id: kdsStaffId || null,
                  });
                  pushToast("Ingredient wastage recorded", "success");
                  refetchIngredients();
                  refetchMenu();
                }
                setShowWasteModal(false);
              } catch (err) {
                pushToast(getApiError(err), "error");
              }
            }}
          >
            Submit Kitchen Log
          </Button>
        </div>
      </Modal>

      <InputPromptModal
        open={Boolean(rejectOrderTarget)}
        title={`Reject Order • ${shortToken(rejectOrderTarget?.pickup_token_code) || rejectOrderTarget?.order_number || ""}`}
        label="Rejection Reason (payment records remain retained per college policy)"
        defaultValue="Ingredient unavailable"
        placeholder="Reason for rejecting order"
        submitLabel="Reject Order"
        busy={busy}
        onCancel={() => setRejectOrderTarget(null)}
        onSubmit={async (reason: string) => {
          if (!rejectOrderTarget) return;
          setBusy(true);
          try {
            await api.post(`/kitchen/orders/${rejectOrderTarget.id}/reject`, { reason });
            pushToast(`Order ${shortToken(rejectOrderTarget.pickup_token_code) || rejectOrderTarget.order_number} rejected`, "info");
            setRejectOrderTarget(null);
            refetch();
          } catch (err) {
            pushToast(getApiError(err), "error");
          } finally {
            setBusy(false);
          }
        }}
      />
    </div>
  );
};
