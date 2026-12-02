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
    # Everything below has a default so a plain HTTP route needs nothing extra. app/plan.py fills it per deployment.
    protocol: str = "http"  # "http", or "tcp" for a TLS passthrough-by-name route (backend_url "tcp://host:port")
    entrypoint: str = ""  # proxy entry point; empty means "websecure" with tls and "web" without
    cert_resolver: str | None = None  # None: the default resolver for the access level; "": name no resolver
    allow_cidrs: tuple[str, ...] = ()  # private routes: allowed sources; empty means the tailnet range
    host_header: str = ""  # Host sent to the backend instead of the public hostname
    skip_tls_verify: bool = False  # the backend speaks HTTPS with a certificate nothing signed
    users_file: str = ""  # file mode public_auth: path of the users file as the proxy sees it
    own_tls: bool = False  # use a TLS option of Gatehouse's own instead of the proxy's default one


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
