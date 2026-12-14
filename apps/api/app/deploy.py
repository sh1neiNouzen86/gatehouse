from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone

from gatehouse_shared.models import RouteSpec

from app import audit, basic_auth, cloudflare_outside, dns_ops, dns_records, publish_k8s
from app.config import get_settings
from app.models import AuditEvent, Deployment, DeploymentOptions, DnsConnection, Domain, Node, Service
from app.plan import PUBLIC_ACCESS, plan_for

logger = logging.getLogger(__name__)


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
    protocol = 'tcp' if service.protocol == 'tcp' else 'http'
    return RouteSpec(id=deployment.id, hostname=deployment.hostname.lower(), backend_url=backend, access=deployment.access, ingress=deployment.ingress, tls=True, protocol=protocol)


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


def options_for(db, deployment, create=False):
    row = db.get(DeploymentOptions, deployment.id)
    if row is None and create:
        row = DeploymentOptions(deployment_id=deployment.id)
        db.add(row)
        db.flush()
    return row


def plan_of(db, deployment, service):
    node = db.query(Node).filter(Node.id == service.node_id).first()
    return plan_for(deployment, service, node, options_for(db, deployment))


def cluster_manifests(spec):
    return publish_k8s.build_route_manifests(spec, namespace=publish_k8s.current_namespace(), auth_secret=get_settings().gatehouse_basic_auth_secret)


def manages_cloudflare():
    settings = get_settings()
    return settings.gatehouse_live_dns and settings.gatehouse_manage_cloudflare


def domain_for(db, hostname):
    best = None
    for candidate in db.query(Domain).all():
        zone = candidate.zone.lower()
        if (hostname == zone or hostname.endswith('.' + zone)) and (best is None or len(zone) > len(best.zone)):
            best = candidate
    if best is None:
        return None, None
    return best, db.query(DnsConnection).filter(DnsConnection.id == best.dns_connection_id).first()


def _tunnel_target(options):
    if options is not None and options.tunnel_id:
        return options.tunnel_id + '.cfargotunnel.com'
    return get_settings().gatehouse_tunnel_target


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

    def check(name, ok, detail):
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})

    if service is None:
        check('service exists', False, 'service not found')
        return checks, None
    if service.classification == 'sensitive':
        private = deployment.access == 'private'
        check('service not sensitive', private, 'sensitive, so private only: ' + service.classification_reason)
    else:
        check('service not sensitive', True, service.classification_reason or 'ok')
    hostname = deployment.hostname.lower()
    traefik = _traefik()
    valid = traefik.is_valid_hostname(hostname)
    check('hostname valid', valid, hostname if valid else 'invalid hostname')
    if not valid:
        return checks, None
    plan = plan_of(db, deployment, service)
    check('case supported', plan.supported, plan.reason or plan.protocol + ' ' + plan.exposure + ' over ' + deployment.ingress)
    if not plan.supported:
        return checks, None
    if get_settings().gatehouse_live_dns and not get_settings().gatehouse_private_dns and plan.exposure == 'private' and plan.dns in ('proxy', 'node'):
        check('private DNS supported', False, 'live DNS would put a tailnet address in public DNS; set GATEHOUSE_PRIVATE_DNS=1 to allow private records')
        return checks, None
    conflicts = _conflicts_as_dicts(traefik.detect_conflicts(_other_specs(db, deployment.id) + [build_route_spec(deployment, service)]))
    check('no conflicts', not conflicts, '; '.join(c['kind'] + ': ' + c['detail'] for c in conflicts) if conflicts else 'no conflicts')
    config, errors, manifests = None, [], None
    if plan.route == 'proxy' and plan.runtime == 'file':
        try:
            config = traefik.build_dynamic_config([plan.spec])
        except ValueError as exc:
            check('config valid', False, str(exc))
            return checks, None
        errors = traefik.validate_config(config)
        check('config valid', not errors, '; '.join(errors) if errors else 'valid')
    elif plan.route == 'proxy':
        ready = publish_k8s.enabled()
        check('cluster available', ready, 'publishing into the cluster' if ready else 'the publisher is set to cluster but Gatehouse is not running in one')
        try:
            manifests = cluster_manifests(plan.spec)
            check('config valid', True, 'objects in namespace ' + publish_k8s.current_namespace())
        except publish_k8s.PublishError as exc:
            check('config valid', False, str(exc))
    if plan.auth:
        ready = basic_auth.users_line() is not None
        check('sign-in set', ready, 'username and password stored' if ready else 'set the username and password for public routes first')
    if plan.dns == 'proxy':
        address = get_settings().gatehouse_proxy_address
        check('proxy address configured', address, address or 'set GATEHOUSE_PROXY_ADDRESS to the proxy host address')
    return checks, {'plan': plan, 'service': service, 'conflicts': conflicts, 'config': config, 'errors': errors, 'manifests': manifests}


