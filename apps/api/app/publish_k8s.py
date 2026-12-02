'''Publish approved public routes to the cluster Traefik entrypoint.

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
from gatehouse_proxy.traefik import is_valid_hostname


class PublishError(Exception):
    pass


SA_DIR = '/var/run/secrets/kubernetes.io/serviceaccount'
MANAGED_BY = 'gatehouse'
_ROUTE_ID_RE = re.compile(r'^[a-z0-9-]{1,40}$')
_NAME63_RE = re.compile(r'^[a-z0-9-]{1,63}$')
_VALID_ACCESS = ('public', 'public_auth')
_TIMEOUT = 15.0


def enabled():
    try:
        entrypoint = get_settings().gatehouse_public_entrypoint
    except Exception:
        return False
    if not entrypoint:
        return False
    if not os.environ.get('KUBERNETES_SERVICE_HOST', ''):
        return False
    return os.path.isfile(os.path.join(SA_DIR, 'token'))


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


def _parse_backend(backend_url):
    if not isinstance(backend_url, str) or not backend_url:
        raise PublishError('invalid backend_url')
    try:
        parsed = urlparse(backend_url)
    except ValueError:
        raise PublishError('invalid backend_url')
    if parsed.scheme not in ('http', 'https'):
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


def build_manifests(route_id, hostname, backend_url, access, *, namespace, entrypoint, cert_resolver, auth_secret):
    _validate_route_id(route_id)
    if access not in _VALID_ACCESS:
        raise PublishError('invalid access')
    if not is_valid_hostname(hostname):
        raise PublishError('invalid hostname')
    host, port, scheme = _parse_backend(backend_url)
    _validate_k8s_name(entrypoint, 'entrypoint')
    _validate_k8s_name(auth_secret, 'auth_secret')
    if cert_resolver and not _NAME63_RE.fullmatch(cert_resolver):
        raise PublishError('invalid cert_resolver')
    if not isinstance(namespace, str) or not namespace:
        raise PublishError('invalid namespace')
    name = 'gh-' + route_id

    def _meta():
        return {'name': name, 'namespace': namespace, 'labels': {'app.kubernetes.io/managed-by': MANAGED_BY, 'gatehouse.io/route': route_id}}

    service = {'apiVersion': 'v1', 'kind': 'Service', 'metadata': _meta(), 'spec': {'ports': [{'name': 'backend', 'port': port, 'targetPort': port, 'protocol': 'TCP'}]}}
    endpoints = {'apiVersion': 'v1', 'kind': 'Endpoints', 'metadata': _meta(), 'subsets': [{'addresses': [{'ip': host}], 'ports': [{'name': 'backend', 'port': port, 'protocol': 'TCP'}]}]}
    manifests = [service, endpoints]
    if access == 'public_auth':
        middleware = {'apiVersion': 'traefik.io/v1alpha1', 'kind': 'Middleware', 'metadata': _meta(), 'spec': {'basicAuth': {'secret': auth_secret, 'removeHeader': True}}}
        manifests.append(middleware)
    rule = {'match': 'Host(`' + hostname + '`)', 'kind': 'Rule', 'services': [{'name': name, 'port': port, 'scheme': scheme}]}
    if access == 'public_auth':
        rule['middlewares'] = [{'name': name}]
    tls = {'certResolver': cert_resolver} if cert_resolver else {}
    ingress = {'apiVersion': 'traefik.io/v1alpha1', 'kind': 'IngressRoute', 'metadata': _meta(), 'spec': {'entryPoints': [entrypoint], 'routes': [rule], 'tls': tls}}
    manifests.append(ingress)
    return manifests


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
    if kind == 'Middleware':
        return '/apis/traefik.io/v1alpha1/namespaces/' + ns + '/middlewares/' + nm
    if kind == 'IngressRoute':
        return '/apis/traefik.io/v1alpha1/namespaces/' + ns + '/ingressroutes/' + nm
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


def delete(route_id, *, transport=None):
    _validate_route_id(route_id)
    name = 'gh-' + route_id
    namespace = current_namespace()
    failures = []
    with _client(transport) as client:
        for kind in ('IngressRoute', 'Middleware', 'Endpoints', 'Service'):
            manifest = {'kind': kind, 'metadata': {'name': name, 'namespace': namespace}}
            url = _object_url(manifest)
            try:
                response = client.get(url)
            except httpx.HTTPError as exc:
                failures.append(kind + ': GET failed: ' + type(exc).__name__)
                continue
            if response.status_code == 404:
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
    manifest = {'kind': 'IngressRoute', 'metadata': {'name': 'gh-' + route_id, 'namespace': namespace}}
    with _client(transport) as client:
        try:
            response = client.get(_object_url(manifest))
        except httpx.HTTPError as exc:
            raise PublishError('GET IngressRoute failed: ' + type(exc).__name__) from None
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            return False
        raise PublishError('GET IngressRoute failed: ' + str(response.status_code))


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
