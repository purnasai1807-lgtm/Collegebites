const DEFAULT_BACKEND_ORIGIN = "https://collegebites-api.onrender.com";

const isBackendPath = (path) =>
  path === "/health" ||
  path === "/openapi.json" ||
  ["/api/", "/health/", "/docs", "/redoc"].some((prefix) => path.startsWith(prefix));

function getEdgeCachePolicy(method, pathname, headers) {
  if (method !== "GET") return null;
  if (headers.get("authorization") || headers.get("cookie")) return null;
  if (pathname === "/api/v1/canteens/college") {
    return { freshSeconds: 300, staleSeconds: 86400 };
  }
  if (
    (pathname.startsWith("/api/v1/menus/") && pathname.includes("/categories")) ||
    pathname === "/api/v1/promotions" ||
    pathname === "/api/v1/notifications/announcements"
  ) {
    return { freshSeconds: 60, staleSeconds: 86400 };
  }
  if (
    pathname === "/api/v1/canteens" ||
    pathname.startsWith("/api/v1/canteens/") ||
    pathname.startsWith("/api/v1/menus/") ||
    pathname.startsWith("/api/v1/kiosk/recommendations/") ||
    pathname.startsWith("/api/v1/orders/slots/") ||
    pathname === "/api/v1/campus-intelligence/crowd/live" ||
    pathname === "/api/v1/campus-intelligence/seating"
  ) {
    return { freshSeconds: 20, staleSeconds: 86400 };
  }
  if (pathname === "/api/v1/pickup/public-board" || pathname === "/api/v1/board") {
    return { freshSeconds: 3, staleSeconds: 60 };
  }
  return null;
}

function getCacheAgeSeconds(cachedResponse) {
  const cachedAt = cachedResponse.headers.get("x-cb-edge-cached-at");
  if (!cachedAt) return Number.POSITIVE_INFINITY;
  const ts = Date.parse(cachedAt);
  if (!Number.isFinite(ts)) return Number.POSITIVE_INFINITY;
  return Math.max(0, (Date.now() - ts) / 1000);
}

function buildCachedReply(cached, statusLabel, browserMaxAge, rewrittenSameOrigin, backendOrigin, incomingOrigin) {
  const outHeaders = new Headers(cached.headers);
  outHeaders.set("x-cb-edge-cache", statusLabel);
  if (statusLabel === "STALE_FALLBACK") outHeaders.set("x-cb-edge-fallback", "stale");
  outHeaders.set("cache-control", `public, max-age=${browserMaxAge}, stale-while-revalidate=${browserMaxAge * 3}`);
  rewriteCors(outHeaders, rewrittenSameOrigin, backendOrigin, incomingOrigin);
  return new Response(cached.body, {
    status: 200,
    statusText: "OK",
    headers: outHeaders,
  });
}

function getEdgeCache() {
  try {
    if (typeof caches !== "undefined" && caches.default) return caches.default;
  } catch {
    // Cache API unavailable in this environment
  }
  return null;
}

function rewriteCors(responseHeaders, rewrittenSameOrigin, backendOrigin, incomingOrigin) {
  const allowOrigin = responseHeaders.get("access-control-allow-origin");
  if (rewrittenSameOrigin && allowOrigin === backendOrigin) {
    responseHeaders.set("access-control-allow-origin", incomingOrigin);
  }
}

async function tryServeStale(edgeCache, cacheKey, rewrittenSameOrigin, backendOrigin, incomingOrigin) {
  if (!edgeCache || !cacheKey) return null;
  try {
    const cached = await edgeCache.match(cacheKey);
    if (!cached) return null;
    const staleHeaders = new Headers(cached.headers);
    staleHeaders.set("x-cb-edge-fallback", "stale");
    staleHeaders.set("cache-control", "public, max-age=30");
    rewriteCors(staleHeaders, rewrittenSameOrigin, backendOrigin, incomingOrigin);
    return new Response(cached.body, {
      status: 200,
      statusText: "OK",
      headers: staleHeaders,
    });
  } catch {
    return null;
  }
}

