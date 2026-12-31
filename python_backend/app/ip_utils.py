"""Helpers for recording the client address observed by the server.

Addresses are only trusted from forwarding headers when the direct peer is in
the explicitly configured ``CHATAPP_TRUSTED_PROXIES`` list (comma-separated IPs
or CIDRs).  A direct client cannot spoof its recorded address by sending
``X-Forwarded-For``/``CF-Connecting-IP`` headers.  With no trusted proxies the
direct peer address is used, if it is a valid IP.
"""
from __future__ import annotations

import ipaddress
import logging
import os
from typing import Iterable, Mapping

FORWARDED_HEADERS = ("cf-connecting-ip", "x-forwarded-for", "x-real-ip")
TRUSTED_PROXIES_ENV = "CHATAPP_TRUSTED_PROXIES"
logger = logging.getLogger("chatapp.ip")

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def _clean_ip(value: str) -> str:
    value = (value or "").strip().strip('"')
    if not value:
        return ""

    # [2001:db8::1]:1234
    if value.startswith("["):
        value = value[1:].split("]", 1)[0]
    elif value.count(":") == 1 and "." in value:
        # 203.0.113.5:1234
        host, _, port = value.rpartition(":")
        if port.isdigit():
            value = host

    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return ""


def normalize_ip(value: str) -> tuple[str, str]:
    """Return ``(ipv4, ipv6)`` for a single address string."""
    cleaned = _clean_ip(value)
    if not cleaned:
        return "", ""
    ip = ipaddress.ip_address(cleaned)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return str(ip.ipv4_mapped), ""
    if ip.version == 4:
        return str(ip), ""
    return "", str(ip)


def parse_trusted_proxies(raw: str | Iterable[str] | None = None) -> list[Network]:
    """Parse CHATAPP_TRUSTED_PROXIES. Invalid entries fail closed (ignored)."""
    if raw is None:
        raw = os.environ.get(TRUSTED_PROXIES_ENV, "")
    entries = raw.split(",") if isinstance(raw, str) else list(raw)
    networks: list[Network] = []
    for entry in entries:
        text = str(entry or "").strip()
        if not text:
            continue
        if text == "*":
            logger.warning("CHATAPP_TRUSTED_PROXIES wildcard '*' is ignored; list explicit IPs/CIDRs")
            continue
        try:
            networks.append(ipaddress.ip_network(text, strict=False))
        except ValueError:
            logger.warning("CHATAPP_TRUSTED_PROXIES entry %r is invalid and ignored", text[:64])
    return networks


def _parse_ip(value: str):
    cleaned = _clean_ip(value)
    if not cleaned:
        return None
    return ipaddress.ip_address(cleaned)


def _is_trusted_proxy(value: str, networks: list[Network]) -> bool:
    addr = _parse_ip(value)
    if addr is None:
        return False
    return any(addr in network for network in networks)


def extract_ips(
    headers: Mapping[str, str] | None,
    peer: str = "",
    trusted_proxies: list[Network] | None = None,
) -> tuple[str, str]:
    """Extract the observed IPv4/IPv6 address without trusting direct clients.

    Forwarding headers are considered only when ``peer`` is a configured
    trusted proxy.  For X-Forwarded-For the chain is walked right-to-left,
    skipping trusted proxy hops, so client-supplied prefixes cannot be selected.
    """
    if not peer:
        return "", ""
    networks = parse_trusted_proxies() if trusted_proxies is None else trusted_proxies
    peer_clean = _clean_ip(peer)
    if not peer_clean:
        return "", ""
    if not _is_trusted_proxy(peer_clean, networks):
        return normalize_ip(peer_clean)

    header_map = headers or {}
    candidates: list[str] = []

    def header(name: str) -> str:
        value = header_map.get(name, "")
        if not value:
            # Accommodate case-insensitive plain mappings in tests/callers.
            lname = name.lower()
            for key, item in header_map.items():
                if str(key).lower() == lname:
                    return str(item or "")
        return str(value or "")

    cf_value = header("cf-connecting-ip").strip()
    if cf_value:
        candidates.append(cf_value)

    xff_value = header("x-forwarded-for")
    if xff_value:
        forwarded = [part.strip() for part in xff_value.split(",") if part.strip()]
        selected = ""
        for part in reversed(forwarded):
            addr = _parse_ip(part)
            if addr is None:
                continue
            if any(addr in network for network in networks):
                continue
            selected = part
            break
        if not selected and forwarded:
            selected = forwarded[0]
        if selected:
            candidates.append(selected)

    real_ip = header("x-real-ip").strip()
    if real_ip:
        candidates.append(real_ip)

    # Only fall back to the proxy peer itself when no client address header was
    # available; never store the proxy loopback alongside the real client IP.
    if not candidates:
        candidates.append(peer_clean)

    ipv4 = ""
    ipv6 = ""
    for candidate in candidates:
        found_v4, found_v6 = normalize_ip(candidate)
        if found_v4 and not ipv4:
            ipv4 = found_v4
        if found_v6 and not ipv6:
            ipv6 = found_v6
        if ipv4 and ipv6:
            break
    return ipv4, ipv6


def capture_user_ip(db, user, headers: Mapping[str, str], peer: str = "") -> bool:
    """Store server-observed addresses on ``user``. Returns True if recorded."""
    from . import models

    ipv4, ipv6 = extract_ips(headers, peer)
    if not ipv4 and not ipv6:
        return False

    if ipv4:
        user.ipv4 = ipv4
    if ipv6:
        user.ipv6 = ipv6
    user.ip_last_seen = models.utcnow()
    user.ip_source = "server"
    db.commit()
    return True
