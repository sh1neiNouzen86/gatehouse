"""Tailscale ingress. Builds the commands a person would run; nothing here executes anything."""
from __future__ import annotations


def serve_plan(https_port: str, backend_url: str) -> list[str]:
    """Commands to publish `backend_url` privately on this node's tailnet name over HTTPS."""
    port = str(https_port).strip() or "443"
    return [
        f"tailscale serve --bg --https={port} {backend_url}",
        "tailscale serve status",
    ]


def funnel_warning() -> str:
    return (
        "Tailscale Funnel makes a service public, but only on *.ts.net names and a small set of ports "
        "(443, 8443, 10000). It cannot serve your own domain, so Gatehouse does not use it for domain publishing."
    )
