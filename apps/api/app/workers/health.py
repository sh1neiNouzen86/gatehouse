from __future__ import annotations

import asyncio
import ipaddress
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app import audit
from app.spans import new_id, record_span
from app.config import get_settings
from app.db import get_engine
from app.models import ProbeSample, Service
from app.workers.probe_timing import probe_with_timing

logger = logging.getLogger(__name__)

ALLOW = ['127.0.0.0/8', '100.64.0.0/10']


def _allow() -> list[str]:
    """Loopback and Tailscale plus any GATEHOUSE_PROBE_ALLOW ranges (nothing wider than /8, never link-local)."""
    extra = []
    for entry in (get_settings().gatehouse_probe_allow or '').split(','):
        entry = entry.strip()
        if not entry:
            continue
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if network.version == 4 and network.prefixlen >= 8 and not network.overlaps(ipaddress.ip_network('169.254.0.0/16')):
            extra.append(str(network))
    return ALLOW + extra


MAX_SERVICES_PER_PASS = 200
MAX_CONCURRENT_PROBES = 16


@dataclass(frozen=True)
class _Snapshot:
    id: str
    protocol: str
    address: str
    port: int


async def _probe_one(snapshot: _Snapshot, allow: list[str], semaphore: asyncio.Semaphore):
    async with semaphore:
        return await asyncio.to_thread(probe_with_timing, f'{snapshot.protocol}://{snapshot.address}:{snapshot.port}/', allow)


async def _check_once() -> None:
    db = Session(bind=get_engine())
    try:
        snapshots = [
            _Snapshot(id=service.id, protocol=service.protocol, address=service.address, port=service.port)
            for service in (
                db.query(Service)
                .filter(Service.archived.is_(False), Service.protocol.in_(['http', 'https', 'tcp']))
                .limit(MAX_SERVICES_PER_PASS)
                .all()
            )
        ]
    finally:
        db.close()
    if not snapshots:
        return
    allow = _allow()
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_PROBES)
    results = await asyncio.gather(*(_probe_one(snapshot, allow, semaphore) for snapshot in snapshots), return_exceptions=True)
    db = Session(bind=get_engine())
    try:
        for snapshot, result in zip(snapshots, results):
            if isinstance(result, BaseException):
                if isinstance(result, Exception):
                    logger.error('health check failed for service %s', snapshot.id, exc_info=result)
                    continue
                raise result
            if not result.allowed:
                continue
            try:
                service = db.query(Service).filter(Service.id == snapshot.id, Service.archived.is_(False)).first()
                if service is None:
                    continue
                url = f'{snapshot.protocol}://{snapshot.address}:{snapshot.port}/'
                at = datetime.now(timezone.utc)
                db.add(ProbeSample(service_id=service.id, at=at, up=result.up, status_code=result.status_code, total_ms=result.total_ms, connect_ms=result.connect_ms, tls_ms=result.tls_ms, ttfb_ms=result.ttfb_ms, error=result.error))
                trace_id = new_id()
                root_status = 'ok' if result.up else 'error'
                attrs = {'url': url, 'status_code': result.status_code, 'error': result.error}
                root_id = record_span(db, trace_id, 'probe ' + service.name, 'probe', at, result.total_ms or 0.0, status=root_status, service_id=service.id, attrs=attrs)
                record_span(db, trace_id, 'connect', 'phase', at, result.connect_ms or 0.0, status='ok' if result.connect_ms is not None else 'error', parent_id=root_id, service_id=service.id)
                if service.protocol == 'https':
                    record_span(db, trace_id, 'tls', 'phase', at + timedelta(milliseconds=result.connect_ms or 0.0), result.tls_ms or 0.0, status='ok' if result.tls_ms is not None else 'error', parent_id=root_id, service_id=service.id)
                if service.protocol != 'tcp':
                    record_span(db, trace_id, 'ttfb', 'phase', at + timedelta(milliseconds=(result.connect_ms or 0.0) + (result.tls_ms or 0.0)), result.ttfb_ms or 0.0, status='ok' if result.ttfb_ms is not None else 'error', parent_id=root_id, service_id=service.id)
                if result.up:
                    new_health = 'healthy'
                else:
                    new_health = 'unhealthy'
                if new_health != service.health:
                    old_health = service.health
                    service.health = new_health
                    audit.record(db, 'system', 'service.health_changed', 'service', service.id, {'old': old_health, 'new': new_health, 'name': service.name})
                db.commit()
            except Exception:
                logger.exception('health check failed for service %s', snapshot.id)
                db.rollback()
    finally:
        db.close()


async def run_health_loop(stop: asyncio.Event, interval: float = 30.0) -> None:
    while not stop.is_set():
        try:
            await _check_once()
        except Exception:
            logger.exception('health loop pass failed')
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
