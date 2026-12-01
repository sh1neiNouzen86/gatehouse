from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.models import Deployment, TrafficBucket
from gatehouse_shared.models import ROUTE_PREFIX

logger = logging.getLogger(__name__)

MAX_LINES_PER_PASS = 5000
MAX_BYTES_PER_PASS = 4 * 1024 * 1024

_missing_logged = False


def _parse_time(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    if '.' in text:
        head, rest = text.split('.', 1)
        digits = ''
        i = 0
        while i < len(rest) and rest[i].isdigit():
            digits += rest[i]
            i += 1
        if digits:
            text = head + '.' + digits[:6] + rest[i:]
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _deployment_id(router_name):
    if not isinstance(router_name, str):
        return None
    if not router_name.startswith(ROUTE_PREFIX):
        return None
    rest = router_name[len(ROUTE_PREFIX):]
    dep_id = rest.split('@', 1)[0]
    if not dep_id:
        return None
    return dep_id


def _log_missing_once(path):
    global _missing_logged
    if not _missing_logged:
        logger.debug('traefik access log not configured or missing: %s', path)
        _missing_logged = True


def ingest_once(db: Session, path: str, state: dict) -> int:
    global _missing_logged
    if not path:
        _log_missing_once(path)
        return 0
    try:
        info = os.stat(path)
    except OSError:
        _log_missing_once(path)
        return 0
    _missing_logged = False
    offset = state.get('offset', 0)
    inode = state.get('inode')
    if inode is not None and inode != info.st_ino:
        offset = 0
    if not isinstance(offset, int) or offset < 0 or offset > info.st_size:
        offset = 0
    raw_lines = []
    consumed = 0
    with open(path, 'rb') as handle:
        handle.seek(offset)
        data = handle.read(MAX_BYTES_PER_PASS)
        if not data:
            state['offset'] = offset
            state['inode'] = info.st_ino
            return 0
        for raw in data.splitlines(keepends=True):
            if len(raw_lines) >= MAX_LINES_PER_PASS:
                break
            if consumed + len(raw) > MAX_BYTES_PER_PASS:
                break
            if not raw.endswith(bytes([10])) and offset + consumed + len(raw) < info.st_size:
                break
            raw_lines.append(raw)
            consumed += len(raw)
        state['offset'] = offset + consumed
        state['inode'] = info.st_ino
    parsed = []
    dep_ids = set()
    for raw in raw_lines:
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        dep_id = _deployment_id(obj.get('RouterName'))
        if dep_id is None:
            continue
        started = _parse_time(obj.get('StartUTC') or obj.get('time'))
        if started is None:
            continue
        status = obj.get('DownstreamStatus')
        try:
            status_code = int(status)
        except (TypeError, ValueError):
            status_code = 0
        duration = obj.get('Duration')
        try:
            duration_ms = float(duration) / 1000000.0
        except (TypeError, ValueError):
            duration_ms = 0.0
        minute = started.replace(second=0, microsecond=0)
        parsed.append((dep_id, minute, status_code >= 500, duration_ms))
        dep_ids.add(dep_id)
    if not parsed:
        return len(raw_lines)
    deployments = db.query(Deployment).filter(Deployment.id.in_(dep_ids)).all()
    service_by_dep = {}
    for dep in deployments:
        service_by_dep[dep.id] = dep.service_id
    agg = {}
    for dep_id, minute, is_error, duration_ms in parsed:
        service_id = service_by_dep.get(dep_id)
        if service_id is None:
            continue
        key = (service_id, minute)
        entry = agg.get(key)
        if entry is None:
            agg[key] = [1, 1 if is_error else 0, duration_ms, duration_ms]
        else:
            entry[0] += 1
            if is_error:
                entry[1] += 1
            entry[2] += duration_ms
            if duration_ms > entry[3]:
                entry[3] = duration_ms
    for (service_id, minute), (requests, errors, duration_sum, duration_max) in agg.items():
        bucket = db.query(TrafficBucket).filter(TrafficBucket.service_id == service_id, TrafficBucket.minute == minute).one_or_none()
        if bucket is None:
            db.add(TrafficBucket(service_id=service_id, minute=minute, requests=requests, errors=errors, duration_sum_ms=duration_sum, duration_max_ms=duration_max))
        else:
            bucket.requests += requests
            bucket.errors += errors
            bucket.duration_sum_ms += duration_sum
            if duration_max > bucket.duration_max_ms:
                bucket.duration_max_ms = duration_max
    if agg:
        db.commit()
    return len(raw_lines)


def _ingest_pass(path: str, state: dict) -> int:
    if 'offset' not in state and path:
        # The offset lives in memory only. A fresh process starts at the end of the log, so a
        # restart never counts the same lines twice (traffic while the API was down is skipped).
        try:
            info = os.stat(path)
        except OSError:
            state['offset'] = 0  # not created yet: when it appears it is new, read it from the start
            return 0
        state['offset'] = info.st_size
        state['inode'] = info.st_ino
        return 0
    db = Session(bind=get_engine())
    try:
        return ingest_once(db, path, state)
    finally:
        db.close()


async def run_traefik_log_loop(stop: asyncio.Event, interval: float = 15.0) -> None:
    state = {}
    while not stop.is_set():
        try:
            # File and database work is blocking, so keep it off the event loop.
            await asyncio.to_thread(_ingest_pass, get_settings().gatehouse_traefik_access_log, state)
        except Exception:
            logger.exception('traefik log loop pass failed')
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
