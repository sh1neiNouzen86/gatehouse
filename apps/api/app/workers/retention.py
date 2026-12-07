'''Prune old monitoring rows so probe_samples, spans and traffic_buckets stay bounded.'''
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.models import ProbeSample, Span, TrafficBucket

logger = logging.getLogger(__name__)


def _prune_table(db: Session, model, column, cutoff: datetime, batch: int, max_batches: int) -> int:
    total = 0
    for _ in range(max_batches):
        ids = [row[0] for row in db.query(model.id).filter(column < cutoff).limit(batch).all()]
        if not ids:
            break
        deleted = db.query(model).filter(model.id.in_(ids)).delete(synchronize_session=False)
        db.commit()
        total += deleted
        if len(ids) < batch:
            break
    return total


def prune_once(db: Session, hours: float, batch: int = 1000, max_batches: int = 20) -> dict:
    counts = {'probe_samples': 0, 'spans': 0, 'traffic_buckets': 0}
    if hours <= 0 or batch <= 0 or max_batches <= 0:
        return counts
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours)
    counts['probe_samples'] = _prune_table(db, ProbeSample, ProbeSample.at, cutoff, batch, max_batches)
    counts['spans'] = _prune_table(db, Span, Span.started_at, cutoff, batch, max_batches)
    counts['traffic_buckets'] = _prune_table(db, TrafficBucket, TrafficBucket.minute, cutoff, batch, max_batches)
    return counts


async def run_retention_loop(stop: asyncio.Event, interval: float = 600.0) -> None:
    while not stop.is_set():
        try:
            hours = get_settings().gatehouse_retention_hours
            if hours > 0:
                db = Session(bind=get_engine())
                try:
                    counts = prune_once(db, hours)
                finally:
                    db.close()
                if sum(counts.values()) > 0:
                    logger.info('retention pruned %s', counts)
        except Exception:
            logger.exception('retention loop pass failed')
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
