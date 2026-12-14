'''Publish approved routes to the cluster Traefik entry points.

Creates objects only in the Gatehouse own namespace, only with the
managed-by label. Uses the in-cluster Kubernetes API over httpx with
the ServiceAccount token and CA. Outside a cluster only a caller
supplied transport works, for mock checks.
'''
from __future__ import annotations

import ipaddress
import json
import os
import re
import ssl
import urllib.parse
from urllib.parse import urlparse

import httpx
import yaml

from app.config import get_settings
from app.plan import in_cluster, valid_host_header
from gatehouse_proxy.traefik import OWN_TLS, allowed_ranges, is_valid_hostname


class PublishError(Exception):
    pass


SA_DIR = '/var/run/secrets/kubernetes.io/serviceaccount'
MANAGED_BY = 'gatehouse'
_ROUTE_ID_RE = re.compile(r'^[a-z0-9-]{1,40}$')
_NAME63_RE = re.compile(r'^[a-z0-9-]{1,63}$')
_VALID_ACCESS = ('private', 'public', 'public_auth')
_TRAEFIK = '/apis/traefik.io/v1alpha1/namespaces/'
_TRAEFIK_PLURALS = {'Middleware': 'middlewares', 'IngressRoute': 'ingressroutes', 'IngressRouteTCP': 'ingressroutetcps',
                    'ServersTransport': 'serverstransports', 'TLSOption': 'tlsoptions'}
# Everything one route can own, the objects that carry traffic first.
_ROUTE_OBJECTS = (('IngressRoute', ''), ('IngressRouteTCP', ''), ('Middleware', ''), ('Middleware', '-allow'), ('Middleware', '-host'),
                  ('ServersTransport', '-tls'), ('Endpoints', ''), ('Service', ''))
# Kinds an older permission set may not mention. Nothing can have been created under such a set.
_LATER_KINDS = ('IngressRouteTCP', 'ServersTransport')
_TIMEOUT = 15.0


def enabled():
    """Whether there is a cluster to publish into. Which entry points exist is decided in app/plan.py."""
    return in_cluster()


def current_namespace():
    path = os.path.join(SA_DIR, 'namespace')
    try:
        with open(path) as handle:
            value = handle.read().strip()
    except OSError:
        return 'gatehouse'
    return value or 'gatehouse'


def _validate_route_id(route_id):
    if not isinstance(route_id, str) or not _ROUTE_ID_RE.fullmatch(route_id):
        raise PublishError('invalid route_id')


def _validate_k8s_name(value, what):
    if not isinstance(value, str) or not _NAME63_RE.fullmatch(value):
        raise PublishError('invalid ' + what)


def _parse_backend(backend_url, schemes):
    if not isinstance(backend_url, str) or not backend_url:
        raise PublishError('invalid backend_url')
    try:
        parsed = urlparse(backend_url)
    except ValueError:
        raise PublishError('invalid backend_url')
    if parsed.scheme not in schemes:
        raise PublishError('invalid backend_url scheme')
    if parsed.username is not None or parsed.password is not None:
        raise PublishError('invalid backend_url')
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise PublishError('invalid backend_url')
    host = parsed.hostname
    if not host:
        raise PublishError('invalid backend_url host')
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise PublishError('backend host is not a literal IPv4 address')
    if ip.version != 4:
        raise PublishError('backend host is not a literal IPv4 address')
    if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        raise PublishError('backend host is not allowed')
    try:
        port = parsed.port
    except ValueError:
        raise PublishError('invalid backend_url port')
    if port is None or not 1 <= port <= 65535:
        raise PublishError('invalid backend_url port')
    return str(ip), port, parsed.scheme


