export type MobileConnectivityMode = "ONLINE" | "LOCAL_NETWORK_ONLY" | "COMPLETELY_OFFLINE";

export function isPrivateLanAddress(url: string): boolean {
  try {
    const host = new URL(url).hostname.toLowerCase();
    if (host === "localhost" || host === "127.0.0.1" || host.endsWith(".local") || host.endsWith(".lan")) {
      return true;
    }
    if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    if (/^172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    return false;
  } catch {
    return false;
  }
}

export function classifyMobileConnectivity(signals: {
  cloudReachable: boolean;
  localLanReachable: boolean;
}): MobileConnectivityMode {
  if (signals.cloudReachable) return "ONLINE";
  if (signals.localLanReachable) return "LOCAL_NETWORK_ONLY";
  return "COMPLETELY_OFFLINE";
}

export function stripSensitiveMobileFields<T>(value: T): T {
  const blocked = new Set([
    "razorpay_key_id",
    "razorpay_signature",
    "password",
    "password_hash",
    "card_number",
    "cvv",
    "secret",
  ]);
  if (Array.isArray(value)) {
    return value.map((item) => stripSensitiveMobileFields(item)) as unknown as T;
  }
  if (value && typeof value === "object") {
    const out: Record<string, any> = {};
    for (const [k, v] of Object.entries(value as Record<string, any>)) {
      if (blocked.has(k)) continue;
      out[k] = stripSensitiveMobileFields(v);
    }
    return out as T;
  }
  return value;
}

async function pingEndpoint(url: string, timeoutMs = 12000): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, { method: "GET", headers: { "Cache-Control": "no-store" }, signal: controller.signal });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

export async function probeMobileConnectivity(opts: {
  primaryApiUrl: string;
  localLanApiUrl?: string;
  cloudHealthUrl?: string;
}): Promise<{ mode: MobileConnectivityMode; activeApiUrl: string }> {
  const primaryBase = opts.primaryApiUrl.replace(/\/$/, "");
  const localBase = (opts.localLanApiUrl || "").trim().replace(/\/$/, "");
  const primaryIsLan = isPrivateLanAddress(primaryBase);

  const primaryOk = await pingEndpoint(`${primaryBase}/sync/ping`, 3000);
  let cloudReachable = false;
  let localLanReachable = false;
  let activeApiUrl = primaryBase;

  if (primaryIsLan) {
    localLanReachable = primaryOk;
    if (primaryOk) {
      if (opts.cloudHealthUrl) {
        cloudReachable = await pingEndpoint(opts.cloudHealthUrl, 2500);
      } else {
        cloudReachable = true;
      }
    }
  } else {
    cloudReachable = primaryOk;
    if (cloudReachable) {
      localLanReachable = true;
    } else if (localBase) {
      const lanOk = await pingEndpoint(`${localBase}/sync/ping`, 2500);
      if (lanOk) {
        localLanReachable = true;
        activeApiUrl = localBase;
      }
    }
  }

  return {
    mode: classifyMobileConnectivity({ cloudReachable, localLanReachable }),
    activeApiUrl,
  };
}
