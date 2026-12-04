"""SSRF guard for user-supplied MCP server URLs."""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit

from app.core.config import env_bool, is_production


class UnsafeUrl(ValueError):
    """The URL is not allowed as an MCP server address."""


@dataclass(frozen=True)
class ResolvedTarget:
    scheme: str
    host: str
    port: int
    path: str          # path + query, ready to append to the pinned origin
    ips: tuple[str, ...]


def private_hosts_allowed() -> bool:
    # Defence in depth: even if startup validation was bypassed, production never relaxes the SSRF guard.
    return env_bool("MCP_ALLOW_PRIVATE_HOSTS", False) and not is_production()


def _is_public(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_global) and not (ip.is_multicast or ip.is_unspecified or ip.is_loopback or ip.is_link_local)


def _default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [info[4][0] for info in infos]


def check_url(url: str, resolver: Callable[[str, int], list[str]] | None = None, allow_private: bool | None = None) -> ResolvedTarget:
    """Validate the URL and resolve it."""
    if allow_private is None:
        allow_private = private_hosts_allowed()
    elif allow_private:
        allow_private = private_hosts_allowed()
    try:
        parts = urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError as exc:
        raise UnsafeUrl("The server URL is not valid.") from exc
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise UnsafeUrl("The server URL must start with https://")
    if parts.scheme == "http" and not allow_private:
        raise UnsafeUrl("The server URL must use https://")
    if parts.username or parts.password:
        raise UnsafeUrl("Do not put credentials in the URL; use the token field.")
    host = parts.hostname.lower()
    port = port or (443 if parts.scheme == "https" else 80)

    try:
        literal = ipaddress.ip_address(host)
        addresses = [str(literal)]
    except ValueError:
        try:
            addresses = (resolver or _default_resolver)(host, port)
        except OSError as exc:
            raise UnsafeUrl("The server address could not be resolved.") from exc
    if not addresses:
        raise UnsafeUrl("The server address could not be resolved.")
    if not allow_private:
        for address in addresses:
            try:
                public = _is_public(ipaddress.ip_address(address))
            except ValueError:
                public = False
            if not public:
                raise UnsafeUrl("That address points to a private or internal network, which is not allowed.")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return ResolvedTarget(parts.scheme, host, port, path, tuple(dict.fromkeys(addresses)))
