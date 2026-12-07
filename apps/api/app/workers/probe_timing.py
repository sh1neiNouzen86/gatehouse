from __future__ import annotations

import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True)
class ProbeTiming:
    allowed: bool
    up: bool
    status_code: int | None = None
    total_ms: float | None = None
    connect_ms: float | None = None
    tls_ms: float | None = None
    ttfb_ms: float | None = None
    error: str = ''


def _short_error(exc: Exception) -> str:
    if isinstance(exc, socket.timeout) or isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, ConnectionRefusedError):
        return 'connection refused'
    if isinstance(exc, socket.gaierror):
        return 'dns resolution failed'
    if isinstance(exc, ssl.SSLError):
        return 'tls error'
    if isinstance(exc, ConnectionResetError):
        return 'connection reset'
    if isinstance(exc, OSError):
        return 'connection failed'
    return 'probe failed'


def _networks(allow: list[str]) -> list:
    networks = []
    for entry in allow:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return networks


def _resolve(host: str) -> list:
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


def _unmap(ip):
    """An IPv4-mapped IPv6 address (::ffff:a.b.c.d) is checked, and connected to, as the IPv4 address it wraps."""
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _probe_tcp(ip: str, port: int, timeout: float) -> ProbeTiming:
    start = time.monotonic()
    try:
        sock = socket.create_connection((ip, port), timeout=timeout)
    except Exception as exc:
        return ProbeTiming(allowed=True, up=False, total_ms=(time.monotonic() - start) * 1000.0, error=_short_error(exc))
    elapsed = (time.monotonic() - start) * 1000.0
    try:
        sock.close()
    except OSError:
        pass
    return ProbeTiming(allowed=True, up=True, total_ms=elapsed, connect_ms=elapsed)


def probe_with_timing(url: str, allow: list[str], timeout: float = 5.0, host_header: str = '', verify_tls: bool = False) -> ProbeTiming:
    """host_header: the Host to send instead of the address in the URL. verify_tls: fail on a certificate that does not verify."""
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https', 'tcp'):
        return ProbeTiming(allowed=False, up=False, error='refused: scheme is not http(s) or tcp')
    host = parsed.hostname or ''
    if not host:
        return ProbeTiming(allowed=False, up=False, error='refused: no host in URL')
    ips = [_unmap(ip) for ip in _resolve(host)]
    if not ips:
        return ProbeTiming(allowed=False, up=False, error='refused: host could not be resolved')
    networks = _networks(allow)
    for ip in ips:
        if ip.is_link_local:
            return ProbeTiming(allowed=False, up=False, error='refused: link-local address')
        if not any(ip in network for network in networks):
            return ProbeTiming(allowed=False, up=False, error='refused: host is outside allowed networks')
    ip = ips[0]
    if parsed.scheme == 'tcp':
        if not parsed.port:
            return ProbeTiming(allowed=False, up=False, error='refused: tcp probe needs a port')
        return _probe_tcp(str(ip), parsed.port, timeout)
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    path = parsed.path or '/'
    if parsed.query:
        path = path + '?' + parsed.query
    start = time.monotonic()
    connect_ms = None
    tls_ms = None
    ttfb_ms = None
    status_code = None
    error = ''
    sock = None
    try:
        sock = socket.create_connection((str(ip), port), timeout=timeout)
        connect_ms = (time.monotonic() - start) * 1000.0
        sock.settimeout(timeout)
        if parsed.scheme == 'https':
            tls_start = time.monotonic()
            context = ssl.create_default_context()
            if not verify_tls:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            sock = context.wrap_socket(sock, server_hostname=host)
            tls_ms = (time.monotonic() - tls_start) * 1000.0
        request_start = time.monotonic()
        crlf = chr(13) + chr(10)
        lines = ['GET ' + path + ' HTTP/1.1', 'Host: ' + (host_header or parsed.netloc or host), 'User-Agent: gatehouse-probe', 'Accept: */*', 'Connection: close', '', '']
        sock.sendall(crlf.join(lines).encode('ascii', 'ignore'))
        header_end = (crlf + crlf).encode('ascii')
        buf = b''
        while header_end not in buf:
            chunk = sock.recv(4096)
            if ttfb_ms is None:
                ttfb_ms = (time.monotonic() - request_start) * 1000.0
            if not chunk:
                error = 'empty response'
                break
            buf += chunk
            if len(buf) > 16384:
                break
        if not error:
            text = buf.decode('ascii', 'ignore')
            first = text.splitlines()[0] if text.splitlines() else ''
            parts = first.split()
            if len(parts) >= 2 and parts[1].isdigit():
                status_code = int(parts[1])
            else:
                error = 'invalid response'
    except Exception as exc:
        error = _short_error(exc)
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    total_ms = (time.monotonic() - start) * 1000.0
    up = status_code is not None and status_code < 500
    return ProbeTiming(allowed=True, up=up, status_code=status_code, total_ms=total_ms, connect_ms=connect_ms, tls_ms=tls_ms, ttfb_ms=ttfb_ms, error=error)
