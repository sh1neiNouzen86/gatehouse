"""Certificate check by connecting to the host. Read-only and never raises."""
from __future__ import annotations

import socket
import ssl
import time
from dataclasses import dataclass


@dataclass
class CertStatus:
    host: str
    port: int
    not_after: str = ""
    days_left: float | None = None
    error: str = ""


def check_certificate(host: str, port: int = 443, timeout: float = 3.0) -> CertStatus:
    status = CertStatus(host=host, port=port)
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                cert = tls.getpeercert()
        status.not_after = cert.get("notAfter", "")
        status.days_left = round((ssl.cert_time_to_seconds(status.not_after) - time.time()) / 86400, 1)
    except Exception as exc:  # network and TLS failures become a message, never an exception
        status.error = f"{exc.__class__.__name__}: {exc}"
    return status
