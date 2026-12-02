"""Keep direct public DNS records pointing at this network's current public address.

Runs only with real DNS switched on and a public entrypoint configured, and only touches records an ACTIVE deployment wrote.
"""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy.orm import Session

from app import audit, dns_records
from app.config import get_settings
from app.db import get_engine
from app.deploy import PUBLIC_ACCESS, domain_for, wrote_dns_record
from app.models import Deployment

logger = logging.getLogger(__name__)


async def refresh_once() -> int:
    settings = get_settings()
    if not settings.gatehouse_live_dns or not settings.gatehouse_public_entrypoint:
        return 0
    db = Session(bind=get_engine())
    try:
        rows = db.query(Deployment).filter(Deployment.state == 'ACTIVE', Deployment.ingress == 'direct', Deployment.access.in_(PUBLIC_ACCESS)).limit(100).all()
        rows = [row for row in rows if wrote_dns_record(db, row)]
        if not rows:
            return 0
        address = await dns_records.detect_public_address()
        changed = 0
        for row in rows:
            domain, conn = domain_for(db, row.hostname)
            if conn is None:
                continue
            try:
                if await dns_records.refresh_address(conn, domain.zone, row.hostname, address):
                    audit.record(db, 'system', 'dns.record_refreshed', 'deployment', row.id, {'name': row.hostname, 'content': address})
                    changed += 1
            except (dns_records.DnsRefused, dns_records.DnsError) as exc:
                logger.warning('public address refresh failed for deployment %s: %s', row.id, exc)
        return changed
    finally:
        db.close()


async def run_public_address_loop(stop: asyncio.Event, interval: float = 300.0) -> None:
    while not stop.is_set():
        try:
            await refresh_once()
        except Exception as exc:
            logger.warning('public address refresh pass failed: %s', type(exc).__name__)
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