def build_preview(db, deployment):
    service = db.query(Service).filter(Service.id == deployment.service_id).first()
    checks, info = validate_deployment(db, deployment)
    plan = info['plan'] if info else None
    settings = get_settings()
    domain, _ = domain_for(db, deployment.hostname)
    dns_provider = domain.provider if domain else None
    yaml_text, dns_changes = '', []
    if info and info['manifests']:
        yaml_text = publish_k8s.render(info['manifests'])
    elif info and info['config']:
        yaml_text = _traefik().render_yaml(info['config'])
    if plan is not None:
        options = options_for(db, deployment)
        proxied = plan.proxied and dns_provider == 'cloudflare'
        if plan.dns == 'tunnel':
            target = _tunnel_target(options)
            name = settings.gatehouse_tunnel_name.strip()
            if manages_cloudflare() and options is not None and options.tunnel_id:
                detail = 'Gatehouse adds this hostname to the chosen tunnel when applied'
            elif manages_cloudflare() and name and plan.runtime == 'cluster':
                detail = 'Gatehouse creates or reuses the tunnel ' + name + ' and runs its connector when applied'
            else:
                detail = 'the owner adds this hostname to the tunnel' + ('; Gatehouse writes only the CNAME' if target else '; no DNS change is proposed')
            checks.append({'name': 'tunnel route', 'ok': True, 'detail': detail})
            if target:
                dns_changes = [{'action': 'create', 'type': 'CNAME', 'name': deployment.hostname, 'content': target, 'proxied': proxied}]
        else:
            if plan.dns == 'public':
                content = settings.gatehouse_public_address or 'public address of this network, looked up when applied'
            elif plan.dns == 'node':
                content = _node_address(db, service)
            else:
                content = settings.gatehouse_proxy_address
            if content:
                dns_changes = [{'action': 'create', 'type': 'A', 'name': deployment.hostname, 'content': content, 'proxied': proxied}]
    status = 'ready' if settings.gatehouse_live_dns else 'skipped (dry run)'
    service_dict = None
    if service is not None:
        service_dict = {'id': service.id, 'name': service.name, 'node_id': service.node_id, 'node_name': service.node_name, 'address': service.address, 'port': service.port, 'protocol': service.protocol, 'source': service.source, 'classification': service.classification, 'classification_reason': service.classification_reason, 'health': service.health, 'exposure': service.exposure, 'notes': service.notes, 'created_at': service.created_at}
    backend = ''
    if plan is not None:
        backend = plan.spec.backend_url if plan.spec else 'no proxy: clients connect to ' + (service.address or '') + ':' + str(service.port)
    return {'service': service_dict, 'backend': backend, 'hostname': deployment.hostname, 'dns_provider': dns_provider, 'dns_changes': dns_changes, 'ingress': deployment.ingress, 'tls': bool(plan and plan.spec and plan.spec.tls), 'access': deployment.access, 'status': status, 'traefik_yaml': yaml_text, 'conflicts': info['conflicts'] if info else [], 'checks': checks}


def _node_address(db, service):
    node = db.query(Node).filter(Node.id == service.node_id).first()
    return (node.tailscale_ip or '') if node else ''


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


def _remove_route(db, deployment):
    """Take the route down however it was written. Deleting something that is not there is not an error."""
    options = options_for(db, deployment)
    written = options.published_runtime if options else ''
    path = _dynamic_path(deployment)
    if os.path.exists(path):
        os.remove(path)
    if written == 'cluster' or (not written and publish_k8s.enabled()):
        try:
            publish_k8s.delete(deployment.id)
        except publish_k8s.PublishError as exc:
            raise RouteNotRemoved('the route could not be removed from the cluster: ' + str(exc)) from None


def _tunnel_connection(db, deployment):
    domain, conn = domain_for(db, deployment.hostname)
    if conn is None or conn.provider != 'cloudflare':
        raise cloudflare_outside.OutsideRefused('a tunnel needs a Cloudflare DNS connection covering this hostname')
    try:
        return domain, dns_ops.read_credential(conn)
    except dns_ops.CredentialUnreadable:
        raise cloudflare_outside.OutsideError('could not read the DNS credential') from None


