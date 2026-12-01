from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DockerService:
    name: str
    image: str
    ports: list[int] = field(default_factory=list)


def _parse_ports(ports_text: str) -> list[int]:
    ports: list[int] = []
    if not ports_text:
        return ports
    for chunk in ports_text.split(','):
        chunk = chunk.strip()
        if '->' not in chunk:
            continue
        left = chunk.split('->', 1)[0].strip()
        if ':' not in left:
            continue
        host_port_text = left.rsplit(':', 1)[1].strip()
        try:
            host_port = int(host_port_text)
        except ValueError:
            continue
        if host_port not in ports:
            ports.append(host_port)
    return ports


def parse_docker_ps(text: str) -> list[DockerService]:
    services: list[DockerService] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        if not isinstance(raw, dict):
            continue
        name = str(raw.get('Names') or raw.get('Name') or '')
        image = str(raw.get('Image') or '')
        ports = _parse_ports(str(raw.get('Ports') or ''))
        services.append(DockerService(name=name, image=image, ports=ports))
    return services


def collect_docker() -> tuple[list[DockerService], str | None]:
    try:
        result = subprocess.run(['docker', 'ps', '--format', '{{json .}}'], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], 'docker unavailable: ' + str(exc)
    if result.returncode != 0:
        detail = result.stderr.strip()
        warning = 'docker unavailable: daemon unreachable or permission denied'
        if detail:
            warning = warning + ': ' + detail
        return [], warning
    return parse_docker_ps(result.stdout), None