def build_route_manifests(spec, *, namespace, auth_secret, allow_kind='ipAllowList'):
    """allow_kind: the name this proxy's Middleware gives a source list (ipAllowList, or ipWhiteList before Traefik 3)."""
    _validate_route_id(spec.id)
    if spec.access not in _VALID_ACCESS:
        raise PublishError('invalid access')
    if not is_valid_hostname(spec.hostname):
        raise PublishError('invalid hostname')
    if spec.protocol not in ('http', 'tcp'):
        raise PublishError('invalid protocol')
    if spec.protocol == 'tcp' and spec.access != 'public':
        raise PublishError('a TCP route has no way to restrict or sign in visitors')
    if spec.host_header and not valid_host_header(spec.host_header):
        raise PublishError('invalid Host header')
    host, port, scheme = _parse_backend(spec.backend_url, ('tcp',) if spec.protocol == 'tcp' else ('http', 'https'))
    entrypoint = spec.entrypoint or ('websecure' if spec.tls else 'web')
    _validate_k8s_name(entrypoint, 'entrypoint')
    _validate_k8s_name(auth_secret, 'auth_secret')
    if spec.cert_resolver and not _NAME63_RE.fullmatch(spec.cert_resolver):
        raise PublishError('invalid cert_resolver')
    if not isinstance(namespace, str) or not namespace:
        raise PublishError('invalid namespace')
    name = 'gh-' + spec.id

    def obj(kind, suffix='', **body):
        api = 'v1' if kind in ('Service', 'Endpoints') else 'traefik.io/v1alpha1'
        meta = {'name': name + suffix, 'namespace': namespace, 'labels': {'app.kubernetes.io/managed-by': MANAGED_BY, 'gatehouse.io/route': spec.id}}
        return {'apiVersion': api, 'kind': kind, 'metadata': meta, **body}

    manifests = [obj('Service', spec={'ports': [{'name': 'backend', 'port': port, 'targetPort': port, 'protocol': 'TCP'}]}),
                 obj('Endpoints', subsets=[{'addresses': [{'ip': host}], 'ports': [{'name': 'backend', 'port': port, 'protocol': 'TCP'}]}])]
    if spec.protocol == 'tcp':
        route = {'match': 'HostSNI(`' + spec.hostname + '`)', 'services': [{'name': name, 'port': port}]}
        manifests.append(obj('IngressRouteTCP', spec={'entryPoints': [entrypoint], 'routes': [route], 'tls': {'passthrough': True}}))
        return manifests
    middlewares = []
    if spec.access == 'private':
        try:
            ranges = allowed_ranges(spec)
        except ValueError:
            raise PublishError('invalid allowed range') from None
        middlewares.append(obj('Middleware', '-allow', spec={allow_kind: {'sourceRange': ranges}}))
    elif spec.access == 'public_auth':
        middlewares.append(obj('Middleware', spec={'basicAuth': {'secret': auth_secret, 'removeHeader': True}}))
    if spec.host_header:
        middlewares.append(obj('Middleware', '-host', spec={'headers': {'customRequestHeaders': {'Host': spec.host_header}}}))
    backend = {'name': name, 'port': port, 'scheme': scheme}
    if spec.skip_tls_verify and scheme == 'https':
        manifests.append(obj('ServersTransport', '-tls', spec={'insecureSkipVerify': True}))
        backend['serversTransport'] = name + '-tls'
    rule = {'match': 'Host(`' + spec.hostname + '`)', 'kind': 'Rule', 'services': [backend]}
    if middlewares:
        rule['middlewares'] = [{'name': item['metadata']['name']} for item in middlewares]
    ingress = {'entryPoints': [entrypoint], 'routes': [rule]}
    if spec.tls:
        ingress['tls'] = {'certResolver': spec.cert_resolver} if spec.cert_resolver else {}
        if spec.own_tls:
            # Shared by the routes that must not inherit the proxy's default requirements; it carries no route label.
            shared = {'name': OWN_TLS, 'namespace': namespace, 'labels': {'app.kubernetes.io/managed-by': MANAGED_BY}}
            manifests.append({'apiVersion': 'traefik.io/v1alpha1', 'kind': 'TLSOption', 'metadata': shared, 'spec': {'minVersion': 'VersionTLS12'}})
            ingress['tls']['options'] = {'name': OWN_TLS, 'namespace': namespace}
    # The route goes last: whatever restricts it exists before anything can reach it.
    return manifests + middlewares + [obj('IngressRoute', spec=ingress)]


def render(manifests):
    text = yaml.safe_dump_all(list(manifests or []), sort_keys=False)
    return '# managed-by=gatehouse' + chr(10) + text


