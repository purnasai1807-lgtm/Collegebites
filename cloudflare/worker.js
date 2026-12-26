const DEFAULT_BACKEND_ORIGIN = "https://collegebites-smart-campus.vercel.app";

const isBackendPath = (path) =>
  path === "/health" ||
  path === "/openapi.json" ||
  ["/api/", "/health/", "/docs", "/redoc"].some((prefix) => path.startsWith(prefix));

export default {
  async fetch(request, env) {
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

    const upstreamResponse = await fetch(targetUrl.toString(), {
      method,
      headers,
      body: hasBody ? request.body : undefined,
      redirect: "manual",
    });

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

    const responseHeaders = new Headers(upstreamResponse.headers);
    const allowOrigin = responseHeaders.get("access-control-allow-origin");
    if (rewrittenSameOrigin && allowOrigin === backendOrigin) {
      responseHeaders.set("access-control-allow-origin", incomingUrl.origin);
    }

    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      statusText: upstreamResponse.statusText,
      headers: responseHeaders,
    });
  },
};
