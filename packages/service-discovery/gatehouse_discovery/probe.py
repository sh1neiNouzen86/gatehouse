from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

DEFAULT_ALLOW: list[str] = ['127.0.0.0/8', '100.64.0.0/10']
BLOCKED_NETWORK = ipaddress.ip_network('169.254.0.0/16')


@dataclass(frozen=True)
class ProbeResult:
    allowed: bool
    status_code: int | None = None
    reason: str = ''


def _networks(allow: list[str]) -> list:
    networks = []
    for entry in allow:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return networks


def _host_ips(host: str) -> list:
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        pass
    if host == 'localhost':
        return [ipaddress.ip_address('127.0.0.1')]
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError):
        return []
    ips = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        try:
            ip = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if ip not in ips:
            ips.append(ip)
    return ips


def probe_http(url: str, allow: list[str] | None = None, transport=None) -> ProbeResult:
    if allow is None:
        allow = list(DEFAULT_ALLOW)
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        return ProbeResult(allowed=False, reason='refused: scheme is not http(s)')
    host = parsed.hostname
    if not host:
        return ProbeResult(allowed=False, reason='refused: no host in URL')
    ips = _host_ips(host)
    if not ips:
        return ProbeResult(allowed=False, reason='refused: host could not be resolved')
    networks = _networks(allow)
    for ip in ips:
        if ip.version == 4 and ip in BLOCKED_NETWORK:
            return ProbeResult(allowed=False, reason='refused: link-local address 169.254.0.0/16')
        if not any(ip in network for network in networks):
            return ProbeResult(allowed=False, reason='refused: host is outside allowed networks')
    try:
        with httpx.Client(timeout=2.0, follow_redirects=False, transport=transport) as client:
            response = client.get(url)
    except httpx.HTTPError as exc:
        return ProbeResult(allowed=True, status_code=None, reason='request failed: ' + str(exc))
    return ProbeResult(allowed=True, status_code=response.status_code, reason='ok')