def _client(transport=None):
    if transport is not None:
        return httpx.Client(base_url='https://kubernetes.invalid', transport=transport, timeout=_TIMEOUT, headers={'Authorization': 'Bearer test', 'Accept': 'application/json'})
    host = os.environ.get('KUBERNETES_SERVICE_HOST', '')
    port = os.environ.get('KUBERNETES_SERVICE_PORT', '443') or '443'
    token_path = os.path.join(SA_DIR, 'token')
    ca_path = os.path.join(SA_DIR, 'ca.crt')
    try:
        with open(token_path) as handle:
            token = handle.read().strip()
    except OSError as exc:
        raise PublishError('GET ServiceAccount token failed: ' + type(exc).__name__) from None
    hostport = '[' + host + ']' if ':' in host else host
    base_url = 'https://' + hostport + ':' + port
    verify = ssl.create_default_context(cafile=ca_path if os.path.isfile(ca_path) else None)
    return httpx.Client(base_url=base_url, transport=transport, timeout=_TIMEOUT, verify=verify, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})


def _object_url(manifest):
    meta = manifest.get('metadata') or {}
    namespace = meta.get('namespace') or current_namespace()
    name = meta.get('name') or ''
    kind = manifest.get('kind') or ''
    ns = urllib.parse.quote(str(namespace), safe='')
    nm = urllib.parse.quote(str(name), safe='')
    if kind == 'Service':
        return '/api/v1/namespaces/' + ns + '/services/' + nm
    if kind == 'Endpoints':
        return '/api/v1/namespaces/' + ns + '/endpoints/' + nm
    if kind == 'Secret':
        return '/api/v1/namespaces/' + ns + '/secrets/' + nm
    if kind == 'Deployment':
        return '/apis/apps/v1/namespaces/' + ns + '/deployments/' + nm
    if kind in _TRAEFIK_PLURALS:
        return _TRAEFIK + ns + '/' + _TRAEFIK_PLURALS[kind] + '/' + nm
    raise PublishError('unsupported kind')


def _is_managed(payload):
    if not isinstance(payload, dict):
        return False
    meta = payload.get('metadata') or {}
    labels = meta.get('labels') or {}
    return labels.get('app.kubernetes.io/managed-by') == MANAGED_BY


def _ensure_absent_or_managed(client, manifest):
    kind = manifest.get('kind') or ''
    url = _object_url(manifest)
    try:
        response = client.get(url)
    except httpx.HTTPError as exc:
        raise PublishError('GET ' + kind + ' failed: ' + type(exc).__name__) from None
    if response.status_code == 404:
        return
    if response.status_code != 200:
        raise PublishError('GET ' + kind + ' failed: ' + str(response.status_code))
    try:
        payload = response.json()
    except ValueError:
        raise PublishError('GET ' + kind + ' failed: invalid response') from None
    if not _is_managed(payload):
        raise PublishError('refusing to apply ' + kind + ': existing object is not managed by gatehouse')


def _patch_apply(client, manifest):
    kind = manifest.get('kind') or ''
    url = _object_url(manifest)
    try:
        response = client.patch(url, params={'fieldManager': 'gatehouse', 'force': 'true'}, headers={'Content-Type': 'application/apply-patch+yaml'}, content=json.dumps(manifest).encode('utf-8'))
    except httpx.HTTPError as exc:
        raise PublishError('PATCH ' + kind + ' failed: ' + type(exc).__name__) from None
    if response.status_code not in (200, 201):
        raise PublishError('PATCH ' + kind + ' failed: ' + str(response.status_code))


def apply(manifests, *, transport=None):
    manifests = list(manifests or [])
    if not manifests:
        return
    first = manifests[0]
    labels = ((first.get('metadata') or {}).get('labels') or {})
    route_id = labels.get('gatehouse.io/route') or ''
    if not route_id:
        name = (first.get('metadata') or {}).get('name') or ''
        if isinstance(name, str) and name.startswith('gh-'):
            route_id = name[3:]
    try:
        with _client(transport) as client:
            for manifest in manifests:
                _ensure_absent_or_managed(client, manifest)
                _patch_apply(client, manifest)
    except PublishError:
        if route_id:
            try:
                delete(route_id, transport=transport)
            except Exception:
                pass
        raise
    except Exception as exc:
        if route_id:
            try:
                delete(route_id, transport=transport)
            except Exception:
                pass
        raise PublishError('apply failed: ' + type(exc).__name__) from None


