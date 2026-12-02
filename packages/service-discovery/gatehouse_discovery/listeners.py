from __future__ import annotations

import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class Listener:
    address: str
    port: int
    process: str


def parse_ss(text: str) -> list[Listener]:
    listeners: list[Listener] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        if parts[0] != 'LISTEN':
            continue
        local = parts[3]
        if ':' not in local:
            continue
        address, port_text = local.rsplit(':', 1)
        try:
            port = int(port_text)
        except ValueError:
            continue
        process = 'unknown'
        for part in parts[4:]:
            if part.startswith('users:(('):
                q = chr(34)
                process = part[len('users:(('):].split(',')[0].strip(q) or 'unknown'
                break
        listeners.append(Listener(address=address, port=port, process=process))
    return listeners


def collect_listeners() -> tuple[list[Listener], str | None]:
    try:
        result = subprocess.run(['ss', '-lntpH'], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], 'ss command failed: ' + str(exc)
    if result.returncode != 0:
        detail = result.stderr.strip()
        warning = 'ss command failed'
        if detail:
            warning = warning + ': ' + detail
        return [], warning
    return parse_ss(result.stdout), None
