const DEFAULT_BACKEND_ORIGIN = "https://collegebites-smart-campus.vercel.app";

export async function proxyToBackend(context) {
  const { request, env } = context;
  const incomingUrl = new URL(request.url);
  const backendOrigin = String(env.BACKEND_ORIGIN || DEFAULT_BACKEND_ORIGIN).replace(/\/+$/, "");
  const targetUrl = new URL(`${incomingUrl.pathname}${incomingUrl.search}`, backendOrigin);

  const headers = new Headers(request.headers);
  headers.delete("host");

  const ip = request.headers.get("cf-connecting-ip");
  if (ip) headers.set("x-forwarded-for", ip);
  headers.set("x-forwarded-proto", "https");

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

  let upstreamResponse;
  try {
    upstreamResponse = await fetch(targetUrl.toString(), {
      method,
      headers,
      body: hasBody ? request.body : undefined,
      redirect: "manual",
    });
  } catch {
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
}