def _source_list_kept(manifests, transport):
    """Whether the cluster really stored the source list. A proxy that does not know the field may drop it silently."""
    for manifest in manifests:
        wanted = manifest.get('spec') or {}
        if manifest.get('kind') != 'Middleware' or not (set(wanted) & {'ipAllowList', 'ipWhiteList'}):
            continue
        try:
            with _client(transport) as client:
                response = client.get(_object_url(manifest))
            stored = response.json().get('spec') if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            stored = None
        return isinstance(stored, dict) and all(stored.get(key) == value for key, value in wanted.items())
    return True


def apply_route(spec, *, namespace, auth_secret, transport=None):
    """Apply one route and return the objects written. Traefik before 3 calls a source list ipWhiteList, so both names are tried."""
    failure = None
    for allow_kind in ('ipAllowList', 'ipWhiteList'):
        manifests = build_route_manifests(spec, namespace=namespace, auth_secret=auth_secret, allow_kind=allow_kind)
        try:
            apply(manifests, transport=transport)
        except PublishError as exc:
            failure = failure or exc
            if spec.access == 'private' and str(exc).startswith('PATCH Middleware'):
                continue
            raise
        if _source_list_kept(manifests, transport):
            return manifests
        delete(spec.id, transport=transport)
        failure = failure or PublishError('the cluster did not keep the list of allowed sources')
    raise failure


def delete(route_id, *, transport=None):
    _validate_route_id(route_id)
    namespace = current_namespace()
    failures = []
    with _client(transport) as client:
        for kind, suffix in _ROUTE_OBJECTS:
            manifest = {'kind': kind, 'metadata': {'name': 'gh-' + route_id + suffix, 'namespace': namespace}}
            url = _object_url(manifest)
            try:
                response = client.get(url)
            except httpx.HTTPError as exc:
                failures.append(kind + ': GET failed: ' + type(exc).__name__)
                continue
            if response.status_code == 404 or (response.status_code == 403 and kind in _LATER_KINDS):
                continue
            if response.status_code != 200:
                failures.append(kind + ': GET failed: ' + str(response.status_code))
                continue
            try:
                payload = response.json()
            except ValueError:
                failures.append(kind + ': GET failed: invalid response')
                continue
            if not _is_managed(payload):
                failures.append(kind + ': existing object is not managed by gatehouse')
                continue
            try:
                removed = client.delete(url)
            except httpx.HTTPError as exc:
                failures.append(kind + ': DELETE failed: ' + type(exc).__name__)
                continue
            if removed.status_code not in (200, 202, 204, 404):
                failures.append(kind + ': DELETE failed: ' + str(removed.status_code))
    if failures:
        raise PublishError('delete failed: ' + ', '.join(failures))


def exists(route_id, *, transport=None):
    _validate_route_id(route_id)
    namespace = current_namespace()
    with _client(transport) as client:
        for kind in ('IngressRoute', 'IngressRouteTCP'):
            manifest = {'kind': kind, 'metadata': {'name': 'gh-' + route_id, 'namespace': namespace}}
            try:
                response = client.get(_object_url(manifest))
            except httpx.HTTPError as exc:
                raise PublishError('GET ' + kind + ' failed: ' + type(exc).__name__) from None
            if response.status_code == 200:
                return True
            if response.status_code != 404 and not (response.status_code == 403 and kind in _LATER_KINDS):
                raise PublishError('GET ' + kind + ' failed: ' + str(response.status_code))
    return False


