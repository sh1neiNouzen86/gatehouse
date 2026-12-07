from __future__ import annotations

import asyncio
import logging

from sqlalchemy.orm import Session

from app.db import get_engine
from app.k8s_sync import sync_from_cluster

logger = logging.getLogger(__name__)


def _pass() -> None:
    db = Session(bind=get_engine())
    try:
        sync_from_cluster(db)
    finally:
        db.close()


async def run_k8s_sync_loop(stop: asyncio.Event, interval: float) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(_pass)
        except RuntimeError:
            logger.info('kubernetes sync skipped: not running inside a cluster')
            return
        except Exception:
            logger.exception('kubernetes sync pass failed')
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
