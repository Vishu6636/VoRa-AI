"""SSRF defense for agent webhook URLs per SPEC.md §11.6."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlparse

from app.security.errors import AppError

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_METADATA_HOSTS = frozenset({"metadata.google.internal", "metadata"})


def is_ip_blocked(ip_str: str) -> bool:
    """Return True if an IPv4 or IPv6 address is non-public or unsafe."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    ):
        return True

    return isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NET


def default_dns_resolver(host: str, port: int) -> list[str]:
    """Resolve hostname to unique IP strings via OS getaddrinfo."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            ip = str(sockaddr[0]).split("%", 1)[0]
            if ip not in ips:
                ips.append(ip)
    return ips


def validate_webhook_url(
    raw_url: str,
    *,
    sim_agent_base_url: str = "",
    is_simulated: bool = False,
    resolver: Callable[[str, int], list[str]] = default_dns_resolver,
) -> tuple[str, list[str]]:
    """Validate webhook URL against SSRF rules and return (clean_url, resolved_ips)."""
    url = raw_url.strip()
    parsed = urlparse(url)

    if parsed.username or parsed.password:
        raise AppError(422, "ssrf_blocked", "Webhook URL must not include userinfo credentials")

    host = (parsed.hostname or "").strip().lower()
    if not host or len(host) > 253:
        raise AppError(422, "ssrf_blocked", "Webhook URL must contain a valid hostname")

    sim_parsed = urlparse(sim_agent_base_url.strip()) if sim_agent_base_url else None
    matches_sim_origin = (
        is_simulated
        and sim_parsed is not None
        and parsed.scheme == sim_parsed.scheme
        and parsed.netloc.lower() == sim_parsed.netloc.lower()
    )

    if not matches_sim_origin:
        if parsed.scheme != "https":
            raise AppError(422, "ssrf_blocked", "Webhook URL must use https")
        if host in _METADATA_HOSTS or host.endswith(".internal") or host == "localhost":
            raise AppError(422, "ssrf_blocked", "Webhook hostname is not permitted")

    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    # Direct IP literal check before DNS lookup
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        try:
            ips = resolver(host, port)
        except Exception as exc:
            raise AppError(
                422, "ssrf_blocked", f"Could not resolve webhook hostname: {host}"
            ) from exc

    if not ips:
        raise AppError(422, "ssrf_blocked", "Webhook hostname resolved to no addresses")

    if not matches_sim_origin:
        for ip in ips:
            if is_ip_blocked(ip):
                raise AppError(
                    422,
                    "ssrf_blocked",
                    "Webhook URL resolves to a blocked private or link-local IP address",
                )

    return url, ips
