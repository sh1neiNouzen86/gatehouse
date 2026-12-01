from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Deployment, Node, ProbeSample, Service, TrafficBucket

_LOCK = threading.Lock()
REQUESTS = {}
_SECONDS_SUM = {}
_SECONDS_COUNT = {}


def observe_request(method, route, status, seconds):
    key = (method, route, str(status))
    dur_key = (method, route)
    with _LOCK:
        REQUESTS[key] = REQUESTS.get(key, 0) + 1
        _SECONDS_SUM[dur_key] = _SECONDS_SUM.get(dur_key, 0.0) + float(seconds)
        _SECONDS_COUNT[dur_key] = _SECONDS_COUNT.get(dur_key, 0) + 1


def _escape(value):
    text = str(value)
    text = text.replace(chr(92), chr(92) + chr(92))
    text = text.replace(chr(34), chr(92) + chr(34))
    text = text.replace(chr(10), chr(92) + 'n')
    return text


def _labels(pairs):
    parts = []
    for key, value in pairs:
        parts.append(key + '=' + chr(34) + _escape(value) + chr(34))
    return ','.join(parts)


def _num(value):
    if isinstance(value, int):
        return str(value)
    return repr(float(value))


def _line(name, pairs, value):
    return name + '{' + _labels(pairs) + '} ' + _num(value)


def _header(name, help_text, type_text):
    return ['# HELP ' + name + ' ' + help_text, '# TYPE ' + name + ' ' + type_text]


def render(db: Session) -> str:
    lines = []
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    hour_ago = now - timedelta(hours=1)
    services = db.query(Service).filter(Service.archived == False).order_by(Service.name).limit(500).all()
    service_ids = [s.id for s in services]
    by_id = {}
    for s in services:
        by_id[s.id] = s
    latest = {}
    if service_ids:
        latest_at = db.query(ProbeSample.service_id, func.max(ProbeSample.at).label('max_at')).filter(ProbeSample.service_id.in_(service_ids)).group_by(ProbeSample.service_id).subquery()
        samples = db.query(ProbeSample).join(latest_at, (ProbeSample.service_id == latest_at.c.service_id) & (ProbeSample.at == latest_at.c.max_at)).all()
        for sample in samples:
            latest[sample.service_id] = sample
    traffic = {}
    if service_ids:
        rows = db.query(TrafficBucket.service_id, func.sum(TrafficBucket.requests).label('req'), func.sum(TrafficBucket.errors).label('err')).filter(TrafficBucket.minute >= hour_ago).filter(TrafficBucket.service_id.in_(service_ids)).group_by(TrafficBucket.service_id).all()
        for service_id, req, err in rows:
            traffic[service_id] = (req or 0, err or 0)
    deploy_counts = db.query(Deployment.state, func.count()).group_by(Deployment.state).order_by(Deployment.state).all()
    node_counts = db.query(Node.status, func.count()).filter(Node.archived == False).group_by(Node.status).order_by(Node.status).all()
    with _LOCK:
        requests = sorted(REQUESTS.items())
        sums = dict(_SECONDS_SUM)
        counts = dict(_SECONDS_COUNT)
    lines.extend(_header('gatehouse_service_up', '1 if the last probe succeeded, 0 otherwise.', 'gauge'))
    for s in services:
        sample = latest.get(s.id)
        if sample is None:
            continue
        lines.append(_line('gatehouse_service_up', [('service', s.name), ('node', s.node_name), ('exposure', s.exposure)], 1 if sample.up else 0))
    lines.extend(_header('gatehouse_service_probe_seconds', 'Seconds spent in each phase of the last probe.', 'gauge'))
    for s in services:
        sample = latest.get(s.id)
        if sample is None:
            continue
        phases = [('total', sample.total_ms), ('connect', sample.connect_ms), ('tls', sample.tls_ms), ('ttfb', sample.ttfb_ms)]
        for phase, ms in phases:
            if ms is None:
                continue
            lines.append(_line('gatehouse_service_probe_seconds', [('service', s.name), ('phase', phase)], float(ms) / 1000.0))
    lines.extend(_header('gatehouse_service_requests_1h', 'Requests per service in the last hour.', 'gauge'))
    for service_id in sorted(traffic, key=lambda sid: by_id[sid].name):
        lines.append(_line('gatehouse_service_requests_1h', [('service', by_id[service_id].name)], traffic[service_id][0]))
    lines.extend(_header('gatehouse_service_errors_1h', 'HTTP 5xx errors per service in the last hour.', 'gauge'))
    for service_id in sorted(traffic, key=lambda sid: by_id[sid].name):
        lines.append(_line('gatehouse_service_errors_1h', [('service', by_id[service_id].name)], traffic[service_id][1]))
    lines.extend(_header('gatehouse_deployments', 'Deployments by state.', 'gauge'))
    for state, count in deploy_counts:
        lines.append(_line('gatehouse_deployments', [('state', state)], count))
    lines.extend(_header('gatehouse_nodes', 'Nodes by status.', 'gauge'))
    for status, count in node_counts:
        lines.append(_line('gatehouse_nodes', [('status', status)], count))
    lines.extend(_header('gatehouse_api_requests_total', 'API requests since process start.', 'counter'))
    for (method, route, status), count in requests:
        lines.append(_line('gatehouse_api_requests_total', [('method', method), ('route', route), ('status', status)], count))
    lines.extend(_header('gatehouse_api_request_seconds_sum', 'Total API request time in seconds since process start.', 'counter'))
    for key in sorted(sums):
        method, route = key
        lines.append(_line('gatehouse_api_request_seconds_sum', [('method', method), ('route', route)], sums[key]))
    lines.extend(_header('gatehouse_api_request_seconds_count', 'API requests counted for request time since process start.', 'counter'))
    for key in sorted(counts):
        method, route = key
        lines.append(_line('gatehouse_api_request_seconds_count', [('method', method), ('route', route)], counts[key]))
    return chr(10).join(lines) + chr(10)
