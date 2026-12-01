from __future__ import annotations

from gatehouse_shared.classify import classify

from .docker import DockerService
from .listeners import Listener


def _record(name: str, port: int, source: str) -> dict:
    classification, reason = classify(name, port, 'tcp')
    return {'name': name, 'port': port, 'protocol': 'tcp', 'source': source, 'classification': classification, 'classification_reason': reason}


def build_inventory(listeners: list[Listener], docker_services: list[DockerService]) -> list[dict]:
    records: list[dict] = []
    seen: set[tuple[str, int, str]] = set()
    for listener in listeners:
        record = _record(listener.process, listener.port, 'process')
        key = (record['name'], record['port'], record['source'])
        if key in seen:
            continue
        seen.add(key)
        records.append(record)
    for service in docker_services:
        for port in service.ports:
            record = _record(service.name, port, 'docker')
            key = (record['name'], record['port'], record['source'])
            if key in seen:
                continue
            seen.add(key)
            records.append(record)
    return records
