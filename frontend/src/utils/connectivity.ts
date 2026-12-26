import { api, getLastApiSuccessAt } from "../api/client";
import { useOfflineStore, type ConnectivityMode } from "../store/useOfflineStore";

const DEFAULT_API_BASE = import.meta.env.VITE_API_BASE_URL || "/api/v1";
const LOCAL_CAMPUS_API_BASE = (import.meta.env.VITE_LOCAL_CAMPUS_API_URL || "").trim().replace(/\/$/, "");
const CLOUD_HEALTH_URL = (import.meta.env.VITE_CLOUD_HEALTH_URL || "").trim();

export function isPrivateLanHost(hostname: string): boolean {
  const h = (hostname || "").toLowerCase().trim();
  if (!h) return false;
  if (h === "localhost" || h === "127.0.0.1" || h === "::1" || h.endsWith(".local") || h.endsWith(".lan")) {
    return true;
  }
  if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  if (/^172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}$/.test(h)) return true;
  return false;
}

export function classifyConnectivityState(signals: {
  navigatorOnline: boolean;
  cloudReachable: boolean;
  localLanReachable: boolean;
}): ConnectivityMode {
  if (signals.cloudReachable) return "ONLINE";
  if (signals.localLanReachable) return "LOCAL_NETWORK_ONLY";
  return "COMPLETELY_OFFLINE";
}

async function pingUrl(url: string, timeoutMs = 12000): Promise<boolean> {
  if (typeof fetch === "undefined") return true;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      method: "GET",
      cache: "no-store",
      signal: ctrl.signal,
    });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

export interface ConnectivityProbeResult {
  mode: ConnectivityMode;
  internetAvailable: boolean;
  localLanAvailable: boolean;
  activeBackendUrl: string;
}

/**
 * Active 3-state connectivity probe that distinguishes:
 * 1. ONLINE (full internet + cloud backend reachable)
 * 2. LOCAL_NETWORK_ONLY (campus local server reachable, external internet/cloud unavailable)
 * 3. COMPLETELY_OFFLINE (neither cloud nor campus LAN reachable)
 */
export async function probeConnectivityState(): Promise<ConnectivityProbeResult> {
  const probeStartedAt = Date.now();
  const navOnline = typeof navigator === "undefined" ? true : navigator.onLine !== false;
  const host = typeof window !== "undefined" ? window.location.hostname : "";
  const runningOnLan = isPrivateLanHost(host);
  const primaryPingUrl = `${DEFAULT_API_BASE.replace(/\/$/, "")}/sync/ping`;

  let cloudReachable = false;
  let localLanReachable = false;
  let activeBackendUrl = DEFAULT_API_BASE;

  let primaryOk = await pingUrl(primaryPingUrl, 12000);
  if (!primaryOk && navOnline) {
    await new Promise((resolve) => setTimeout(resolve, 1500));
    primaryOk = await pingUrl(primaryPingUrl, 8000);
  }

  if (runningOnLan) {
    localLanReachable = primaryOk;
    if (primaryOk) {
      if (CLOUD_HEALTH_URL) {
        cloudReachable = await pingUrl(CLOUD_HEALTH_URL, 2500);
      } else {
        cloudReachable = navOnline;
      }
    }
  } else {
    cloudReachable = primaryOk && navOnline;
    if (!cloudReachable && LOCAL_CAMPUS_API_BASE) {
      const localOk = await pingUrl(`${LOCAL_CAMPUS_API_BASE}/sync/ping`, 2500);
      if (localOk) {
        localLanReachable = true;
        activeBackendUrl = LOCAL_CAMPUS_API_BASE;
      }
    } else if (cloudReachable) {
      localLanReachable = true;
    }
  }

  let mode = classifyConnectivityState({
    navigatorOnline: navOnline,
    cloudReachable,
    localLanReachable,
  });

  if (mode === "COMPLETELY_OFFLINE" && navOnline && getLastApiSuccessAt() >= probeStartedAt - 10_000) {
    mode = "ONLINE";
  }

  // Dynamically switch Axios baseURL to local campus edge server when cloud is down and LAN is up
  if (mode === "LOCAL_NETWORK_ONLY" && LOCAL_CAMPUS_API_BASE && activeBackendUrl === LOCAL_CAMPUS_API_BASE) {
    api.defaults.baseURL = LOCAL_CAMPUS_API_BASE;
  } else if (mode === "ONLINE") {
    api.defaults.baseURL = DEFAULT_API_BASE;
  }

  const store = useOfflineStore.getState();
  const prevMode = store.connectivityMode;
  store.setConnectivityState({
    mode,
    internetAvailable: mode === "ONLINE",
    localLanAvailable: mode !== "COMPLETELY_OFFLINE",
    activeBackendUrl,
  });

  if (prevMode !== mode) {
    if (mode === "ONLINE") {
      store.addRecoveryLog("success", "Connectivity: ONLINE", "Internet and CollegeBites backend are reachable.");
    } else if (mode === "LOCAL_NETWORK_ONLY") {
      store.addRecoveryLog(
        "warn",
        "Connectivity: LOCAL NETWORK ONLY",
        "External internet unavailable; operating over campus local network."
      );
    } else {
      store.addRecoveryLog(
        "warn",
        "Connectivity: COMPLETELY OFFLINE",
        "No internet or campus LAN connection; serving cached data and queuing safe staff updates."
      );
    }
  }

  return {
    mode,
    internetAvailable: mode === "ONLINE",
    localLanAvailable: mode !== "COMPLETELY_OFFLINE",
    activeBackendUrl,
  };
}
