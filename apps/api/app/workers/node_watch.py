from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app import audit
from app.db import get_engine
from app.models import Node

logger = logging.getLogger(__name__)

MAX_NODES_PER_PASS = 200


async def _check_once(stale_after: float = 120.0) -> None:
    db = Session(bind=get_engine())
    try:
        nodes = (
            db.query(Node)
            .filter(Node.archived.is_(False), Node.kind == 'agent', Node.last_heartbeat.is_not(None))
            .limit(MAX_NODES_PER_PASS)
            .all()
        )
        now = datetime.now(timezone.utc)
        for node in nodes:
            try:
                heartbeat = node.last_heartbeat
                if heartbeat is None:
                    continue
                if heartbeat.tzinfo is None:
                    heartbeat = heartbeat.replace(tzinfo=timezone.utc)
                age = (now - heartbeat).total_seconds()
                if age > stale_after and node.status == 'online':
                    node.status = 'offline'
                    audit.record(db, 'system', 'node.went_offline', 'node', node.id, {'name': node.name, 'age_seconds': int(age)})
                elif age <= stale_after and node.status == 'offline':
                    node.status = 'online'
                    audit.record(db, 'system', 'node.came_online', 'node', node.id, {'name': node.name, 'age_seconds': int(age)})
            except Exception:
                logger.exception('node watch failed for node %s', node.id)
                db.rollback()
    finally:
        db.close()


async def run_node_watch_loop(stop: asyncio.Event, interval: float = 30.0, stale_after: float = 120.0) -> None:
    while not stop.is_set():
        try:
            await _check_once(stale_after)
        except Exception:
            logger.exception('node watch pass failed')
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
