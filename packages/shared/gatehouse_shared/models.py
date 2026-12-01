"""Shared plain types used by the API, the proxy engine, DNS providers and agents."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Access = Literal["private", "public", "public_auth"]
Ingress = Literal["tailscale", "tunnel", "direct"]

OWNER_MARKER = "managed-by=gatehouse"  # put in DNS record comments and generated file headers
ROUTE_PREFIX = "gh-"  # every Gatehouse-owned Traefik router/service/middleware name starts with this


@dataclass(frozen=True)
class RouteSpec:
    id: str  # stable id; router name is f"{ROUTE_PREFIX}{id}"
    hostname: str  # fully qualified, lowercase
    backend_url: str  # e.g. "http://100.64.0.10:8888"
    access: Access = "private"
    ingress: Ingress = "tailscale"
    tls: bool = True


@dataclass(frozen=True)
class Zone:
    id: str
    name: str  # e.g. "example.com"


@dataclass(frozen=True)
class DNSRecord:
    type: str  # "A" | "AAAA" | "CNAME" | "TXT"
    name: str  # fully qualified, e.g. "jupyter.example.com"
    content: str
    ttl: int = 300
    proxied: bool = False
    id: str | None = None  # provider-side id once it exists
    comment: str | None = None  # ownership marker, see OWNER_MARKER