export default {
  async fetch(request, env, ctx) {
    const incomingUrl = new URL(request.url);
    if (!isBackendPath(incomingUrl.pathname)) {
      return env.ASSETS.fetch(request);
    }

    const backendOrigin = (env.BACKEND_ORIGIN || DEFAULT_BACKEND_ORIGIN).replace(/\/+$/, "");
    const targetUrl = new URL(`${incomingUrl.pathname}${incomingUrl.search}`, backendOrigin);

    const headers = new Headers(request.headers);
    headers.delete("host");

    // Overwrite client-supplied forwarding headers so rate limiting and audit logs see the real IP.
    const ip = request.headers.get("cf-connecting-ip");
    if (ip) headers.set("x-forwarded-for", ip);
    headers.set("x-forwarded-proto", "https");

    // Rewrite same-origin browser Origin/Referer to match upstream FastAPI CORS allowlist.
    const origin = request.headers.get("origin");
    const rewrittenSameOrigin = origin === incomingUrl.origin;
    if (rewrittenSameOrigin) {
      headers.set("origin", backendOrigin);
    }
    const referer = request.headers.get("referer");
    if (referer && referer.startsWith(incomingUrl.origin)) {
      headers.set("referer", backendOrigin + referer.slice(incomingUrl.origin.length));
    }

    const method = request.method.toUpperCase();
    const hasBody = method !== "GET" && method !== "HEAD";
    const cachePolicy = getEdgeCachePolicy(method, incomingUrl.pathname, request.headers);
    const edgeCache = cachePolicy ? getEdgeCache() : null;
    const cacheKey = cachePolicy
      ? new Request(`${incomingUrl.origin}${incomingUrl.pathname}${incomingUrl.search}`, { method: "GET" })
      : null;
    const timeoutMs = cachePolicy ? 15000 : 45000;

    const fetchAndPopulateCache = async () => {
      const bgCtrl = new AbortController();
      const bgTimer = setTimeout(() => bgCtrl.abort(), timeoutMs);
      try {
        const resp = await fetch(targetUrl.toString(), {
          method,
          headers,
          body: hasBody ? request.body : undefined,
          redirect: "manual",
          signal: bgCtrl.signal,
        });
        const ct = (resp.headers.get("content-type") || "").toLowerCase();
        if (edgeCache && cacheKey && resp.status === 200 && ct.includes("application/json")) {
          const cacheHeaders = new Headers(resp.headers);
          cacheHeaders.set("cache-control", `public, max-age=${cachePolicy.staleSeconds}`);
          cacheHeaders.set("x-cb-edge-cached-at", new Date().toISOString());
          cacheHeaders.delete("set-cookie");
          const toCache = new Response(resp.clone().body, {
            status: 200,
            statusText: "OK",
            headers: cacheHeaders,
          });
          await edgeCache.put(cacheKey, toCache).catch(() => {});
        }
        return resp;
      } finally {
        clearTimeout(bgTimer);
      }
    };

    // True Stale-While-Revalidate edge read: serve cached public JSON immediately (~20-50ms)
    if (edgeCache && cacheKey && cachePolicy) {
      try {
        const cached = await edgeCache.match(cacheKey);
        if (cached) {
          const ageSec = getCacheAgeSeconds(cached);
          const browserMaxAge = Math.min(30, cachePolicy.freshSeconds);
          if (ageSec <= cachePolicy.freshSeconds) {
            return buildCachedReply(cached, "HIT", browserMaxAge, rewrittenSameOrigin, backendOrigin, incomingUrl.origin);
          }
          if (ageSec <= cachePolicy.staleSeconds) {
            const refreshPromise = fetchAndPopulateCache().catch(() => {});
            if (ctx && typeof ctx.waitUntil === "function") {
              ctx.waitUntil(refreshPromise);
            }
            return buildCachedReply(cached, "STALE", Math.min(10, browserMaxAge), rewrittenSameOrigin, backendOrigin, incomingUrl.origin);
          }
        }
      } catch {
        // Fall through to origin fetch
      }
    }

    let upstreamResponse;
    try {
      upstreamResponse = await fetchAndPopulateCache();
    } catch {
      const stale = await tryServeStale(
        edgeCache,
        cacheKey,
        rewrittenSameOrigin,
        backendOrigin,
        incomingUrl.origin
      );
      if (stale) return stale;
      return new Response(
        JSON.stringify({
          detail: "Backend API is currently unreachable. Please check BACKEND_ORIGIN configuration.",
        }),
        {
          status: 503,
          headers: {
            "content-type": "application/json; charset=utf-8",
            "cache-control": "no-store",
          },
        }
      );
    }

    if (upstreamResponse.status === 402 || upstreamResponse.status >= 500) {
      const stale = await tryServeStale(
        edgeCache,
        cacheKey,
        rewrittenSameOrigin,
        backendOrigin,
        incomingUrl.origin
      );
      if (stale) return stale;
      if (upstreamResponse.status === 402) {
        return new Response(
          JSON.stringify({
            detail:
              "Upstream backend deployment is disabled by hosting provider (HTTP 402). Connect a live BACKEND_ORIGIN (e.g. Render/Railway) to restore API access.",
          }),
          {
            status: 503,
            headers: {
              "content-type": "application/json; charset=utf-8",
              "cache-control": "no-store",
            },
          }
        );
      }
    }

    const responseHeaders = new Headers(upstreamResponse.headers);
    if (cachePolicy) responseHeaders.set("x-cb-edge-cache", "MISS");
    rewriteCors(responseHeaders, rewrittenSameOrigin, backendOrigin, incomingUrl.origin);

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers: responseHeaders,
    });
  },
};
