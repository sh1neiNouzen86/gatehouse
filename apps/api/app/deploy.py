from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone

from gatehouse_shared.models import RouteSpec

from app.config import get_settings
from app.models import Deployment, Service

ALLOWED_TRANSITIONS = {
    'DRAFT': ['VALIDATING'],
    'VALIDATING': ['READY_FOR_APPROVAL', 'VALIDATION_FAILED'],
    'VALIDATION_FAILED': ['VALIDATING'],
    'READY_FOR_APPROVAL': ['APPROVED', 'VALIDATING'],
    'APPROVED': ['APPLYING'],
    'APPLYING': ['VERIFYING', 'APPLY_FAILED'],
    'VERIFYING': ['ACTIVE', 'VERIFICATION_FAILED'],
    'ACTIVE': ['DISABLED', 'ROLLED_BACK'],
    'APPLY_FAILED': ['APPLYING', 'DISABLED', 'ROLLED_BACK'],
    'VERIFICATION_FAILED': ['APPLYING', 'DISABLED', 'ROLLED_BACK'],
    'ROLLED_BACK': ['VALIDATING'],
    'DISABLED': ['VALIDATING'],
}


def _utcnow():
    return datetime.now(timezone.utc)


def deployment_errors(deployment):
    try:
        return json.loads(deployment.errors_json or '[]')
    except Exception:
        return []


def deployment_out(deployment):
    return {
        'id': deployment.id,
        'service_id': deployment.service_id,
        'service_name': deployment.service_name,
        'hostname': deployment.hostname,
        'ingress': deployment.ingress,
        'access': deployment.access,
        'state': deployment.state,
        'errors': deployment_errors(deployment),
        'revision': deployment.revision,
        'created_at': deployment.created_at,
        'updated_at': deployment.updated_at,
    }


def transition(deployment, target):
    allowed = ALLOWED_TRANSITIONS.get(deployment.state, [])
    if target not in allowed:
        raise ValueError('cannot move from ' + deployment.state + ' to ' + target)
    deployment.state = target
    deployment.updated_at = _utcnow()


def build_route_spec(deployment, service):
    host = service.address or ''
    backend = service.protocol + '://' + host + ':' + str(service.port)
    return RouteSpec(id=deployment.id, hostname=deployment.hostname.lower(), backend_url=backend, access=deployment.access, ingress=deployment.ingress, tls=True)


def _traefik():
    from gatehouse_proxy import traefik
    return traefik


def _conflicts_as_dicts(conflicts):
    out = []
    for item in conflicts:
        if isinstance(item, dict):
            out.append(item)
        else:
            out.append({'kind': getattr(item, 'kind', ''), 'hostname': getattr(item, 'hostname', ''), 'route_ids': list(getattr(item, 'route_ids', [])), 'detail': getattr(item, 'detail', '')})
    return out


def _other_specs(db, exclude_id):
    specs = []
    rows = db.query(Deployment).filter(Deployment.state.in_(['ACTIVE', 'APPROVED'])).all()
    for row in rows:
        if row.id == exclude_id:
            continue
        service = db.query(Service).filter(Service.id == row.service_id).first()
        if service is not None:
            specs.append(build_route_spec(row, service))
    return specs


def validate_deployment(db, deployment):
    service = db.query(Service).filter(Service.id == deployment.service_id).first()
    checks = []
    if service is None:
        checks.append({'name': 'service exists', 'ok': False, 'detail': 'service not found'})
        return checks, None
    if service.classification == 'sensitive':
        checks.append({'name': 'service not sensitive', 'ok': False, 'detail': service.classification_reason})
    else:
        checks.append({'name': 'service not sensitive', 'ok': True, 'detail': service.classification_reason or 'ok'})
    hostname = deployment.hostname.lower()
    traefik = _traefik()
    valid = traefik.is_valid_hostname(hostname)
    checks.append({'name': 'hostname valid', 'ok': valid, 'detail': hostname if valid else 'invalid hostname'})
    if not valid:
        return checks, None
    spec = build_route_spec(deployment, service)
    conflicts = _conflicts_as_dicts(traefik.detect_conflicts(_other_specs(db, deployment.id) + [spec]))
    checks.append({'name': 'no conflicts', 'ok': len(conflicts) == 0, 'detail': '; '.join(c['kind'] + ': ' + c['detail'] for c in conflicts) if conflicts else 'no conflicts'})
    try:
        config = traefik.build_dynamic_config([spec])
    except ValueError as exc:
        checks.append({'name': 'config valid', 'ok': False, 'detail': str(exc)})
        return checks, None
    errors = traefik.validate_config(config)
    checks.append({'name': 'config valid', 'ok': len(errors) == 0, 'detail': '; '.join(errors) if errors else 'valid'})
    return checks, {'spec': spec, 'conflicts': conflicts, 'config': config, 'errors': errors}


