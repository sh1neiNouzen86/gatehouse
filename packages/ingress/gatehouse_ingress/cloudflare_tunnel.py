"""Cloudflare Tunnel inspection. READ-ONLY: never writes a file and never calls the Cloudflare API."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import yaml


@dataclass
class TunnelState:
    status: str  # VERIFIED | BLOCKED | FAILED
    reason: str = ""
    tunnel: str = ""
    rules: list[dict] = field(default_factory=list)


def inspect_tunnel(config_path: str | None) -> TunnelState:
    if not config_path:
        return TunnelState(status="BLOCKED", reason="cloudflared config not available on this machine")
    if not os.path.isfile(config_path):
        return TunnelState(status="BLOCKED", reason=f"cloudflared config not found at {config_path}")
    try:
        with open(config_path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except (OSError, yaml.YAMLError) as exc:
        return TunnelState(status="FAILED", reason=f"could not read cloudflared config: {exc.__class__.__name__}")
    rules = []
    for item in data.get("ingress") or []:
        if isinstance(item, dict):
            rules.append({"hostname": str(item.get("hostname") or ""), "service": str(item.get("service") or "")})
    return TunnelState(status="VERIFIED", tunnel=str(data.get("tunnel") or ""), rules=rules)


def hostname_conflicts(state: TunnelState, hostnames: list[str]) -> list[str]:
    """Hostnames the tunnel already routes. Gatehouse must not publish these itself."""
    routed = {rule["hostname"].lower() for rule in state.rules if rule["hostname"]}
    return [name for name in hostnames if name.lower() in routed]
