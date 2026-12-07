from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import and_, case, func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import ProbeSample, Service, Span, TrafficBucket

router = APIRouter()

_WINDOW_MINUTES = {'15m': 15, '1h': 60, '6h': 360, '24h': 1440}
_MAX_SERVICES = 500
_MAX_POINTS = 500


def _window_since(window: str) -> tuple[str, datetime]:
    minutes = _WINDOW_MINUTES.get(window)
    if minutes is None:
        raise HTTPException(status_code=422, detail='invalid window: must be one of 15m, 1h, 6h, 24h')
    return window, datetime.now(timezone.utc) - timedelta(minutes=minutes)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = math.ceil(0.95 * len(ordered)) - 1
    return float(ordered[max(0, index)])


def _downsample(rows: list, limit: int) -> list:
    if len(rows) <= limit:
        return rows
    step = math.ceil(len(rows) / limit)
    return rows[::step][:limit]


@router.get('/monitor/services')
def list_service_health(window: str = '1h', db: Session = Depends(get_db)):
    _window, since = _window_since(window)
    services = db.query(Service).filter(Service.archived == False).order_by(Service.created_at).limit(_MAX_SERVICES).all()
    ids = [s.id for s in services]
    if not ids:
        return []
    probe_rows = db.query(
        ProbeSample.service_id,
        func.count().label('probes'),
        func.sum(case((ProbeSample.up == True, 1), else_=0)).label('up_count'),
    ).filter(ProbeSample.service_id.in_(ids), ProbeSample.at >= since).group_by(ProbeSample.service_id).all()
    probe_by_id = {r.service_id: r for r in probe_rows}
    latency_rows = db.query(ProbeSample.service_id, ProbeSample.total_ms).filter(
        ProbeSample.service_id.in_(ids), ProbeSample.at >= since, ProbeSample.total_ms.isnot(None)).all()
    latencies: dict[str, list[float]] = {}
    for service_id, total_ms in latency_rows:
        latencies.setdefault(service_id, []).append(float(total_ms))
    last_subq = db.query(
        ProbeSample.service_id, func.max(ProbeSample.at).label('max_at'),
    ).filter(ProbeSample.service_id.in_(ids), ProbeSample.at >= since).group_by(ProbeSample.service_id).subquery()
    last_rows = db.query(ProbeSample).join(
        last_subq, and_(ProbeSample.service_id == last_subq.c.service_id, ProbeSample.at == last_subq.c.max_at)).all()
    last_by_id = {}
    for row in last_rows:
        last_by_id.setdefault(row.service_id, row)
    traffic_rows = db.query(
        TrafficBucket.service_id,
        func.sum(TrafficBucket.requests).label('requests'),
        func.sum(TrafficBucket.errors).label('errors'),
    ).filter(TrafficBucket.service_id.in_(ids), TrafficBucket.minute >= since).group_by(TrafficBucket.service_id).all()
    traffic_by_id = {r.service_id: r for r in traffic_rows}
    out = []
    for service in services:
        probe = probe_by_id.get(service.id)
        probes = int(probe.probes) if probe is not None else 0
        up_count = int(probe.up_count) if probe is not None and probe.up_count is not None else 0
        last = last_by_id.get(service.id)
        traffic = traffic_by_id.get(service.id)
        if traffic is None:
            requests = None
            error_rate = None
        else:
            requests = int(traffic.requests or 0)
            error_rate = 100.0 * int(traffic.errors or 0) / requests if requests else None
        out.append({
            'service_id': service.id,
            'name': service.name,
            'node_name': service.node_name,
            'exposure': service.exposure,
            'health': service.health,
            'uptime_pct': 100.0 * up_count / probes if probes else None,
            'last_latency_ms': last.total_ms if last is not None else None,
            'p95_latency_ms': _p95(latencies.get(service.id, [])),
            'last_checked': _iso(last.at) if last is not None else None,
            'probes': probes,
            'requests': requests,
            'error_rate_pct': error_rate,
        })
    return out