def build_preview(db, deployment):
    from app.models import Domain
    service = db.query(Service).filter(Service.id == deployment.service_id).first()
    domain = None
    checks, info = validate_deployment(db, deployment)
    traefik = _traefik()
    spec = info['spec'] if info else None
    yaml_text = ''
    if spec is not None:
        yaml_text = traefik.render_yaml(traefik.build_dynamic_config([spec]))
    settings = get_settings()
    dns_provider = None
    dns_changes = []
    for candidate in db.query(Domain).order_by(Domain.zone).all():
        if deployment.hostname == candidate.zone or deployment.hostname.endswith('.' + candidate.zone):
            if dns_provider is None or len(candidate.zone) > len(domain.zone):
                domain, dns_provider = candidate, candidate.provider
    if deployment.ingress == 'tunnel':
        checks.append({'name': 'tunnel route', 'ok': True, 'detail': 'existing-tunnel is read-only: the owner adds this hostname to the tunnel; no DNS change is proposed'})
    else:
        proxy_address = settings.gatehouse_proxy_address
        checks.append({'name': 'proxy address configured', 'ok': bool(proxy_address), 'detail': proxy_address or 'set GATEHOUSE_PROXY_ADDRESS to the proxy host address'})
        if proxy_address:
            dns_changes = [{'action': 'create', 'type': 'A', 'name': deployment.hostname, 'content': proxy_address}]
    status = 'ready'
    if not settings.gatehouse_live_dns:
        status = 'skipped (dry run)'
    service_dict = None
    if service is not None:
        service_dict = {'id': service.id, 'name': service.name, 'node_id': service.node_id, 'node_name': service.node_name, 'address': service.address, 'port': service.port, 'protocol': service.protocol, 'source': service.source, 'classification': service.classification, 'classification_reason': service.classification_reason, 'health': service.health, 'exposure': service.exposure, 'notes': service.notes, 'created_at': service.created_at}
    return {'service': service_dict, 'backend': spec.backend_url if spec else '', 'hostname': deployment.hostname, 'dns_provider': dns_provider, 'dns_changes': dns_changes, 'ingress': deployment.ingress, 'tls': True, 'access': deployment.access, 'status': status, 'traefik_yaml': yaml_text, 'conflicts': info['conflicts'] if info else [], 'checks': checks}


def _dynamic_path(deployment):
    settings = get_settings()
    return str(settings.gatehouse_traefik_dynamic_dir / ('gh-' + deployment.id + '.yml'))


def _revision_dir(deployment):
    settings = get_settings()
    return str(settings.gatehouse_data_dir / 'revisions' / deployment.id)


def apply_deployment(db, deployment):
    checks, info = validate_deployment(db, deployment)
    if info is None or any(not item['ok'] for item in checks):
        deployment.state = 'APPLY_FAILED'
        deployment.errors_json = json.dumps([item['detail'] for item in checks if not item['ok']])
        deployment.updated_at = _utcnow()
        db.commit()
        return deployment
    traefik = _traefik()
    path = _dynamic_path(deployment)
    yaml_text = traefik.render_yaml(info['config'])
    traefik.write_atomic(path, yaml_text)
    store = traefik.RevisionStore(_revision_dir(deployment))
    revision = store.save(yaml_text)
    deployment.revision = revision
    if not os.path.exists(path):
        deployment.state = 'VERIFICATION_FAILED'
        deployment.errors_json = json.dumps(['traefik file missing after write'])
        deployment.updated_at = _utcnow()
        db.commit()
        return deployment
    errors = traefik.validate_config(info['config'])
    if errors:
        deployment.state = 'VERIFICATION_FAILED'
        deployment.errors_json = json.dumps(errors)
        deployment.updated_at = _utcnow()
        db.commit()
        return deployment
    deployment.state = 'ACTIVE'
    deployment.errors_json = '[]'
    deployment.updated_at = _utcnow()
    db.commit()
    return deployment


def rollback_deployment(db, deployment):
    if 'ROLLED_BACK' not in ALLOWED_TRANSITIONS.get(deployment.state, []):
        raise ValueError('cannot move from ' + deployment.state + ' to ROLLED_BACK')
    traefik = _traefik()
    store = traefik.RevisionStore(_revision_dir(deployment))
    text = None
    if deployment.revision:
        text = store.previous(deployment.revision)
    if text is None:
        path = _dynamic_path(deployment)
        if os.path.exists(path):
            os.remove(path)
        deployment.state = 'ROLLED_BACK'
        deployment.errors_json = '[]'
        deployment.updated_at = _utcnow()
        db.commit()
        return deployment
    traefik.write_atomic(_dynamic_path(deployment), text)
    ids = store.list()
    deployment.revision = ids[ids.index(deployment.revision) - 1]
    deployment.state = 'ROLLED_BACK'
    deployment.errors_json = '[]'
    deployment.updated_at = _utcnow()
    db.commit()
    return deployment


def disable_deployment(db, deployment):
    if 'DISABLED' not in ALLOWED_TRANSITIONS.get(deployment.state, []):
        raise ValueError('cannot move from ' + deployment.state + ' to DISABLED')
    path = _dynamic_path(deployment)
    if os.path.exists(path):
        os.remove(path)
    deployment.state = 'DISABLED'
    deployment.errors_json = '[]'
    deployment.updated_at = _utcnow()
    db.commit()
    return deployment


def disable_all_public(db):
    count = 0
    rows = db.query(Deployment).filter(Deployment.access.in_(['public', 'public_auth']), Deployment.state == 'ACTIVE').all()
    for row in rows:
        disable_deployment(db, row)
        count += 1
    return count