def _ensure_tunnel(db, deployment, plan):
    """Create or reuse the remotely-managed tunnel GATEHOUSE_TUNNEL_NAME names, and run its connector in this
    namespace. Only from apply, and only with the setting on and managing Cloudflare: without it the owner still
    picks a tunnel, as before. The connector token goes straight to the Secret; it is never logged or audited."""
    settings = get_settings()
    name = settings.gatehouse_tunnel_name.strip()
    if plan.dns != 'tunnel' or not manages_cloudflare() or not name:
        return
    options = options_for(db, deployment, create=True)
    if options.tunnel_id:
        return
    if plan.runtime != 'cluster':
        raise cloudflare_outside.OutsideRefused('the tunnel connector runs inside the cluster: set GATEHOUSE_PUBLISHER=cluster and run Gatehouse in it')
    domain, token = _tunnel_connection(db, deployment)
    try:
        found = asyncio.run(cloudflare_outside.ensure_tunnel(token, domain.zone, name))
    except asyncio.TimeoutError:
        raise cloudflare_outside.OutsideError('creating the tunnel timed out') from None
    except (cloudflare_outside.OutsideRefused, cloudflare_outside.OutsideError):
        raise
    except Exception as exc:
        raise cloudflare_outside.OutsideError('the tunnel could not be created: ' + type(exc).__name__) from None
    try:
        publish_k8s.apply_tunnel_connector(namespace=publish_k8s.current_namespace(), secret_name=settings.gatehouse_tunnel_connector + '-token',
                                            deployment_name=settings.gatehouse_tunnel_connector, image=settings.gatehouse_tunnel_image,
                                            token=found['token'], key=settings.gatehouse_tunnel_token_key)
    except Exception as exc:
        raise cloudflare_outside.OutsideError('the tunnel connector could not be written: ' + type(exc).__name__) from None
    options.tunnel_id = found['id']
    db.commit()
    audit.record(db, 'api', 'tunnel.ensured', 'deployment', deployment.id, {'tunnel': found['id'], 'name': name})


def _add_tunnel_rule(db, deployment, plan):
    """Only from apply. Without permission to manage Cloudflare, or without a chosen tunnel, the owner adds the hostname."""
    options = options_for(db, deployment)
    if plan.dns != 'tunnel' or not manages_cloudflare() or options is None or not options.tunnel_id:
        return
    origin = get_settings().gatehouse_tunnel_origin
    if not origin:
        raise cloudflare_outside.OutsideRefused('set GATEHOUSE_TUNNEL_ORIGIN to this proxy as the tunnel host reaches it')
    domain, token = _tunnel_connection(db, deployment)
    try:
        added = asyncio.run(cloudflare_outside.add_tunnel_hostname(token, domain.zone, options.tunnel_id, deployment.hostname, origin,
                                                                   no_tls_verify=plan.spec.tls and not plan.spec.cert_resolver))
    except cloudflare_outside.OutsideUncertain:
        # It may be there: remember it, so that undoing this publication tries to take it out again.
        options.tunnel_service = origin
        db.commit()
        raise
    if added:
        options.tunnel_service = origin
        db.commit()
        audit.record(db, 'api', 'tunnel.hostname_added', 'deployment', deployment.id, {'hostname': deployment.hostname, 'tunnel': options.tunnel_id})


def _remove_tunnel_rule(db, deployment):
    """Remove the tunnel rule this deployment added. Returns notes for anything left behind."""
    options = options_for(db, deployment)
    if options is None or not options.tunnel_service:
        return []
    if not manages_cloudflare():
        return ['the tunnel hostname was left in place: managing Cloudflare is switched off']
    try:
        domain, token = _tunnel_connection(db, deployment)
        removed = asyncio.run(cloudflare_outside.remove_tunnel_hostname(token, domain.zone, options.tunnel_id, deployment.hostname, options.tunnel_service))
    except (cloudflare_outside.OutsideRefused, cloudflare_outside.OutsideError) as exc:
        return ['the tunnel hostname was left in place: ' + str(exc)]
    except Exception as exc:
        logger.error('tunnel cleanup failed unexpectedly for deployment %s: %s', deployment.id, type(exc).__name__)
        return ['the tunnel hostname was left in place: unexpected error']
    options.tunnel_service = ''
    db.commit()
    audit.record(db, 'api', 'tunnel.hostname_removed', 'deployment', deployment.id, {'hostname': deployment.hostname, 'removed': removed})
    return [] if removed else ['the tunnel rule Gatehouse added was already changed or gone: nothing was removed']


def wrote_dns_record(db, deployment):
    return db.query(AuditEvent).filter(AuditEvent.action.in_(['dns.record_write_started', 'dns.record_written']), AuditEvent.target_id == deployment.id).first() is not None


async def _publish_record(hostname, plan, domain, conn, node_address, tunnel_target, *, before_write=None):
    settings = get_settings()
    public_address = await dns_records.detect_public_address() if plan.dns == 'public' else ''
    kind = {'public': 'direct', 'tunnel': 'tunnel'}.get(plan.dns, 'tailscale')
    record = dns_records.desired_record(conn.provider, kind, hostname, public_address=public_address,
                                        proxy_address=node_address if plan.dns == 'node' else settings.gatehouse_proxy_address,
                                        tunnel_target=tunnel_target, proxied=plan.proxied and conn.provider == 'cloudflare')
    return await dns_records.publish(conn, domain.zone, hostname, record, before_write=before_write)


