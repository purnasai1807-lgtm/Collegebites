from uuid import uuid4

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings


class SecurityHeadersMiddleware:
    """Pure ASGI middleware attaching security headers and unified correlation ID with zero body buffering."""

    _STATIC_HEADERS: tuple[tuple[bytes, bytes], ...] = (
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"strict-origin-when-cross-origin"),
        (b"permissions-policy", b"camera=(self), microphone=(), geolocation=()"),
        (b"x-permitted-cross-domain-policies", b"none"),
        (b"cross-origin-opener-policy", b"same-origin-allow-popups"),
        (b"cross-origin-resource-policy", b"same-site"),
    )
    _API_CSP_HEADER: tuple[bytes, bytes] = (
        b"content-security-policy",
        b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    )
    _HSTS_HEADER: tuple[bytes, bytes] = (
        b"strict-transport-security",
        b"max-age=31536000; includeSubDomains",
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Reuse the canonical request_id established by RequestObservabilityMiddleware when present
        state_rid = (scope.get("state") or {}).get("request_id")
        request_id: bytes | None = state_rid.encode("ascii") if isinstance(state_rid, str) and state_rid else None
        forwarded_proto = b""
        for key, value in scope.get("headers") or ():
            kl = key.lower()
            if request_id is None and kl == b"x-request-id" and value:
                request_id = value
            elif kl == b"x-forwarded-proto":
                forwarded_proto = value.lower()
        if request_id is None:
            request_id = uuid4().hex[:16].encode("ascii")

        path = scope.get("path") or ""
        is_api_path = path.startswith("/api/")
        is_https = scope.get("scheme") == "https" or forwarded_proto == b"https" or settings.is_production

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                has_rid = False
                has_cc = False
                has_csp = False
                has_hsts = False
                for k, _ in headers:
                    kl = k.lower()
                    if kl == b"x-request-id":
                        has_rid = True
                    elif kl == b"cache-control":
                        has_cc = True
                    elif kl == b"content-security-policy":
                        has_csp = True
                    elif kl == b"strict-transport-security":
                        has_hsts = True
                if not has_rid:
                    headers.append((b"x-request-id", request_id))
                # Safe default: never allow Vercel Edge or intermediate proxies to publicly cache API
                # responses unless a public route explicitly opts in with its own Cache-Control header.
                if is_api_path and not has_cc:
                    headers.append((b"cache-control", b"private, no-store"))
                if is_api_path and not has_csp:
                    headers.append(self._API_CSP_HEADER)
                if is_https and not has_hsts:
                    headers.append(self._HSTS_HEADER)
                headers.extend(self._STATIC_HEADERS)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_wrapper)