def build_tunnel_connector_manifests(*, namespace, secret_name, deployment_name, image, token, key='tunnel-token'):
    """The Secret holding the tunnel token and the Deployment running cloudflared with it. The token only travels
    to the cluster API inside the Secret; it is never returned, logged, or passed as a plain argument."""
    _validate_k8s_name(secret_name, 'secret name')
    _validate_k8s_name(deployment_name, 'deployment name')
    if not isinstance(image, str) or not image:
        raise PublishError('invalid image')
    if not isinstance(token, str) or not token:
        raise PublishError('invalid tunnel token')
    if not isinstance(key, str) or not _NAME63_RE.fullmatch(key):
        raise PublishError('invalid secret key')
    if not isinstance(namespace, str) or not namespace:
        raise PublishError('invalid namespace')
    labels = {'app.kubernetes.io/managed-by': MANAGED_BY, 'gatehouse.io/component': 'tunnel-connector'}
    pod_labels = {'app.kubernetes.io/name': deployment_name}
    secret = {'apiVersion': 'v1', 'kind': 'Secret', 'type': 'Opaque',
              'metadata': {'name': secret_name, 'namespace': namespace, 'labels': dict(labels)},
              'stringData': {key: token}}
    deployment = {'apiVersion': 'apps/v1', 'kind': 'Deployment',
                  'metadata': {'name': deployment_name, 'namespace': namespace, 'labels': {**labels, 'app.kubernetes.io/name': deployment_name}},
                  'spec': {'replicas': 1, 'selector': {'matchLabels': dict(pod_labels)},
                           'template': {'metadata': {'labels': dict(pod_labels)},
                                        'spec': {'containers': [{'name': 'cloudflared', 'image': image,
                                                                  'args': ['tunnel', '--no-autoupdate', 'run', '--token', '$(TUNNEL_TOKEN)'],
                                                                  'env': [{'name': 'TUNNEL_TOKEN',
                                                                            'valueFrom': {'secretKeyRef': {'name': secret_name, 'key': key}}}],
                                                                  'resources': {'requests': {'cpu': '50m', 'memory': '64Mi'},
                                                                                'limits': {'memory': '128Mi'}}}]}}}}
    # The Secret comes first: the connector must never start without it.
    return [secret, deployment]


def apply_tunnel_connector(*, namespace, secret_name, deployment_name, image, token, key='tunnel-token', transport=None):
    """Write (or refresh) the tunnel connector. Idempotent: running it again with the same token changes nothing."""
    manifests = build_tunnel_connector_manifests(namespace=namespace, secret_name=secret_name, deployment_name=deployment_name,
                                                  image=image, token=token, key=key)
    try:
        with _client(transport) as client:
            for manifest in manifests:
                _ensure_absent_or_managed(client, manifest)
                _patch_apply(client, manifest)
    except PublishError:
        raise
    except Exception as exc:
        raise PublishError('the connector could not be applied: ' + type(exc).__name__) from None
    return manifests


def connector_state(deployment_name, *, transport=None):
    """Whether the tunnel connector exists and is ready. Read-only, and it never reports the token."""
    manifest = {'kind': 'Deployment', 'metadata': {'name': deployment_name, 'namespace': current_namespace()}}
    try:
        with _client(transport) as client:
            response = client.get(_object_url(manifest))
    except httpx.HTTPError as exc:
        return {'present': False, 'ready': 0, 'error': 'GET failed: ' + type(exc).__name__}
    if response.status_code == 404:
        return {'present': False, 'ready': 0}
    if response.status_code != 200:
        return {'present': False, 'ready': 0, 'error': 'GET failed: ' + str(response.status_code)}
    try:
        payload = response.json()
    except ValueError:
        return {'present': False, 'ready': 0, 'error': 'invalid response'}
    status = payload.get('status') if isinstance(payload.get('status'), dict) else {}
    ready = status.get('readyReplicas') or 0
    return {'present': True, 'ready': ready if isinstance(ready, int) else 0, 'managed': _is_managed(payload)}


def write_users_secret(line, *, transport=None):
    if not isinstance(line, str) or not line:
        raise PublishError('invalid users line')
    secret = get_settings().gatehouse_basic_auth_secret
    namespace = current_namespace()
    url = '/api/v1/namespaces/' + urllib.parse.quote(namespace, safe='') + '/secrets/' + urllib.parse.quote(secret, safe='')
    body = {'stringData': {'users': line}}
    with _client(transport) as client:
        try:
            response = client.patch(url, headers={'Content-Type': 'application/merge-patch+json'}, content=json.dumps(body).encode('utf-8'))
        except httpx.HTTPError as exc:
            raise PublishError('PATCH Secret failed: ' + type(exc).__name__) from None
        if response.status_code not in (200, 201):
            raise PublishError('PATCH Secret failed: ' + str(response.status_code))
