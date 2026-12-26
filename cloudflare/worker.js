const DEFAULT_BACKEND_ORIGIN = "https://collegebites-api.onrender.com";

const isBackendPath = (path) =>
  path === "/health" ||
  path === "/openapi.json" ||
  ["/api/", "/health/", "/docs", "/redoc"].some((prefix) => path.startsWith(prefix));

function isPublicCacheableGet(method, pathname, headers) {
  if (method !== "GET") return false;
  if (headers.get("authorization") || headers.get("cookie")) return false;
  if (pathname === "/api/v1/canteens" || pathname.startsWith("/api/v1/canteens/")) return true;
  if (pathname.startsWith("/api/v1/menus/")) return true;
  if (pathname.startsWith("/api/v1/kiosk/recommendations/")) return true;
  if (pathname === "/api/v1/promotions") return true;
  if (pathname === "/api/v1/notifications/announcements") return true;
  if (pathname.startsWith("/api/v1/orders/slots/")) return true;
  if (pathname === "/api/v1/pickup/public-board" || pathname === "/api/v1/board") return true;
  if (
    pathname === "/api/v1/campus-intelligence/crowd/live" ||
    pathname === "/api/v1/campus-intelligence/seating"
  ) {
    return true;
  }
  return false;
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
    const cacheable = isPublicCacheableGet(method, incomingUrl.pathname, request.headers);
    const edgeCache = cacheable ? getEdgeCache() : null;
    const cacheKey = cacheable
      ? new Request(`${incomingUrl.origin}${incomingUrl.pathname}${incomingUrl.search}`, { method: "GET" })
      : null;
    const timeoutMs = cacheable ? 15000 : 45000;

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    let upstreamResponse;
    try {
      upstreamResponse = await fetch(targetUrl.toString(), {
        method,
        headers,
        body: hasBody ? request.body : undefined,
        redirect: "manual",
        signal: controller.signal,
      });
    } catch {
      clearTimeout(timer);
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
    } finally {
      clearTimeout(timer);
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

    const contentType = (upstreamResponse.headers.get("content-type") || "").toLowerCase();
    if (edgeCache && cacheKey && upstreamResponse.status === 200 && contentType.includes("application/json")) {
      try {
        const cacheHeaders = new Headers(upstreamResponse.headers);
        cacheHeaders.set("cache-control", "public, max-age=86400");
        cacheHeaders.set("x-cb-edge-cached-at", new Date().toISOString());
        cacheHeaders.delete("set-cookie");
        const toCache = new Response(upstreamResponse.clone().body, {
          status: 200,
          statusText: "OK",
          headers: cacheHeaders,
        });
        const putPromise = edgeCache.put(cacheKey, toCache).catch(() => {});
        if (ctx && typeof ctx.waitUntil === "function") {
          ctx.waitUntil(putPromise);
        }
      } catch {
        // Ignore edge cache write failures
      }
    }

    const responseHeaders = new Headers(upstreamResponse.headers);
    rewriteCors(responseHeaders, rewrittenSameOrigin, backendOrigin, incomingUrl.origin);

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers: responseHeaders,
    });
  },
};
