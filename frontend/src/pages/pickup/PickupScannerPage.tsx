import React, { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Html5Qrcode, Html5QrcodeSupportedFormats } from "html5-qrcode";
import {
  AlertTriangle,
  Camera,
  CameraOff,
  CheckCircle2,
  Clock,
  QrCode,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { api, getApiError } from "../../api/client";
import { shortToken } from "../../utils/token";
import { useRealtimeSync } from "../../hooks/useRealtimeSync";
import { useAppStore } from "../../store/useAppStore";
import { useOfflineStore } from "../../store/useOfflineStore";
import { fetchWithOfflineCache } from "../../utils/offlineSync";
import type { Canteen } from "../../types";
import { BrandLogo } from "../../components/branding/BrandLogo";
import { Badge, Button, Card, Input, Select, useToast } from "../../components/ui/Primitives";
import { RealtimeStatusBadge } from "../../components/ui/RealtimeStatusBadge";

interface CameraDeviceOption {
  id: string;
  label: string;
}

export function isLikelyOrderQrPayload(value: string): boolean {
  const trimmed = value.trim();
  const upper = trimmed.toUpperCase();
  return (
    upper.startsWith("CBQR.") ||
    upper.startsWith("CBK.") ||
    upper.includes("#TOKEN=") ||
    upper.includes("?TOKEN=") ||
    upper.includes("/PICKUP/VERIFY")
  );
}

export function formatVerificationHeadline(result: any): {
  badgeLabel: string;
  title: string;
  tone: "emerald" | "amber" | "red";
} {
  const status = String(result?.verification_status || "").toUpperCase();
  const code = String(result?.result_code || "").toUpperCase();
  if (result?.can_handover || status === "VALID" || code === "VALID_ORDER") {
    return { badgeLabel: "VALID", title: "Order Verified & Ready for Pickup", tone: "emerald" };
  }
  if (code === "COLLECTED" || code === "COMPLETED") {
    return { badgeLabel: "COLLECTED", title: "Handover Completed", tone: "emerald" };
  }
  if (status === "NOT_READY" || code === "ORDER_NOT_READY") {
    return { badgeLabel: "NOT_READY", title: "Order Still Being Prepared — Collection Blocked", tone: "amber" };
  }
  if (status === "EXPIRED" || code === "EXPIRED") {
    return { badgeLabel: "EXPIRED", title: "QR 30-Minute Validity Ended", tone: "amber" };
  }
  if (status === "WRONG_COUNTER" || code === "WRONG_COUNTER") {
    return { badgeLabel: "WRONG_COUNTER", title: "Assigned to Another Counter", tone: "amber" };
  }
  if (status === "WRONG_CANTEEN" || code === "WRONG_CANTEEN") {
    return { badgeLabel: "WRONG_CANTEEN", title: "Order Belongs to Another Canteen", tone: "red" };
  }
  if (status === "ALREADY_COLLECTED" || code === "ALREADY_COLLECTED") {
    return { badgeLabel: "ALREADY_COLLECTED", title: "Order Already Handed Over — Duplicate Blocked", tone: "red" };
  }
  if (status === "PAYMENT_FAILED" || code === "PAYMENT_FAILED" || code === "PAYMENT_NOT_CONFIRMED") {
    return { badgeLabel: "PAYMENT_FAILED", title: "Payment Not Verified — Reject Pickup", tone: "red" };
  }
  if (status === "ORDER_NOT_FOUND" || code === "ORDER_NOT_FOUND") {
    return { badgeLabel: "ORDER_NOT_FOUND", title: "No Matching Order Found", tone: "red" };
  }
  if (code === "WRONG_QR_TYPE") {
    return { badgeLabel: "INVALID", title: "Wrong QR Type (Kitchen QR Scanned)", tone: "red" };
  }
  return { badgeLabel: "INVALID", title: "Invalid or Revoked QR Code", tone: "red" };
}

export const PickupScannerPage: React.FC = () => {
  const { pushToast } = useToast();
  const qc = useQueryClient();
  const location = useLocation();
  const { user, selectedCanteenId } = useAppStore();
  const isOnline = useOfflineStore((s) => s.isOnline);
  const connectivityMode = useOfflineStore((s) => s.connectivityMode);

  const { data: canteens = [] } = useQuery<Canteen[]>({
    queryKey: ["canteens"],
    queryFn: () => fetchWithOfflineCache("canteens", async () => (await api.get("/canteens")).data),
  });

  const [canteenId, setCanteenId] = useState(user?.assigned_canteen_id || selectedCanteenId || "");
  const activeCanteenId = canteenId || canteens[0]?.id || "";
  const { data: canteenDetail } = useQuery<Canteen>({
    queryKey: ["canteen-detail", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    queryFn: () =>
      fetchWithOfflineCache(`canteen-detail:${activeCanteenId}`, async () =>
        (await api.get(`/canteens/${activeCanteenId}`)).data
      ),
  });

  const { status: boardSyncStatus, lastSyncedAt: boardSyncedAt } = useRealtimeSync({
    enabled: Boolean(activeCanteenId),
    ssePath: activeCanteenId ? `/realtime/board/stream?canteen_id=${activeCanteenId}` : null,
    wsPath: activeCanteenId ? `/ws/board/${activeCanteenId}` : null,
    queryKeys: [["pickup-scanner-board", activeCanteenId]],
    onSnapshot: (snap) => {
      qc.setQueryData(["pickup-scanner-board", activeCanteenId], snap);
    },
  });

  const { data: boardData, dataUpdatedAt: boardUpdatedAt, refetch: refetchBoard } = useQuery<{
    ready_for_pickup: { token_code: string; counter_name: string; order_status: string; ready_at?: string }[];
    now_preparing: { token_code: string; counter_name: string; order_status: string }[];
  }>({
    queryKey: ["pickup-scanner-board", activeCanteenId],
    enabled: Boolean(activeCanteenId),
    staleTime: 0,
    retry: false,
    refetchInterval: () =>
      !isOnline || (typeof navigator !== "undefined" && navigator.onLine === false)
        ? false
        : boardSyncStatus === "live"
        ? 15000
        : 2000,
    refetchIntervalInBackground: false,
    queryFn: () =>
      fetchWithOfflineCache(`pickup-board:${activeCanteenId}`, async () =>
        (await api.get(`/pickup/board/${activeCanteenId}`, { headers: { "Cache-Control": "no-cache", Pragma: "no-cache" } })).data
      ),
  });
  const effectiveBoardSyncedAt =
    boardUpdatedAt && (!boardSyncedAt || boardUpdatedAt > boardSyncedAt.getTime())
      ? new Date(boardUpdatedAt)
      : boardSyncedAt;

  const isManagerOrAdmin = Boolean(
    user?.roles?.some((r) => ["super_admin", "college_admin", "canteen_manager"].includes(r))
  );
  const lockedCounterId = !isManagerOrAdmin && user?.assigned_counter_id ? user.assigned_counter_id : "";
  const [counterId, setCounterId] = useState(lockedCounterId);
  const effectiveCounterId = lockedCounterId || counterId;
  const [manualInput, setManualInput] = useState("");
  const [verifyMode, setVerifyMode] = useState<"auto" | "qr" | "token" | "order" | "meal_plan">("auto");
  const [lastMethod, setLastMethod] = useState<"qr_scan" | "manual_token" | "order_number">("qr_scan");
  const [result, setResult] = useState<any>(null);
  const [mealPlanResult, setMealPlanResult] = useState<any>(null);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraStarting, setCameraStarting] = useState(false);
  const [cameraError, setCameraError] = useState<string | null>(null);
  const [cameraDevices, setCameraDevices] = useState<CameraDeviceOption[]>([]);
  const [selectedCameraId, setSelectedCameraId] = useState<string>("");
  const [extendMinutes, setExtendMinutes] = useState<number>(15);
  const [extendReason, setExtendReason] = useState<string>("Kitchen preparation delay — verified customer at counter");
  const [busy, setBusy] = useState(false);

  const scannerRef = useRef<Html5Qrcode | null>(null);
  const cameraDecodeLockRef = useRef<boolean>(false);
  const lastScanGuardRef = useRef<{ key: string; at: number }>({ key: "", at: 0 });
  const scannerInputRef = useRef<HTMLInputElement | null>(null);

  const runMealPlanEligibilityCheck = async (rawCode: string) => {
    setBusy(true);
    setResult(null);
    try {
      const res = await api.post("/meal-plans/verify-eligibility", {
        canteen_id: activeCanteenId,
        qr_payload: rawCode.trim(),
        redemption_code: rawCode.trim(),
        meals_to_deduct: 1,
      });
      setMealPlanResult(res.data);
    } catch (err) {
      setMealPlanResult(null);
      pushToast(getApiError(err, "Meal plan verification failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const confirmMealPlanRedemption = async () => {
    if (!mealPlanResult?.subscription) return;
    setBusy(true);
    try {
      const sub = mealPlanResult.subscription;
      const res = await api.post("/meal-plans/redeem", {
        canteen_id: activeCanteenId,
        subscription_id: sub.id,
        redemption_code: sub.redemption_code,
        meals_to_deduct: 1,
      });
      pushToast(`Meal redeemed! ${res.data.remaining_meals_after} meals remaining for ${sub.student_name}.`, "success");
      setMealPlanResult({
        ...mealPlanResult,
        redeemed: true,
        redemption_number: res.data.redemption_number,
        subscription: res.data.subscription,
      });
    } catch (err) {
      pushToast(getApiError(err, "Meal plan redemption failed"), "error");
    } finally {
      setBusy(false);
    }
  };

  const runVerification = useCallback(
    async (
      payload: { qr_payload?: string; pickup_token?: string; order_number?: string },
      options?: { bypassDebounce?: boolean }
    ) => {
      const candidateRaw = (payload.qr_payload || payload.pickup_token || payload.order_number || "").trim();
      if (!candidateRaw) return;

      const upper = candidateRaw.toUpperCase();
      if (
        verifyMode === "meal_plan" ||
        upper.startsWith("COLLEGEBITES:MEALPLAN:") ||
        upper.startsWith("CBMP-") ||
        upper.startsWith("MPS-")
      ) {
        await runMealPlanEligibilityCheck(candidateRaw);
        return;
      }

      // Prevent accidental rapid double-scans of the identical QR/token within 2 seconds
      const now = Date.now();
      const dedupeKey = `${activeCanteenId}|${effectiveCounterId}|${candidateRaw}`;
      if (
        !options?.bypassDebounce &&
        lastScanGuardRef.current.key === dedupeKey &&
        now - lastScanGuardRef.current.at < 2000
      ) {
        return;
      }
      lastScanGuardRef.current = { key: dedupeKey, at: now };

      // Always route CBQR / CBK / URL token payloads to qr_payload regardless of active tab
      const normalizedPayload: { qr_payload?: string; pickup_token?: string; order_number?: string } =
        isLikelyOrderQrPayload(candidateRaw)
          ? { qr_payload: candidateRaw }
          : payload;

      setBusy(true);
      setMealPlanResult(null);
      if (normalizedPayload.qr_payload) setLastMethod("qr_scan");
      else if (normalizedPayload.pickup_token) setLastMethod("manual_token");
      else if (normalizedPayload.order_number) setLastMethod("order_number");

      try {
        const res = await api.post("/pickup/verify", {
          ...normalizedPayload,
          canteen_id: activeCanteenId || null,
          counter_id: effectiveCounterId || null,
        });
        setResult(res.data);
      } catch (err) {
        pushToast(getApiError(err, "Verification error"), "error");
      } finally {
        setBusy(false);
        setTimeout(() => scannerInputRef.current?.focus(), 60);
      }
    },
    [activeCanteenId, effectiveCounterId, pushToast, verifyMode]
  );

  // Support scanning customer QR directly via smartphone native camera -> /pickup/verify#token=CBQR...
  useEffect(() => {
    const hash = location.hash || window.location.hash || "";
    const qs = new URLSearchParams(location.search || window.location.search);
    const hashMatch = hash.match(/token=([^&]+)/);
    const rawTok = (hashMatch ? decodeURIComponent(hashMatch[1]) : "") || qs.get("token") || "";
    if (!rawTok) return;

    void runVerification({ qr_payload: rawTok }, { bypassDebounce: true });
    // Clear one-time scanned token from URL bar so browser refresh does not re-verify a stale token
    if (typeof window !== "undefined" && window.history?.replaceState) {
      const cleanUrl = window.location.pathname;
      window.history.replaceState(null, "", cleanUrl);
    }
  }, [location.hash, location.search, runVerification]);

  const stopCamera = useCallback(async () => {
    const instance = scannerRef.current;
    scannerRef.current = null;
    if (instance) {
      try {
        if (instance.isScanning) {
          await instance.stop();
        }
      } catch {
        // ignore stop race
      }
      try {
        instance.clear();
      } catch {
        // ignore clear race
      }
    }
    setCameraActive(false);
    setCameraStarting(false);
    cameraDecodeLockRef.current = false;
  }, []);

  const startCamera = useCallback(
    async (overrideCameraId?: string) => {
      setCameraError(null);
      if (typeof window !== "undefined" && !window.isSecureContext && window.location.hostname !== "localhost") {
        setCameraError("Camera access requires HTTPS. Open CollegeBites over HTTPS or use USB / manual token entry.");
        return;
      }
      if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
        setCameraError("Browser camera API is unavailable on this device. Use a USB QR scanner or enter the token below.");
        return;
      }

      await stopCamera();
      setCameraStarting(true);
      setCameraActive(true);
      cameraDecodeLockRef.current = false;

      // Allow React to reveal #cb-qr-reader with non-zero layout dimensions before Html5Qrcode attaches
      await new Promise((resolve) => window.requestAnimationFrame(() => window.setTimeout(resolve, 40)));

      try {
        let discovered: CameraDeviceOption[] = [];
        try {
          const cams = await Html5Qrcode.getCameras();
          discovered = (cams || []).map((c, idx) => ({
            id: c.id,
            label: c.label || `Camera ${idx + 1}`,
          }));
          setCameraDevices(discovered);
        } catch {
          // Proceed to facingMode constraints if device enumeration requires stream open first
        }

        const preferredDevice =
          overrideCameraId ||
          selectedCameraId ||
          discovered.find((c) => /back|rear|environment/i.test(c.label))?.id ||
          "";
        if (preferredDevice && !selectedCameraId) {
          setSelectedCameraId(preferredDevice);
        }

        const html5Qr = new Html5Qrcode("cb-qr-reader", {
          formatsToSupport: [Html5QrcodeSupportedFormats.QR_CODE],
          experimentalFeatures: { useBarCodeDetectorIfSupported: true },
          verbose: false,
        });
        scannerRef.current = html5Qr;

        const scanConfig = {
          fps: 12,
          qrbox: (viewfinderWidth: number, viewfinderHeight: number) => {
            const minDim = Math.min(viewfinderWidth || 240, viewfinderHeight || 240);
            const edge = Math.max(130, Math.min(260, Math.floor(minDim * 0.78)));
            return { width: edge, height: edge };
          },
          aspectRatio: 1.0,
        };

        const onDecoded = (decodedText: string) => {
          if (cameraDecodeLockRef.current) return;
          const clean = (decodedText || "").trim();
          if (!clean) return;
          cameraDecodeLockRef.current = true;
          void stopCamera().then(() => {
            void runVerification({ qr_payload: clean }, { bypassDebounce: true });
          });
        };

        // Multi-tier camera fallback: explicit device -> rear environment -> first enumerated webcam -> front user
        const candidateTargets: Array<string | MediaTrackConstraints> = [];
        if (preferredDevice) candidateTargets.push(preferredDevice);
        candidateTargets.push({ facingMode: "environment" });
        if (discovered[0]?.id && discovered[0].id !== preferredDevice) {
          candidateTargets.push(discovered[0].id);
        }
        candidateTargets.push({ facingMode: "user" });

        let started = false;
        let lastErr: unknown = null;
        for (const target of candidateTargets) {
          try {
            await html5Qr.start(target, scanConfig, onDecoded, () => {});
            started = true;
            break;
          } catch (err) {
            lastErr = err;
          }
        }
        if (!started) {
          throw lastErr || new Error("Unable to initialize camera stream");
        }
        setCameraStarting(false);
      } catch (err: any) {
        await stopCamera();
        const errName = String(err?.name || err?.message || "");
        if (/NotAllowedError|PermissionDenied|permission/i.test(errName)) {
          setCameraError(
            "Camera permission was denied. Allow camera access in your browser site settings, then click Open Camera Scanner again."
          );
        } else if (/NotFoundError|DevicesNotFound|no camera/i.test(errName)) {
          setCameraError("No camera was found on this device. Connect a webcam/USB QR scanner or enter the Pickup Token manually.");
        } else if (/NotReadableError|TrackStartError|in use/i.test(errName)) {
          setCameraError("Camera is currently busy in another app or tab. Close other camera apps and retry.");
        } else {
          setCameraError("Could not start camera scanner. Use USB QR scanner or manual Pickup Token lookup below.");
        }
        pushToast("Camera scanner unavailable — see guidance or use manual token fallback.", "error");
      }
    },
    [pushToast, runVerification, selectedCameraId, stopCamera]
  );

  useEffect(() => {
    return () => {
      void stopCamera();
    };
  }, [stopCamera]);

  const handleManualSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const raw = manualInput.trim();
    if (!raw) return;
    setManualInput("");

    const upper = raw.toUpperCase();
    if (
      verifyMode === "meal_plan" ||
      upper.startsWith("COLLEGEBITES:MEALPLAN:") ||
      upper.startsWith("CBMP-") ||
      upper.startsWith("MPS-")
    ) {
      void runMealPlanEligibilityCheck(raw);
    } else if (isLikelyOrderQrPayload(raw) || verifyMode === "qr") {
      void runVerification({ qr_payload: raw }, { bypassDebounce: true });
    } else if (verifyMode === "token") {
      void runVerification({ pickup_token: raw }, { bypassDebounce: true });
    } else if (verifyMode === "order" || upper.startsWith("CB-")) {
      void runVerification({ order_number: raw }, { bypassDebounce: true });
    } else {
      void runVerification({ pickup_token: raw }, { bypassDebounce: true });
    }
  };

  const handleExtendExpiredQr = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!result?.order_id || !extendReason.trim()) return;
    setBusy(true);
    try {
      const res = await api.post(`/pickup/orders/${result.order_id}/extend-qr`, {
        additional_minutes: extendMinutes,
        reason: extendReason.trim(),
        counter_id: effectiveCounterId || result.counter_id || null,
      });
      setResult(res.data);
      pushToast(`Pickup QR extended by +${extendMinutes} min and reason recorded!`, "success");
    } catch (err) {
      pushToast(getApiError(err, "Could not extend Pickup QR"), "error");
    } finally {
      setBusy(false);
    }
  };

  const confirmHandover = async () => {
    if (!result?.order_id || !result?.can_handover || result?.order_status !== "READY") return;
    setBusy(true);
    try {
      await api.post("/pickup/handover", {
        order_id: result.order_id,
        counter_id: effectiveCounterId || result.counter_id || null,
        verification_method: lastMethod,
      });
      pushToast(`Handover confirmed! Token ${result.pickup_token} marked COLLECTED.`, "success");
      setResult({
        ...result,
        valid: false,
        can_handover: false,
        verification_status: "ALREADY_COLLECTED",
        order_status: "COLLECTED",
        result_code: "COLLECTED",
        message: "Food handed over and order marked COLLECTED. Ready for next scan.",
      });
      refetchBoard();
      qc.invalidateQueries({ queryKey: ["public-pickup-board"] });
    } catch (err) {
      pushToast(getApiError(err, "Handover failed"), "error");
    } finally {
      setBusy(false);
      setTimeout(() => scannerInputRef.current?.focus(), 60);
    }
  };

  const headline = result ? formatVerificationHeadline(result) : null;

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#380106] p-4 text-white">
        <div className="flex items-center gap-3">
          <BrandLogo size="md" variant="dark" />
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-extrabold">QR Pickup Verification &amp; Handover</h1>
              <RealtimeStatusBadge status={boardSyncStatus} lastSyncedAt={effectiveBoardSyncedAt} darkSurface connectedLabel="Live • 1s" />
            </div>
            <p className="text-xs text-[#fdedce]/80">
              Scanning verifies authenticity separately — staff must explicitly confirm food handover when READY.
            </p>
          </div>
        </div>
        {connectivityMode !== "ONLINE" && (
          <Badge tone={connectivityMode === "LOCAL_NETWORK_ONLY" ? "amber" : "red"}>
            {connectivityMode === "LOCAL_NETWORK_ONLY"
              ? "Local Campus LAN Mode"
              : "Offline — Cached Ready Board (Live Server Needed for Handover)"}
          </Badge>
        )}
        <div className="cb-ops-controls">
          <Select
            value={activeCanteenId}
            onChange={(e) => {
              setCanteenId(e.target.value);
              setCounterId("");
            }}
            className="h-9 w-44 py-0 text-xs rounded-lg bg-slate-800 border-slate-700 text-white"
          >
            {canteens.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
          <Select
            value={effectiveCounterId}
            disabled={Boolean(lockedCounterId)}
            onChange={(e) => setCounterId(e.target.value)}
            className="h-9 w-48 py-0 text-xs rounded-lg bg-slate-800 border-slate-700 text-white"
          >
            {!lockedCounterId && <option value="">Any Counter (Manager)</option>}
            {canteenDetail?.counters?.map((cnt) => (
              <option key={cnt.id} value={cnt.id}>
                {cnt.name} {lockedCounterId === cnt.id ? "(Locked)" : ""}
              </option>
            ))}
          </Select>
        </div>
      </div>

      <div className="grid gap-6 md:grid-cols-2">
        <Card className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-bold text-slate-900">1. Scan Customer QR or Enter Token</h2>
            {!cameraActive ? (
              <Button size="sm" variant="primary" disabled={cameraStarting} onClick={() => void startCamera()}>
                <Camera className="h-4 w-4" /> {cameraStarting ? "Starting..." : "Open Camera Scanner"}
              </Button>
            ) : (
              <Button size="sm" variant="danger" onClick={() => void stopCamera()}>
                <CameraOff className="h-4 w-4" /> Stop Camera
              </Button>
            )}
          </div>

          {cameraDevices.length > 1 && (
            <div className="flex items-center gap-2 text-xs">
              <span className="font-bold text-slate-600 shrink-0">Camera:</span>
              <Select
                value={selectedCameraId}
                onChange={(e) => {
                  const nextId = e.target.value;
                  setSelectedCameraId(nextId);
                  if (cameraActive) {
                    void startCamera(nextId);
                  }
                }}
                className="text-xs"
              >
                {cameraDevices.map((cam) => (
                  <option key={cam.id} value={cam.id}>
                    {cam.label}
                  </option>
                ))}
              </Select>
            </div>
          )}

          {/* Keep reader container mounted in DOM so Html5Qrcode always measures valid layout dimensions */}
          <div className={cameraActive ? "space-y-2" : "hidden"}>
            <div
              id="cb-qr-reader"
              className="min-h-[240px] w-full overflow-hidden rounded-xl border-2 border-[#76010d] bg-slate-950"
            />
            <div className="text-center text-[11px] font-semibold text-slate-500">
              Center the customer&apos;s Pickup QR inside the frame. Verification triggers automatically.
            </div>
          </div>

          {cameraError && (
            <div className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950 space-y-2">
              <div className="flex items-start gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 mt-0.5" />
                <span>{cameraError}</span>
              </div>
              <Button size="sm" variant="outline" onClick={() => void startCamera()}>
                <RefreshCw className="h-3.5 w-3.5" /> Retry Camera
              </Button>
            </div>
          )}

          <form onSubmit={handleManualSubmit} className="space-y-3 border-t border-slate-100 pt-3">
            <div className="cb-tab-rail pb-0">
              {[
                { k: "auto", l: "USB QR / Auto" },
                { k: "qr", l: "Pickup QR" },
                { k: "token", l: "Token" },
                { k: "order", l: "Order No" },
                { k: "meal_plan", l: "Meal Plan" },
              ].map((m) => (
                <button
                  key={m.k}
                  type="button"
                  onClick={() => setVerifyMode(m.k as any)}
                  className={`h-8 flex-1 shrink-0 whitespace-nowrap rounded-lg px-2.5 text-xs font-bold leading-none transition ${
                    verifyMode === m.k ? "bg-[#380106] text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200/80"
                  }`}
                >
                  {m.l}
                </button>
              ))}
            </div>
            <Input
              ref={scannerInputRef}
              autoFocus
              value={manualInput}
              onChange={(e) => setManualInput(e.target.value)}
              placeholder={
                verifyMode === "auto"
                  ? "Scan with USB QR Scanner or type Token (0001) / Order (CB-...)"
                  : verifyMode === "token"
                  ? "Enter Pickup Token (e.g. 0001)"
                  : verifyMode === "order"
                  ? "Enter Order Number (e.g. CB-20261207-000001)"
                  : verifyMode === "meal_plan"
                  ? "e.g. CBMP-1A2B3C4D or scan Meal Plan QR"
                  : "Paste Customer Pickup QR URL or CBQR...."
              }
            />
            <Button type="submit" className="w-full" disabled={busy || !manualInput.trim()}>
              <QrCode className="h-4 w-4" />
              {busy
                ? "Verifying..."
                : verifyMode === "meal_plan"
                ? "Verify Student Meal Plan Pass"
                : "Verify Customer Pickup QR / Token"}
            </Button>
          </form>
        </Card>

        <Card className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="font-bold text-slate-900">2. Verification &amp; Handover</h2>
            {(result || mealPlanResult) && (
              <button
                type="button"
                onClick={() => {
                  setResult(null);
                  setMealPlanResult(null);
                  scannerInputRef.current?.focus();
                }}
                className="text-xs font-bold text-slate-500 hover:text-slate-800"
              >
                Clear
              </button>
            )}
          </div>
          {mealPlanResult ? (
            <div className="space-y-3 text-xs">
              <div className="rounded-xl border border-emerald-300 bg-emerald-50 p-3.5 text-emerald-950 space-y-1">
                <div className="font-extrabold text-sm flex items-center gap-1.5">
                  <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                  {mealPlanResult.redeemed ? "MEAL REDEEMED & DEDUCTED" : "ELIGIBLE STUDENT MEAL PLAN PASS"}
                </div>
                <div>Student: <strong>{mealPlanResult.subscription?.student_name}</strong></div>
                <div>Plan: <strong>{mealPlanResult.subscription?.meal_plan_name}</strong> ({mealPlanResult.subscription?.subscription_number})</div>
                <div>
                  Remaining Balance:{" "}
                  <strong className="text-base text-emerald-800">
                    {mealPlanResult.subscription?.remaining_meals} / {mealPlanResult.subscription?.total_meals} Meals
                  </strong>
                </div>
                {mealPlanResult.redemption_number && (
                  <div className="font-mono font-bold text-emerald-900">Redemption Receipt: {mealPlanResult.redemption_number}</div>
                )}
              </div>
              {!mealPlanResult.redeemed && (
                <Button
                  variant="success"
                  size="lg"
                  className="w-full"
                  disabled={busy}
                  onClick={confirmMealPlanRedemption}
                >
                  <CheckCircle2 className="h-4 w-4" /> Confirm Meal Redemption (-1 Meal)
                </Button>
              )}
            </div>
          ) : !result ? (
            <div className="py-12 text-center text-xs text-slate-400">
              Scan customer QR code with camera / USB scanner or enter pickup token to verify payment, readiness, and items.
            </div>
          ) : (
            <div className="space-y-4">
              <div
                className={`flex items-start gap-3 rounded-xl border p-3.5 text-sm ${
                  headline?.tone === "emerald"
                    ? "border-emerald-300 bg-emerald-50 text-emerald-950"
                    : headline?.tone === "amber"
                    ? "border-amber-300 bg-amber-50 text-amber-950"
                    : "border-red-300 bg-red-50 text-red-950"
                }`}
              >
                {headline?.tone === "emerald" ? (
                  <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-600 mt-0.5" />
                ) : headline?.tone === "amber" ? (
                  <AlertTriangle className="h-5 w-5 shrink-0 text-amber-600 mt-0.5" />
                ) : (
                  <XCircle className="h-5 w-5 shrink-0 text-red-600 mt-0.5" />
                )}
                <div className="space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-white/80 px-1.5 py-0.5 font-mono text-[11px] font-black">
                      {headline?.badgeLabel}
                    </span>
                    <span className="font-extrabold">{headline?.title}</span>
                  </div>
                  <div className="text-xs">{result.message}</div>
                  {result.previous_handover_at && (
                    <div className="text-xs font-bold pt-0.5">
                      Collected previously at: {new Date(result.previous_handover_at).toLocaleString()}
                    </div>
                  )}
                </div>
              </div>

              {(result.pickup_token || result.order_number) && (
                <div className="space-y-2.5 text-xs">
                  {result.pickup_token && (
                    <div className="flex items-center justify-between rounded-xl bg-[#fdf8f0] border border-[#76010d]/20 px-3.5 py-2.5">
                      <div>
                        <div className="text-[10px] font-extrabold uppercase tracking-wider text-[#76010d]">
                          Customer Pickup Token
                        </div>
                        <div className="text-2xl font-black tracking-wider text-[#380106] font-mono">
                          {result.pickup_token}
                        </div>
                      </div>
                      <div className="text-right">
                        <div className="font-bold text-slate-900">{result.counter_name || "Counter"}</div>
                        <div className="font-mono text-[11px] text-slate-500">{result.order_number}</div>
                      </div>
                    </div>
                  )}

                  <div className="flex justify-between items-center">
                    <span className="text-slate-500">Payment / Preparation Status:</span>
                    <span className="flex gap-1.5">
                      <Badge tone={result.payment_status === "CONFIRMED" ? "green" : "red"}>
                        Payment: {result.payment_status || "UNVERIFIED"}
                      </Badge>
                      <Badge
                        tone={
                          result.order_status === "READY" || result.order_status === "COLLECTED"
                            ? "green"
                            : result.order_status === "CANCELLED" || result.order_status === "REJECTED"
                            ? "red"
                            : "amber"
                        }
                      >
                        {result.order_status}
                      </Badge>
                    </span>
                  </div>

                  {result.qr_expires_at && (
                    <div className="flex justify-between items-center text-[11px]">
                      <span className="text-slate-500 flex items-center gap-1">
                        <Clock className="h-3 w-3" /> QR Validity Window:
                      </span>
                      <span className="font-bold text-slate-800">
                        Until {new Date(result.qr_expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                        {result.qr_extended_until ? " (Extended)" : ""}
                      </span>
                    </div>
                  )}
                  {result.qr_extension_reason && (
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-2.5 py-1.5 text-[11px] text-emerald-900 flex items-center gap-1.5">
                      <ShieldCheck className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                      <span>Extension note: {result.qr_extension_reason}</span>
                    </div>
                  )}

                  {result.items?.length > 0 && (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-1.5">
                      <div className="font-bold uppercase text-[10px] text-slate-500">Order Summary to Hand Over</div>
                      {result.items.map((it: any, i: number) => (
                        <div key={i} className="font-semibold text-slate-900">
                          {it.quantity}× {it.item_name} {it.variant_name ? `(${it.variant_name})` : ""}
                          {it.customizations?.length > 0 && (
                            <div className="pl-3 font-normal text-slate-600">{it.customizations.join(", ")}</div>
                          )}
                          {it.special_instructions && (
                            <div className="pl-3 font-normal italic text-[#76010d]">
                              Note: {it.special_instructions}
                            </div>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Authorized Delay / Late-Pickup Extension Mechanism */}
              {(result.can_extend_qr || result.result_code === "EXPIRED") && result.order_id && (
                <form
                  onSubmit={handleExtendExpiredQr}
                  className="rounded-xl border border-amber-300 bg-[#fdf8f0] p-3.5 space-y-2.5 text-xs"
                >
                  <div className="font-extrabold text-[#380106] flex items-center gap-1.5">
                    <Clock className="h-4 w-4 text-[#76010d]" />
                    Authorized Delay / QR Validity Extension
                  </div>
                  <p className="text-[11px] text-slate-600">
                    If this customer was delayed by kitchen congestion or campus class schedule, record the reason below
                    to extend QR validity and unlock handover.
                  </p>
                  <div className="grid grid-cols-3 gap-2">
                    <Select
                      value={String(extendMinutes)}
                      onChange={(e) => setExtendMinutes(Number(e.target.value))}
                      className="text-xs"
                    >
                      <option value="15">+15 Minutes</option>
                      <option value="30">+30 Minutes</option>
                      <option value="45">+45 Minutes</option>
                    </Select>
                    <div className="col-span-2">
                      <Input
                        required
                        minLength={4}
                        value={extendReason}
                        onChange={(e) => setExtendReason(e.target.value)}
                        placeholder="Record reason for delay / extension..."
                        className="text-xs"
                      />
                    </div>
                  </div>
                  <Button type="submit" size="sm" variant="primary" className="w-full" disabled={busy || extendReason.trim().length < 4}>
                    <ShieldCheck className="h-3.5 w-3.5" /> Authorize Extension &amp; Re-Verify Order
                  </Button>
                </form>
              )}

              {result.can_handover && result.order_status === "READY" && (
                <Button variant="success" size="lg" className="w-full" disabled={busy} onClick={confirmHandover}>
                  <ShieldAlert className="h-4 w-4" /> Confirm Food Handover (Mark COLLECTED)
                </Button>
              )}
            </div>
          )}
        </Card>
      </div>

      <Card className="p-4 space-y-3">
        <div className="flex items-center justify-between">
          <h2 className="font-bold text-slate-900">
            Ready for Handover ({boardData?.ready_for_pickup?.length || 0})
          </h2>
          <Badge tone="blue">{boardData?.now_preparing?.length || 0} Preparing</Badge>
        </div>
        {!boardData?.ready_for_pickup?.length ? (
          <div className="text-xs text-slate-500">No tokens currently marked READY in this canteen.</div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {boardData.ready_for_pickup.map((t) => (
              <button
                key={t.token_code}
                type="button"
                onClick={() => {
                  // Do NOT lock verifyMode to "token" — keep USB/Auto QR scanning ready for the next scan
                  void runVerification({ pickup_token: t.token_code }, { bypassDebounce: true });
                }}
                className="rounded-xl border border-emerald-300 bg-emerald-50 px-3 py-2 text-left hover:bg-emerald-100 transition"
              >
                <div className="font-extrabold text-sm text-emerald-950 font-mono">{shortToken(t.token_code)}</div>
                <div className="text-[11px] text-emerald-700">{t.counter_name}</div>
              </button>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
};
