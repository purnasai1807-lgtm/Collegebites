import React, { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CloudOff, Network, RefreshCw, Wifi } from "lucide-react";
import { useOfflineStore } from "../../store/useOfflineStore";
import { probeConnectivityState } from "../../utils/connectivity";
import { flushSyncQueue, listOfflineOrderIntents } from "../../utils/offlineSync";
import { Button } from "../ui/Primitives";

export const OfflineBanner: React.FC = () => {
  const qc = useQueryClient();
  const isOnline = useOfflineStore((s) => s.isOnline);
  const networkState = useOfflineStore((s) => s.networkState);
  const connectivityMode = useOfflineStore((s) => s.connectivityMode);
  const isFlushing = useOfflineStore((s) => s.isFlushingQueue);
  const pendingQueue = useOfflineStore((s) => s.pendingQueue);
  const [orderIntentCount, setOrderIntentCount] = useState<number>(
    () => listOfflineOrderIntents().filter((i) => i.status === "pending").length
  );

  const pendingCount = pendingQueue.filter((i) => i.status === "pending" || i.status === "syncing").length;
  const conflictCount = pendingQueue.filter((i) => i.status === "conflict").length;
  const totalPending = pendingCount + orderIntentCount;

  useEffect(() => {
    const refreshIntents = () => {
      setOrderIntentCount(listOfflineOrderIntents().filter((i) => i.status === "pending").length);
    };

    const runCheckAndSync = async () => {
      const res = await probeConnectivityState();
      refreshIntents();
      if (res.mode !== "COMPLETELY_OFFLINE") {
        qc.invalidateQueries();
        await flushSyncQueue(qc);
        refreshIntents();
      }
    };

    const handleOnline = () => {
      void runCheckAndSync();
    };
    const handleOffline = () => {
      void probeConnectivityState();
      refreshIntents();
    };
    const handleVisibility = () => {
      if (document.visibilityState === "visible") {
        void runCheckAndSync();
      }
    };
    const handleSwMessage = (event: MessageEvent) => {
      if (event.data?.type === "COLLEGEBITES_OFFLINE_SYNC") {
        void runCheckAndSync();
      }
    };

    // Initial passive probe to accurately detect ONLINE vs LOCAL_NETWORK_ONLY vs COMPLETELY_OFFLINE
    void probeConnectivityState();

    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    document.addEventListener("visibilitychange", handleVisibility);
    if (typeof navigator !== "undefined" && "serviceWorker" in navigator) {
      navigator.serviceWorker.addEventListener("message", handleSwMessage);
    }

    // Automatic recovery polling ONLY when offline or in local-network-only mode (no manual refresh required)
    const timer = window.setInterval(() => {
      refreshIntents();
      const mode = useOfflineStore.getState().connectivityMode;
      if (mode !== "ONLINE" || useOfflineStore.getState().pendingQueue.some((a) => a.status === "pending")) {
        void runCheckAndSync();
      }
    }, 15_000);

    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
      document.removeEventListener("visibilitychange", handleVisibility);
      if (typeof navigator !== "undefined" && "serviceWorker" in navigator) {
        navigator.serviceWorker.removeEventListener("message", handleSwMessage);
      }
      window.clearInterval(timer);
    };
  }, [qc]);

  if (
    connectivityMode === "ONLINE" &&
    isOnline &&
    networkState === "online" &&
    totalPending === 0 &&
    conflictCount === 0
  ) {
    return null;
  }

  const isLocalOnly = connectivityMode === "LOCAL_NETWORK_ONLY";
  const isCompletelyOffline = connectivityMode === "COMPLETELY_OFFLINE" || !isOnline;

  return (
    <div
      data-testid="global-offline-banner"
      data-connectivity-mode={connectivityMode}
      className={`no-print border-b px-4 py-2 text-xs font-semibold ${
        isCompletelyOffline
          ? "border-red-300 bg-red-600 text-white"
          : isLocalOnly
          ? "border-amber-300 bg-amber-600 text-white"
          : conflictCount > 0
          ? "border-amber-300 bg-amber-100 text-amber-950"
          : "border-indigo-200 bg-indigo-50 text-indigo-900"
      }`}
    >
      <div className="mx-auto max-w-7xl flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {isCompletelyOffline ? (
            <CloudOff className="h-4 w-4 shrink-0" />
          ) : isLocalOnly ? (
            <Network className="h-4 w-4 shrink-0" />
          ) : conflictCount > 0 ? (
            <AlertTriangle className="h-4 w-4 shrink-0 text-amber-700" />
          ) : (
            <Wifi className="h-4 w-4 shrink-0" />
          )}
          <span>
            {isCompletelyOffline
              ? `COMPLETELY OFFLINE — Viewing cached data. Payments require internet; staff updates are queued safely.${
                  totalPending > 0 ? ` (${totalPending} pending sync)` : ""
                }`
              : isLocalOnly
              ? `LOCAL NETWORK ONLY — Campus LAN operational (Kitchen, Pickup & Local Printing active). External online payments require internet.${
                  totalPending > 0 ? ` (${totalPending} queued)` : ""
                }`
              : conflictCount > 0
              ? `Sync Conflict Alert: ${conflictCount} offline action(s) require manager review in Network & Sync.${
                  totalPending > 0 ? ` • ${totalPending} pending sync` : ""
                }`
              : isFlushing
              ? `ONLINE — Synchronizing ${totalPending} pending offline operation(s)...`
              : `ONLINE — ${totalPending} offline operation(s) ready to synchronize.`}
          </span>
        </div>

        <div className="flex items-center gap-2">
          {(isCompletelyOffline || isLocalOnly) && (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void probeConnectivityState()}
            >
              <RefreshCw className="h-3 w-3" /> Check Network
            </Button>
          )}
          {!isCompletelyOffline && (totalPending > 0 || networkState === "reconnecting") && (
            <Button
              size="sm"
              variant="secondary"
              disabled={isFlushing}
              onClick={() => void flushSyncQueue(qc)}
            >
              <RefreshCw className={`h-3 w-3 ${isFlushing ? "animate-spin" : ""}`} /> Sync Now
            </Button>
          )}
        </div>
      </div>
    </div>
  );
};
