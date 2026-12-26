from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def _is_disallowed_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_safe_outbound_url(
    raw_url: str,
    *,
    require_https: bool = False,
    resolve_dns: bool = False,
) -> str:
    """Validate an outbound server-side URL to prevent SSRF against internal/metadata hosts."""
    url = (raw_url or "").strip()
    if not url:
        raise ValueError("Outbound URL is empty")

    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    allowed_schemes = ("https",) if require_https else ("https", "http")
    if scheme not in allowed_schemes:
        raise ValueError(f"Disallowed URL scheme: {scheme or 'missing'}")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("Outbound URL missing hostname")

    if parsed.username or parsed.password:
        raise ValueError("Outbound URL must not embed credentials")

    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
        or hostname == "metadata.google.internal"
    ):
        raise ValueError("Outbound URL points to a disallowed local/internal hostname")

    # Reject literal internal/reserved IP addresses directly
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if _is_disallowed_ip(ip_obj):
            raise ValueError("Outbound URL points to a disallowed IP range")
    except ValueError as exc:
        if "disallowed" in str(exc).lower():
            raise

    # Optionally resolve DNS and verify every resolved IP is globally routable
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(hostname, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError(f"Unable to resolve outbound host: {hostname}") from exc
        for info in infos:
            ip_str = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(ip_str)
            except ValueError:
                continue
            if _is_disallowed_ip(resolved_ip):
                raise ValueError("Outbound URL resolved to a disallowed internal IP address")

    return url
