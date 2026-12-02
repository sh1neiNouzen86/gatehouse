from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TailNode:
    hostname: str
    ips: list[str] = field(default_factory=list)
    os: str = ''
    online: bool = False
    last_seen: str = ''


def _node_from_raw(raw: dict) -> TailNode:
    hostname = str(raw.get('HostName') or '')
    if not hostname:
        dns_name = str(raw.get('DNSName') or '')
        hostname = dns_name.rstrip('.').split('.')[0] if dns_name else ''
    ips = [str(ip) for ip in (raw.get('TailscaleIPs') or [])]
    return TailNode(hostname=hostname, ips=ips, os=str(raw.get('OS') or ''), online=bool(raw.get('Online')), last_seen=str(raw.get('LastSeen') or ''))


def parse_tailscale_status(json_text: str) -> list[TailNode]:
    data = json.loads(json_text)
    nodes: list[TailNode] = []
    self_raw = data.get('Self')
    if isinstance(self_raw, dict):
        nodes.append(_node_from_raw(self_raw))
    peers = data.get('Peer') or {}
    if isinstance(peers, dict):
        for key in sorted(peers):
            raw = peers[key]
            if isinstance(raw, dict):
                nodes.append(_node_from_raw(raw))
    return nodes


def collect_tailnet() -> tuple[list[TailNode], str | None]:
    try:
        result = subprocess.run(['tailscale', 'status', '--json'], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], 'tailscale command failed: ' + str(exc)
    if result.returncode != 0:
        detail = result.stderr.strip()
        warning = 'tailscale status failed'
        if detail:
            warning = warning + ': ' + detail
        return [], warning
    try:
        return parse_tailscale_status(result.stdout), None
    except ValueError as exc:
        return [], 'tailscale status output was not valid JSON: ' + str(exc)


def self_tailnet_ip() -> str | None:
    """This machine's tailnet IPv4 address, or None when Tailscale is not there to ask."""
    try:
        result = subprocess.run(['tailscale', 'ip', '-4'], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return next((line.strip() for line in result.stdout.splitlines() if line.strip()), None)
