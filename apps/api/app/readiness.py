"""What a publication still needs: what is ready, what Gatehouse does itself, and what only the owner can do.

Nothing here changes anything. It never raises for a failed check: a check that cannot be made says so.
"""
from __future__ import annotations

import asyncio
import logging

from app import basic_auth, cloudflare_outside, dns_ops, publish_k8s
from app.config import get_settings
from app.deploy import _node_address, domain_for, options_for, plan_of
from app.models import AuditEvent, Service
from app.plan import resolver_for
from app.workers.health import _allow
from app.workers.probe_timing import probe_with_timing

logger = logging.getLogger(__name__)


def _item(key, title, status, who, detail, action=None):
    return {'key': key, 'title': title, 'status': status, 'who': who, 'detail': detail, 'action': action}


def _action(action_id, label, confirm=None, value=''):
    return {'id': action_id, 'label': label, 'confirm': confirm, 'value': value}


def _backend(deployment, service, plan):
    title = 'The service answers'
    port = str(service.port)
    if plan.protocol == 'tcp':
        result = probe_with_timing('tcp://' + service.address + ':' + port, _allow(), timeout=3)
        if not result.allowed:
            return _item('backend', title, 'info', 'you', 'Gatehouse may not probe this address; add its range to GATEHOUSE_PROBE_ALLOW to check it.')
        if result.up:
            return _item('backend', title, 'ok', 'gatehouse', 'The port accepts connections.')
        return _item('backend', title, 'blocked', 'you', 'The port does not accept connections: ' + result.error + '.')
    spec = plan.spec
    url = spec.backend_url + '/'
    https = spec.backend_url.startswith('https://')
    host = spec.host_header or deployment.hostname

    def probe(host_header, verify):
        return probe_with_timing(url, _allow(), timeout=3, host_header=host_header, verify_tls=verify)

    result = probe(host, https and not spec.skip_tls_verify)
    if not result.allowed:
        return _item('backend', title, 'info', 'you', 'Gatehouse may not probe this address; add its range to GATEHOUSE_PROBE_ALLOW to check it.')
    if https and not spec.skip_tls_verify and result.error == 'tls error' and probe(host, False).status_code:
        return _item('backend', title, 'todo', 'you', 'The service has a certificate that does not verify. Accept it for this publication, or give the service a trusted certificate.',
                     _action('skip_tls_verify', 'Accept its certificate'))
    status = result.status_code
    if status in (400, 403, 421):
        for candidate in ('localhost:' + port, '127.0.0.1:' + port):
            other = probe(candidate, https and not spec.skip_tls_verify)
            if other.status_code and other.status_code < 400:
                return _item('backend', title, 'todo', 'you', 'The service answers ' + str(status) + ' to the host name ' + host + ' but accepts ' + candidate + '. Send that as the Host header.',
                             _action('set_host_header', 'Send ' + candidate, value=candidate))
        if status != 403:
            return _item('backend', title, 'todo', 'you', 'The service answers ' + str(status) + ' to the host name ' + host + '. Allow that name in the service, or set the Host header it expects.')
        return _item('backend', title, 'info', 'you', 'The service answers 403. If that is its own sign-in, nothing is needed; otherwise allow the host name ' + host + ' in the service.')
    if status and status < 500:
        return _item('backend', title, 'ok', 'gatehouse', 'It answers ' + str(status) + ' to the host name ' + host + '.')
    return _item('backend', title, 'blocked', 'you', 'The service does not answer properly: ' + (result.error or 'status ' + str(status)) + '.')