def _write_dns(db, deployment, plan, service):
    """Only reached from apply, so only for an approved deployment, and only with real DNS switched on."""
    target = _tunnel_target(options_for(db, deployment))
    if not get_settings().gatehouse_live_dns or (plan.dns == 'tunnel' and not target):
        return
    domain, conn = domain_for(db, deployment.hostname)
    if conn is None:
        raise dns_records.DnsRefused('no DNS connection covers this hostname')
    def before_write():
        audit.record(db, 'api', 'dns.record_write_started', 'deployment', deployment.id, {'name': deployment.hostname})

    written = asyncio.run(_publish_record(deployment.hostname, plan, domain, conn, _node_address(db, service), target, before_write=before_write))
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
        return _undo(db, deployment, 'apply failed unexpectedly')


def _undo(db, deployment, reason):
    """Never leave anything published for a publication that failed."""
    notes = _remove_tunnel_rule(db, deployment)
    try:
        _remove_route(db, deployment)
    except Exception:
        return _finish(db, deployment, 'VERIFICATION_FAILED', [reason, 'the route could not be removed: disable it'] + notes)
    return _finish(db, deployment, 'APPLY_FAILED', [reason] + notes + _remove_dns(db, deployment))


def _publish(db, deployment, info):
    traefik = _traefik()
    plan = info['plan']
    store = traefik.RevisionStore(_revision_dir(deployment))
    options = options_for(db, deployment, create=True)
    # Recorded before anything is written, so a half-finished publication is still removed the right way.
    options.published_runtime = plan.runtime if plan.route == 'proxy' else 'none'
    db.commit()
    if plan.route == 'proxy' and plan.runtime == 'cluster':
        try:
            manifests = publish_k8s.apply_route(plan.spec, namespace=publish_k8s.current_namespace(), auth_secret=get_settings().gatehouse_basic_auth_secret)
        except publish_k8s.PublishError as exc:
            return _finish(db, deployment, 'APPLY_FAILED', [str(exc)])
        deployment.revision = store.save(publish_k8s.render(manifests))
        try:
            present = publish_k8s.exists(deployment.id)
        except publish_k8s.PublishError:
            present = False
        if not present:
            return _finish(db, deployment, 'VERIFICATION_FAILED', ['the route could not be read back from the cluster'])
    elif plan.route == 'proxy':
        path = _dynamic_path(deployment)
        yaml_text = traefik.render_yaml(info['config'])
        traefik.write_atomic(path, yaml_text)
        deployment.revision = store.save(yaml_text)
        if not os.path.exists(path):
            return _finish(db, deployment, 'VERIFICATION_FAILED', ['traefik file missing after write'])
    try:
        _ensure_tunnel(db, deployment, plan)
        _add_tunnel_rule(db, deployment, plan)
    except (cloudflare_outside.OutsideRefused, cloudflare_outside.OutsideError) as exc:
        return _undo(db, deployment, 'tunnel: ' + str(exc))
    try:
        _write_dns(db, deployment, plan, info['service'])
    except (dns_records.DnsRefused, dns_records.DnsError) as exc:
        return _undo(db, deployment, 'DNS: ' + str(exc))
    return _finish(db, deployment, 'ACTIVE')


def rollback_deployment(db, deployment):
    if 'ROLLED_BACK' not in ALLOWED_TRANSITIONS.get(deployment.state, []):
        raise ValueError('cannot move from ' + deployment.state + ' to ROLLED_BACK')
    options = options_for(db, deployment)
    # A public cluster route is always taken down: restoring an older copy of it would leave it open to the internet.
    if (options is None and not publish_k8s.enabled()) or (options is not None and options.published_runtime == 'file'):
        traefik = _traefik()
        store = traefik.RevisionStore(_revision_dir(deployment))
        text = store.previous(deployment.revision) if deployment.revision else None
        if text is not None:
            traefik.write_atomic(_dynamic_path(deployment), text)
            ids = store.list()
            deployment.revision = ids[ids.index(deployment.revision) - 1]
            return _finish(db, deployment, 'ROLLED_BACK')
    _remove_route(db, deployment)
    return _finish(db, deployment, 'ROLLED_BACK', _remove_tunnel_rule(db, deployment) + _remove_dns(db, deployment))


def disable_deployment(db, deployment):
    if 'DISABLED' not in ALLOWED_TRANSITIONS.get(deployment.state, []):
        raise ValueError('cannot move from ' + deployment.state + ' to DISABLED')
    _remove_route(db, deployment)
    return _finish(db, deployment, 'DISABLED', _remove_tunnel_rule(db, deployment) + _remove_dns(db, deployment))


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
