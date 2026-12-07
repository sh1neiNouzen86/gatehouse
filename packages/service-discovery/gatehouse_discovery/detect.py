'''Detect whether a local service speaks HTTP or HTTPS.'''
from __future__ import annotations

import ipaddress
import socket
import ssl

from gatehouse_shared.classify import classify

_WILDCARDS = frozenset(['', '0.0.0.0', '*', '::', '[::]'])


def _request(host: str) -> bytes:
    crlf = chr(13) + chr(10)
    text = 'HEAD / HTTP/1.1' + crlf + 'Host: ' + host + crlf + 'Connection: close' + crlf + crlf
    return text.encode()


def _target(address) -> str | None:
    if not isinstance(address, str):
        return None
    text = address.strip()
    if text in _WILDCARDS:
        return '127.0.0.1'
    if text.startswith('[') and text.endswith(']'):
        text = text[1:-1]
    if '%' in text:
        text = text.split('%', 1)[0]
    if text in _WILDCARDS:
        return '127.0.0.1'
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if ip.is_link_local:
        return None
    return str(ip)


def _try_tls(host: str, port: int, timeout: float) -> bool:
    raw = None
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        wrapped = context.wrap_socket(raw, server_hostname=None)
        try:
            wrapped.settimeout(timeout)
            wrapped.sendall(_request(host))
            data = wrapped.recv(64)
            return data.startswith(b'HTTP/')
        finally:
            wrapped.close()
    except Exception:
        return False
    finally:
        if raw is not None:
            try:
                raw.close()
            except Exception:
                pass


def _try_plain(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.sendall(_request(host))
            data = sock.recv(64)
            return data.startswith(b'HTTP/')
    except Exception:
        return False


def detect_protocol(name, port, address, timeout=0.7) -> str:
    try:
        classification, _reason = classify(name, port, 'tcp')
    except Exception:
        return 'tcp'
    if classification == 'sensitive':
        return 'tcp'
    host = _target(address)
    if host is None:
        return 'tcp'
    try:
        if _try_tls(host, port, timeout):
            return 'https'
        if _try_plain(host, port, timeout):
            return 'http'
    except Exception:
        return 'tcp'
    return 'tcp'
