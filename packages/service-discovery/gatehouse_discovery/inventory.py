from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from gatehouse_shared.classify import classify

from .docker import DockerService
from .listeners import Listener


def _record(name: str, port: int, source: str, protocol: str = 'tcp') -> dict:
    classification, reason = classify(name, port, protocol)
    return {'name': name, 'port': port, 'protocol': protocol, 'source': source, 'classification': classification, 'classification_reason': reason}


def _safe_detect(detect, name: str, port: int, address: str) -> str:
    try:
        result = detect(name, port, address)
    except Exception:
        return 'tcp'
    if result not in ('http', 'https', 'tcp'):
        return 'tcp'
    return result


def build_inventory(listeners: list[Listener], docker_services: list[DockerService], detect=None) -> list[dict]:
    items: list[tuple[str, int, str, str]] = []
    for listener in listeners:
        items.append((listener.process, listener.port, 'process', listener.address))
    for service in docker_services:
        for port in service.ports:
            items.append((service.name, port, 'docker', '127.0.0.1'))
    protocols: list[str] = ['tcp'] * len(items)
    if detect is not None:
        keys: list[tuple[str, int, str]] = []
        seen_keys: set[tuple[str, int, str]] = set()
        for name, port, _source, address in items:
            key = (name, port, address)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            keys.append(key)
        found: dict[tuple[str, int, str], str] = {}
        probe_keys = keys[:200]
        if probe_keys:
            with ThreadPoolExecutor(max_workers=16) as executor:
                futures = [executor.submit(_safe_detect, detect, name, port, address) for name, port, address in probe_keys]
                for key, future in zip(probe_keys, futures):
                    found[key] = future.result()
        for index, (name, port, _source, address) in enumerate(items):
            protocols[index] = found.get((name, port, address), 'tcp')
    records: list[dict] = []
    seen: set[tuple[str, int, str]] = set()
    for (name, port, source, _address), protocol in zip(items, protocols):
        record = _record(name, port, source, protocol)
        key = (record['name'], record['port'], record['source'])
        if key in seen:
            continue
        seen.add(key)
        records.append(record)
    return records