def _address(db, deployment, service, plan, options):
    settings = get_settings()
    title = 'Where the name points'
    if plan.dns in ('proxy', 'node') and settings.gatehouse_live_dns and not settings.gatehouse_private_dns:
        return _item('address', title, 'blocked', 'you', 'Live DNS would put a tailnet address in public DNS. Set GATEHOUSE_PRIVATE_DNS=1 to allow private records.')
    if plan.dns == 'proxy':
        if settings.gatehouse_proxy_address:
            return _item('address', title, 'ok', 'gatehouse', 'The record points at the proxy, ' + settings.gatehouse_proxy_address + '. Only devices that can reach that address get in.')
        return _item('address', title, 'blocked', 'you', 'Set GATEHOUSE_PROXY_ADDRESS to the address your devices reach the proxy on.')
    if plan.dns == 'node':
        return _item('address', title, 'ok', 'gatehouse', 'The record points straight at the node, ' + _node_address(db, service) + '; clients connect to port ' + str(service.port) + ' and your tailnet rules decide who may.')
    if plan.dns == 'public':
        return _item('address', title, 'ok', 'gatehouse', 'The record points at ' + (settings.gatehouse_public_address or 'the public address of this network, looked up when applied and kept up to date') + '.')
    tunnel = options.tunnel_id if options else ''
    managed = settings.gatehouse_live_dns and settings.gatehouse_manage_cloudflare
    if not tunnel:
        name = settings.gatehouse_tunnel_name.strip()
        if name and managed and plan.runtime == 'cluster':
            if not settings.gatehouse_tunnel_origin:
                return _item('address', title, 'blocked', 'you', 'Set GATEHOUSE_TUNNEL_ORIGIN to this proxy as the machine running the tunnel reaches it.')
            return _item('address', title, 'ok', 'gatehouse', 'Applying creates or reuses the tunnel ' + name + ', runs its connector in this namespace, and points this name at it.')
        if settings.gatehouse_tunnel_target:
            return _item('address', title, 'todo', 'you', 'The record points at ' + settings.gatehouse_tunnel_target + '. Add this hostname to that tunnel yourself, or pick a tunnel in the options.')
        return _item('address', title, 'todo', 'you', 'Pick a tunnel in the options.')
    if not managed:
        return _item('address', title, 'todo', 'you', 'Add this hostname to the chosen tunnel yourself, or set GATEHOUSE_MANAGE_CLOUDFLARE=1 and GATEHOUSE_LIVE_DNS=1 so Gatehouse adds it.')
    if not settings.gatehouse_tunnel_origin:
        return _item('address', title, 'blocked', 'you', 'Set GATEHOUSE_TUNNEL_ORIGIN to this proxy as the machine running the tunnel reaches it.')
    return _item('address', title, 'ok', 'gatehouse', 'Applying adds this hostname to the chosen tunnel, pointing at ' + settings.gatehouse_tunnel_origin + '.')


def _certificate(db, plan, domain, conn):
    title = 'Certificate'
    if plan.spec is None or not plan.spec.tls:
        return None
    if plan.protocol == 'tcp':
        return _item('certificate', title, 'info', 'you', 'The proxy passes TLS straight through by server name: the service itself needs the certificate, and clients must connect with TLS using this host name.')
    resolver = plan.spec.cert_resolver
    if not resolver:
        return _item('certificate', title, 'info', 'you', 'No certificate resolver is set, so the proxy serves its default certificate.')
    base = 'The proxy gets it with the resolver ' + resolver + '.'
    if resolver != resolver_for('private', plan.runtime):
        return _item('certificate', title, 'ok', 'gatehouse', base)
    if domain is None or conn is None or conn.provider != 'cloudflare':
        return _item('certificate', title, 'info', 'you', base + ' If that resolver proves ownership through DNS, give the proxy a token for this zone.')
    stored = db.query(AuditEvent).filter(AuditEvent.action == 'certificate_token.stored', AuditEvent.target_id == domain.id).first()
    if stored is not None:
        return _item('certificate', title, 'ok', 'gatehouse', base + ' Gatehouse has given it a DNS token; the proxy reads a new token only after a restart.')
    settings = get_settings()
    action = _action('store_cert_token', 'Give the proxy this DNS token', 'zone') if settings.gatehouse_live_dns and settings.gatehouse_manage_cloudflare else None
    return _item('certificate', title, 'info', 'you', base + ' Gatehouse has not given it a DNS token. If the proxy already has one, nothing is needed.', action)


def _zone_settings(plan, domain, conn):
    title = 'Cloudflare zone settings'
    if not plan.proxied or domain is None or conn is None or conn.provider != 'cloudflare':
        return None
    settings = get_settings()
    if not settings.gatehouse_live_dns:
        return _item('zone_settings', title, 'info', 'you', 'Gatehouse reads them once GATEHOUSE_LIVE_DNS=1.')
    try:
        found = asyncio.run(cloudflare_outside.read_zone_settings(dns_ops.read_credential(conn), domain.zone))
    except (cloudflare_outside.OutsideRefused, cloudflare_outside.OutsideError) as exc:
        return _item('zone_settings', title, 'info', 'you', 'Could not read them: ' + str(exc) + '.')
    except Exception as exc:
        logger.warning('zone settings could not be read: %s', type(exc).__name__)
        return _item('zone_settings', title, 'info', 'you', 'Could not read them.')
    short = [item for item in found if not item['ok']]
    if not short:
        return _item('zone_settings', title, 'ok', 'gatehouse', 'Encryption, origin certificate, HTTPS redirect and minimum TLS are as recommended.')
    listed = ', '.join(item['id'] + ' is ' + str(item['current']) + ' (recommended ' + item['recommended'] + ')' for item in short)
    action = _action('apply_zone_settings', 'Apply to the whole zone', 'zone') if settings.gatehouse_manage_cloudflare else None
    tail = ' Changing them affects every hostname in ' + domain.zone + '.'
    return _item('zone_settings', title, 'todo', 'you', listed + '.' + tail, action)


