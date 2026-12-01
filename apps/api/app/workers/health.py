from __future__ import annotations

import asyncio
import ipaddress
import logging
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


async def _check_once() -> None:
    db = Session(bind=get_engine())
    try:
        services = (
            db.query(Service)
            .filter(Service.archived.is_(False), Service.protocol.in_(['http', 'https', 'tcp']))
            .limit(MAX_SERVICES_PER_PASS)
            .all()
        )
        for service in services:
            try:
                url = f'{service.protocol}://{service.address}:{service.port}/'
                result = await asyncio.to_thread(probe_with_timing, url, _allow())
                if not result.allowed:
                    continue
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
                logger.exception('health check failed for service %s', service.id)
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
