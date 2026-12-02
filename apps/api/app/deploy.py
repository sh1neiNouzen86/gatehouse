from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone

from gatehouse_shared.models import RouteSpec

from app import audit, basic_auth, dns_records, publish_k8s
from app.config import get_settings
from app.models import AuditEvent, Deployment, DnsConnection, Domain, Service

logger = logging.getLogger(__name__)

PUBLIC_ACCESS = ('public', 'public_auth')


class RouteNotRemoved(RuntimeError):
    """The route could not be taken down: the deployment keeps its state so nobody believes it is closed."""

ALLOWED_TRANSITIONS = {
    'DRAFT': ['VALIDATING', 'CANCELLED'],
    'VALIDATING': ['READY_FOR_APPROVAL', 'VALIDATION_FAILED'],
    'VALIDATION_FAILED': ['VALIDATING', 'CANCELLED'],
    'READY_FOR_APPROVAL': ['APPROVED', 'VALIDATING', 'CANCELLED'],
    'APPROVED': ['APPLYING', 'CANCELLED'],
    'APPLYING': ['VERIFYING', 'APPLY_FAILED'],
    'VERIFYING': ['ACTIVE', 'VERIFICATION_FAILED'],
    'ACTIVE': ['DISABLED', 'ROLLED_BACK'],
    'APPLY_FAILED': ['APPLYING', 'DISABLED', 'ROLLED_BACK'],
    'VERIFICATION_FAILED': ['APPLYING', 'DISABLED', 'ROLLED_BACK'],
    'ROLLED_BACK': ['VALIDATING'],
    'DISABLED': ['VALIDATING'],
    'CANCELLED': [],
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


def uses_cluster(deployment):
    """Public direct routes go to the cluster's public entrypoint when one is configured; everything else is a Traefik file."""
    return deployment.ingress == 'direct' and deployment.access in PUBLIC_ACCESS and bool(get_settings().gatehouse_public_entrypoint)


def cluster_manifests(deployment, spec):
    settings = get_settings()
    return publish_k8s.build_manifests(deployment.id, spec.hostname, spec.backend_url, spec.access, namespace=publish_k8s.current_namespace(),
                                       entrypoint=settings.gatehouse_public_entrypoint, cert_resolver=settings.gatehouse_public_cert_resolver,
                                       auth_secret=settings.gatehouse_basic_auth_secret)


def domain_for(db, hostname):
    best = None
    for candidate in db.query(Domain).all():
        zone = candidate.zone.lower()
        if (hostname == zone or hostname.endswith('.' + zone)) and (best is None or len(zone) > len(best.zone)):
            best = candidate
    if best is None:
        return None, None
    return best, db.query(DnsConnection).filter(DnsConnection.id == best.dns_connection_id).first()


def record_kind(deployment):
    """Which address a hostname points at. A private route always points at the tailnet proxy, whatever the ingress says."""
    return 'tailscale' if deployment.access == 'private' else deployment.ingress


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
    if uses_cluster(deployment):
        in_cluster = publish_k8s.enabled()
        checks.append({'name': 'public entrypoint', 'ok': in_cluster, 'detail': get_settings().gatehouse_public_entrypoint if in_cluster else 'a public entrypoint is configured but Gatehouse is not running in the cluster'})
        try:
            cluster_manifests(deployment, spec)
            checks.append({'name': 'cluster route', 'ok': True, 'detail': 'objects in namespace ' + publish_k8s.current_namespace()})
        except publish_k8s.PublishError as exc:
            checks.append({'name': 'cluster route', 'ok': False, 'detail': str(exc)})
        if deployment.access == 'public_auth':
            ready = basic_auth.users_line() is not None
            checks.append({'name': 'sign-in set', 'ok': ready, 'detail': 'username and password stored' if ready else 'set the username and password for public routes first'})
    return checks, {'spec': spec, 'conflicts': conflicts, 'config': config, 'errors': errors}


def build_preview(db, deployment):
    service = db.query(Service).filter(Service.id == deployment.service_id).first()
    domain = None
    checks, info = validate_deployment(db, deployment)
    traefik = _traefik()
    spec = info['spec'] if info else None
    yaml_text = ''
    if spec is not None:
        if uses_cluster(deployment):
            try:
                yaml_text = publish_k8s.render(cluster_manifests(deployment, spec))
            except publish_k8s.PublishError:
                yaml_text = ''
        else:
            yaml_text = traefik.render_yaml(traefik.build_dynamic_config([spec]))
    settings = get_settings()
    dns_provider = None
    dns_changes = []
    for candidate in db.query(Domain).order_by(Domain.zone).all():
        if deployment.hostname == candidate.zone or deployment.hostname.endswith('.' + candidate.zone):
            if dns_provider is None or len(candidate.zone) > len(domain.zone):
                domain, dns_provider = candidate, candidate.provider
    kind = record_kind(deployment)
    proxied = dns_provider == 'cloudflare'
    if kind == 'tunnel':
        target = settings.gatehouse_tunnel_target
        detail = 'existing-tunnel is read-only: the owner adds this hostname to the tunnel'
        checks.append({'name': 'tunnel route', 'ok': True, 'detail': detail + ('; Gatehouse writes only the CNAME' if target else '; no DNS change is proposed')})
        if target:
            dns_changes = [{'action': 'create', 'type': 'CNAME', 'name': deployment.hostname, 'content': target, 'proxied': proxied}]
    elif kind == 'direct':
        content = settings.gatehouse_public_address or 'public address of this network, looked up when applied'
        dns_changes = [{'action': 'create', 'type': 'A', 'name': deployment.hostname, 'content': content, 'proxied': proxied}]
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


def _finish(db, deployment, state, errors=None):
    deployment.state = state
    deployment.errors_json = json.dumps(errors or [])
    deployment.updated_at = _utcnow()
    db.commit()
    return deployment


def _remove_route(deployment):
    if uses_cluster(deployment):
        try:
            publish_k8s.delete(deployment.id)
        except publish_k8s.PublishError as exc:
            raise RouteNotRemoved('the route could not be removed from the cluster: ' + str(exc)) from None
        return
    path = _dynamic_path(deployment)
    if os.path.exists(path):
        os.remove(path)


def wrote_dns_record(db, deployment):
    return db.query(AuditEvent).filter(AuditEvent.action == 'dns.record_written', AuditEvent.target_id == deployment.id).first() is not None


async def _publish_record(deployment, domain, conn):
    settings = get_settings()
    kind = record_kind(deployment)
    public_address = await dns_records.detect_public_address() if kind == 'direct' else ''
    record = dns_records.desired_record(conn.provider, kind, deployment.hostname, public_address=public_address,
                                        proxy_address=settings.gatehouse_proxy_address, tunnel_target=settings.gatehouse_tunnel_target)
    return await dns_records.publish(conn, domain.zone, deployment.hostname, record)


def _write_dns(db, deployment):
    """Only reached from apply, so only for an approved deployment, and only with real DNS switched on."""
    settings = get_settings()
    if not settings.gatehouse_live_dns or (record_kind(deployment) == 'tunnel' and not settings.gatehouse_tunnel_target):
        return
    domain, conn = domain_for(db, deployment.hostname)
    if conn is None:
        raise dns_records.DnsRefused('no DNS connection covers this hostname')
    written = asyncio.run(_publish_record(deployment, domain, conn))
    audit.record(db, 'api', 'dns.record_written', 'deployment', deployment.id, {'type': written.type, 'name': written.name, 'content': written.content, 'proxied': written.proxied})


def _remove_dns(db, deployment):
    """Remove the record this deployment wrote. Returns notes for anything left behind."""
    if not wrote_dns_record(db, deployment):
        return []
    others = db.query(Deployment).filter(Deployment.hostname == deployment.hostname, Deployment.state == 'ACTIVE', Deployment.id != deployment.id).count()
    if others:
        return []
    if not get_settings().gatehouse_live_dns:
        return ['the DNS record was left in place: real DNS is switched off']
    domain, conn = domain_for(db, deployment.hostname)
    if conn is None:
        return ['the DNS record was left in place: no DNS connection covers this hostname']
    try:
        removed = asyncio.run(dns_records.remove(conn, domain.zone, deployment.hostname))
    except (dns_records.DnsRefused, dns_records.DnsError) as exc:
        return ['the DNS record was left in place: ' + str(exc)]
    except Exception as exc:
        logger.error('DNS removal failed unexpectedly for deployment %s: %s', deployment.id, type(exc).__name__)
        return ['the DNS record was left in place: unexpected error']
    audit.record(db, 'api', 'dns.record_removed', 'deployment', deployment.id, {'name': deployment.hostname, 'removed': removed})
    return []


def apply_deployment(db, deployment):
    checks, info = validate_deployment(db, deployment)
    if info is None or any(not item['ok'] for item in checks):
        return _finish(db, deployment, 'APPLY_FAILED', [item['detail'] for item in checks if not item['ok']])
    try:
        return _publish(db, deployment, info)
    except Exception as exc:
        # Anything unforeseen must not leave a route published with the deployment stuck in APPLYING, which nothing can disable.
        logger.error('apply failed unexpectedly for deployment %s: %s', deployment.id, type(exc).__name__)
        db.rollback()
        try:
            _remove_route(deployment)
        except Exception:
            return _finish(db, deployment, 'VERIFICATION_FAILED', ['apply failed unexpectedly and the route could not be removed: disable it'])
        return _finish(db, deployment, 'APPLY_FAILED', ['apply failed unexpectedly; the route was removed'])


def _publish(db, deployment, info):
    traefik = _traefik()
    store = traefik.RevisionStore(_revision_dir(deployment))
    if uses_cluster(deployment):
        try:
            manifests = cluster_manifests(deployment, info['spec'])
            publish_k8s.apply(manifests)
        except publish_k8s.PublishError as exc:
            return _finish(db, deployment, 'APPLY_FAILED', [str(exc)])
        deployment.revision = store.save(publish_k8s.render(manifests))
        try:
            present = publish_k8s.exists(deployment.id)
        except publish_k8s.PublishError:
            present = False
        if not present:
            return _finish(db, deployment, 'VERIFICATION_FAILED', ['the route could not be read back from the cluster'])
    else:
        path = _dynamic_path(deployment)
        yaml_text = traefik.render_yaml(info['config'])
        traefik.write_atomic(path, yaml_text)
        deployment.revision = store.save(yaml_text)
        if not os.path.exists(path):
            return _finish(db, deployment, 'VERIFICATION_FAILED', ['traefik file missing after write'])
        errors = traefik.validate_config(info['config'])
        if errors:
            return _finish(db, deployment, 'VERIFICATION_FAILED', errors)
    try:
        _write_dns(db, deployment)
    except (dns_records.DnsRefused, dns_records.DnsError) as exc:
        # Never leave a route up for a publication that failed.
        try:
            _remove_route(deployment)
        except RouteNotRemoved as left:
            return _finish(db, deployment, 'VERIFICATION_FAILED', ['DNS: ' + str(exc), str(left)])
        return _finish(db, deployment, 'APPLY_FAILED', ['DNS: ' + str(exc)])
    return _finish(db, deployment, 'ACTIVE')


def rollback_deployment(db, deployment):
    if 'ROLLED_BACK' not in ALLOWED_TRANSITIONS.get(deployment.state, []):
        raise ValueError('cannot move from ' + deployment.state + ' to ROLLED_BACK')
    # A public cluster route is always taken down: restoring an older copy of it would leave it open to the internet.
    if not uses_cluster(deployment):
        traefik = _traefik()
        store = traefik.RevisionStore(_revision_dir(deployment))
        text = store.previous(deployment.revision) if deployment.revision else None
        if text is not None:
            traefik.write_atomic(_dynamic_path(deployment), text)
            ids = store.list()
            deployment.revision = ids[ids.index(deployment.revision) - 1]
            return _finish(db, deployment, 'ROLLED_BACK')
    _remove_route(deployment)
    return _finish(db, deployment, 'ROLLED_BACK', _remove_dns(db, deployment))


def disable_deployment(db, deployment):
    if 'DISABLED' not in ALLOWED_TRANSITIONS.get(deployment.state, []):
        raise ValueError('cannot move from ' + deployment.state + ' to DISABLED')
    _remove_route(deployment)
    return _finish(db, deployment, 'DISABLED', _remove_dns(db, deployment))


def disable_all_public(db):
    """Close every public route; one that cannot be closed must not stop the others."""
    disabled, failed = 0, 0
    rows = db.query(Deployment).filter(Deployment.access.in_(PUBLIC_ACCESS), Deployment.state.in_(['ACTIVE', 'VERIFICATION_FAILED'])).all()
    for row in rows:
        try:
            disable_deployment(db, row)
            disabled += 1
        except RouteNotRemoved:
            logger.error('emergency disable could not remove route %s', row.id)
            failed += 1
    return disabled, failed