def readiness(db, deployment) -> dict:
    service = db.query(Service).filter(Service.id == deployment.service_id).first()
    if service is None:
        return {'supported': False, 'reason': 'service not found', 'runtime': '', 'route': '', 'dns': '', 'domain_id': None, 'zone': None, 'items': []}
    plan = plan_of(db, deployment, service)
    options = options_for(db, deployment)
    domain, conn = domain_for(db, deployment.hostname)
    settings = get_settings()
    result = {'supported': plan.supported, 'reason': plan.reason, 'runtime': plan.runtime, 'route': plan.route, 'dns': plan.dns,
              'domain_id': domain.id if domain else None, 'zone': domain.zone if domain else None}
    if not plan.supported:
        result['items'] = [_item('case', 'This combination', 'blocked', 'you', plan.reason)]
        return result
    items = []
    if plan.route == 'name_only':
        items.append(_item('route', 'Route', 'info', 'gatehouse', 'Raw TCP kept private needs no proxy: Gatehouse only gives the node a name.'))
    else:
        if plan.runtime == 'cluster' and not publish_k8s.enabled():
            items.append(_item('route', 'Route', 'blocked', 'you', 'The publisher is set to cluster but Gatehouse is not running in a cluster. Set GATEHOUSE_PUBLISHER=file.'))
        else:
            where = 'as objects in the cluster' if plan.runtime == 'cluster' else 'as a file the proxy watches'
            only = ' Only ' + ', '.join(plan.spec.allow_cidrs) + ' may connect.' if plan.spec.allow_cidrs else ''
            items.append(_item('route', 'Route', 'ok', 'gatehouse', 'Applying writes it ' + where + ' on the entry point ' + plan.spec.entrypoint + '.' + only))
    if plan.auth:
        if basic_auth.users_line() is not None:
            items.append(_item('sign_in', 'Sign-in', 'ok', 'gatehouse', 'Visitors must give the stored username and password.'))
        else:
            items.append(_item('sign_in', 'Sign-in', 'blocked', 'you', 'Save a username and password for public routes first.'))
    if service.address:
        items.append(_backend(deployment, service, plan))
    else:
        items.append(_item('backend', 'The service answers', 'blocked', 'you', 'The service has no address: register its node with one.'))
    if conn is None:
        items.append(_item('dns_connection', 'DNS connection', 'blocked' if settings.gatehouse_live_dns else 'todo', 'you', 'Add a DNS connection and the domain that covers this hostname.'))
    else:
        items.append(_item('dns_connection', 'DNS connection', 'ok', 'gatehouse', 'The domain ' + domain.zone + ' uses ' + conn.provider + '.'))
    if settings.gatehouse_live_dns:
        items.append(_item('live_dns', 'Real DNS', 'ok', 'gatehouse', 'Applying writes the record at the provider.'))
    else:
        items.append(_item('live_dns', 'Real DNS', 'todo', 'you', 'Real DNS is switched off: applying writes no record. Set GATEHOUSE_LIVE_DNS=1 to let Gatehouse write it.'))
    items.append(_address(db, deployment, service, plan, options))
    items.extend(item for item in (_certificate(db, plan, domain, conn), _zone_settings(plan, domain, conn)) if item)
    if plan.spec is not None and plan.spec.tls and plan.protocol == 'http' and plan.runtime == 'cluster' and plan.dns != 'public' and not plan.spec.own_tls:
        items.append(_item('tls_option', 'TLS requirements', 'info', 'you', 'This route inherits the proxy default TLS option. If that demands a client certificate, set GATEHOUSE_PRIVATE_TLS_OPTION=own.'))
    if plan.dns == 'public':
        entry = plan.spec.entrypoint
        items.append(_item('router', 'Router', 'info', 'you', 'Gatehouse cannot see your router. The public port must be forwarded to the proxy entry point ' + entry + '.'))
    result['items'] = items
    return result