@router.get('/monitor/services/{service_id}/series')
def get_service_series(service_id: str, window: str = '1h', db: Session = Depends(get_db)):
    _window, since = _window_since(window)
    service = db.query(Service).filter(Service.id == service_id).first()
    if service is None:
        raise HTTPException(status_code=404, detail='service not found')
    samples = db.query(ProbeSample).filter(
        ProbeSample.service_id == service_id, ProbeSample.at >= since).order_by(ProbeSample.at).all()
    points = [{
        'at': _iso(s.at), 'up': s.up, 'status_code': s.status_code, 'total_ms': s.total_ms,
        'connect_ms': s.connect_ms, 'tls_ms': s.tls_ms, 'ttfb_ms': s.ttfb_ms,
    } for s in _downsample(samples, _MAX_POINTS)]
    buckets = db.query(TrafficBucket).filter(
        TrafficBucket.service_id == service_id, TrafficBucket.minute >= since).order_by(TrafficBucket.minute).all()
    traffic = [{
        'minute': _iso(b.minute), 'requests': b.requests, 'errors': b.errors,
        'avg_ms': b.duration_sum_ms / b.requests if b.requests else None,
    } for b in buckets]
    return {'service_id': service.id, 'window': _window, 'points': points, 'traffic': traffic}


@router.get('/monitor/traces')
def list_traces(service_id: str | None = None, kind: str | None = None, limit: int = 50, db: Session = Depends(get_db)):
    if kind is not None and kind not in ('probe', 'request'):
        raise HTTPException(status_code=422, detail='invalid kind: must be probe or request')
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail='limit must be between 1 and 200')
    query = db.query(Span).filter(Span.parent_id.is_(None))
    if service_id is not None:
        query = query.filter(Span.service_id == service_id)
    if kind is not None:
        query = query.filter(Span.kind == kind)
    roots = query.order_by(Span.started_at.desc()).limit(limit).all()
    if not roots:
        return []
    trace_ids = [r.trace_id for r in roots]
    counts = db.query(
        Span.trace_id,
        func.count().label('span_count'),
        func.sum(case((Span.status == 'error', 1), else_=0)).label('error_count'),
    ).filter(Span.trace_id.in_(trace_ids)).group_by(Span.trace_id).all()
    count_by_trace = {r.trace_id: r for r in counts}
    out = []
    for root in roots:
        counts_row = count_by_trace.get(root.trace_id)
        error_count = int(counts_row.error_count) if counts_row is not None and counts_row.error_count is not None else 0
        out.append({
            'trace_id': root.trace_id,
            'root_name': root.name,
            'service_id': root.service_id,
            'kind': root.kind,
            'started_at': _iso(root.started_at),
            'duration_ms': root.duration_ms,
            'status': 'error' if error_count else root.status,
            'span_count': int(counts_row.span_count) if counts_row is not None else 0,
        })
    return out


@router.get('/monitor/traces/{trace_id}')
def get_trace(trace_id: str, db: Session = Depends(get_db)):
    spans = db.query(Span).filter(Span.trace_id == trace_id).order_by(Span.started_at).all()
    if not spans:
        raise HTTPException(status_code=404, detail='trace not found')
    out = []
    for span in spans:
        try:
            attrs = json.loads(span.attrs_json)
        except (ValueError, TypeError):
            attrs = {}
        if not isinstance(attrs, dict):
            attrs = {}
        out.append({
            'span_id': span.id, 'parent_id': span.parent_id, 'name': span.name, 'kind': span.kind,
            'service_id': span.service_id, 'started_at': _iso(span.started_at),
            'duration_ms': span.duration_ms, 'status': span.status, 'attrs': attrs,
        })
    return {'trace_id': trace_id, 'spans': out}


@router.get('/monitor/config')
def get_monitor_config():
    settings = get_settings()
    return {'grafana_url': settings.gatehouse_grafana_url, 'metrics_path': '/metrics', 'retention_hours': settings.gatehouse_retention_hours}
