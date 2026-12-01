from __future__ import annotations

import hashlib
import ipaddress
import os
import tempfile
from dataclasses import dataclass
import re
from urllib.parse import urlparse

import yaml

from gatehouse_shared.classify import SENSITIVE_PORTS
from gatehouse_shared.models import ROUTE_PREFIX


@dataclass(frozen=True)
class Conflict:
    kind: str
    hostname: str
    route_ids: list[str]
    detail: str


_DNS_LABEL = re.compile(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$')


def is_valid_hostname(host):
    """Lower-case DNS name of at least two labels. Rejects anything that could change a Traefik rule
    (backticks, quotes, spaces, slashes, wildcards, newlines) and numeric TLDs such as IP literals."""
    if not isinstance(host, str) or not host or len(host) > 253:
        return False
    labels = host.split('.')
    if len(labels) < 2 or not all(_DNS_LABEL.match(label) for label in labels):
        return False
    return not labels[-1].isdigit()


def build_dynamic_config(routes):
    routers = {}
    services = {}
    middlewares = {}
    for route in sorted(routes, key=lambda r: r.id):
        if not is_valid_hostname(route.hostname):
            raise ValueError('invalid hostname: refusing to build a router rule from it')
        name = ROUTE_PREFIX + route.id
        router = {
            'rule': 'Host(`' + route.hostname + '`)',
            'entryPoints': ['websecure'] if route.tls else ['web'],
            'service': name,
        }
        if route.tls:
            router['tls'] = {'certResolver': 'letsencrypt'}
        mids = []
        if route.access == 'private':
            middlewares['gh-private-only'] = {'ipAllowList': {'sourceRange': ['100.64.0.0/10']}}
            mids.append('gh-private-only')
        elif route.access == 'public_auth':
            middlewares['gh-auth'] = {'basicAuth': {'usersFile': '/etc/traefik/users'}}
            mids.append('gh-auth')
        if mids:
            router['middlewares'] = mids
        routers[name] = router
        services[name] = {'loadBalancer': {'servers': [{'url': route.backend_url}]}}
    return {'http': {'routers': routers, 'services': services, 'middlewares': middlewares}}


def render_yaml(config):
    return '# managed-by=gatehouse \u2014 do not edit by hand\n' + yaml.safe_dump(config, sort_keys=True)


def _is_unsafe_host(host):
    """Link-local (cloud metadata), unspecified and multicast hosts are never valid backends.

    Loopback is allowed: the normal case is a service on the same machine as the proxy.
    """
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_link_local or ip.is_unspecified or ip.is_multicast


def detect_conflicts(routes):
    conflicts = []
    for route in sorted(routes, key=lambda r: r.id):
        if not is_valid_hostname(route.hostname):
            conflicts.append(Conflict(kind='invalid_hostname', hostname=str(route.hostname)[:80], route_ids=[route.id], detail='hostname is not a valid lower-case DNS name'))
    by_host = {}
    for route in routes:
        by_host.setdefault(route.hostname, []).append(route.id)
    for hostname, ids in sorted(by_host.items()):
        if len(ids) > 1:
            ordered = sorted(ids)
            conflicts.append(Conflict(kind='duplicate_hostname', hostname=hostname, route_ids=ordered, detail='hostname ' + hostname + ' used by routes ' + ', '.join(ordered)))
    for route in sorted(routes, key=lambda r: r.id):
        parsed = urlparse(route.backend_url)
        reasons = []
        if _is_unsafe_host(parsed.hostname):
            reasons.append('backend host ' + str(parsed.hostname) + ' is link-local, unspecified or multicast')
        try:
            port = parsed.port
        except ValueError:
            port = None
        if port is not None and port in SENSITIVE_PORTS:
            reasons.append('backend port ' + str(port) + ' is sensitive (' + SENSITIVE_PORTS[port] + ')')
        if reasons:
            conflicts.append(Conflict(kind='unsafe_backend', hostname=route.hostname, route_ids=[route.id], detail='; '.join(reasons)))
    return conflicts


def validate_config(config):
    errors = []
    http = config.get('http') if isinstance(config, dict) else None
    if not isinstance(http, dict):
        return ['config missing http section']
    routers = http.get('routers') or {}
    services = http.get('services') or {}
    middlewares = http.get('middlewares') or {}
    for name in list(routers) + list(services) + list(middlewares):
        if not str(name).startswith('gh-'):
            errors.append('name ' + str(name) + ' does not start with gh-')
    for name, router in routers.items():
        if not isinstance(router, dict):
            errors.append('router ' + str(name) + ' is not a mapping')
            continue
        if not router.get('rule'):
            errors.append('router ' + str(name) + ' has no rule')
        svc = router.get('service')
        if not svc:
            errors.append('router ' + str(name) + ' has no service')
        elif svc not in services:
            errors.append('router ' + str(name) + ' references missing service ' + str(svc))
        for mid in router.get('middlewares') or []:
            if mid not in middlewares:
                errors.append('router ' + str(name) + ' references missing middleware ' + str(mid))
    return errors


def write_atomic(path, text):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix='.tmp-', suffix='.yml')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class RevisionStore:
    def __init__(self, directory):
        self.directory = str(directory)
        os.makedirs(self.directory, exist_ok=True)

    def _files(self):
        out = []
        for name in os.listdir(self.directory):
            if not name.endswith('.yml'):
                continue
            try:
                n = int(name[:-4].split('-', 1)[0])
            except ValueError:
                continue
            out.append((n, name))
        return [name for _, name in sorted(out)]

    def _path_for(self, rev_id):
        for name in self._files():
            if name.endswith('-' + rev_id + '.yml'):
                return os.path.join(self.directory, name)
        return None

    def save(self, text):
        rev_id = hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]
        if self._path_for(rev_id) is not None:
            return rev_id
        n = len(self._files()) + 1
        path = os.path.join(self.directory, str(n) + '-' + rev_id + '.yml')
        write_atomic(path, text)
        return rev_id

    def list(self):
        return [name[:-4].split('-', 1)[1] for name in self._files()]

    def get(self, rev_id):
        path = self._path_for(rev_id)
        if path is None:
            raise FileNotFoundError('revision not found: ' + rev_id)
        with open(path, encoding='utf-8') as f:
            return f.read()

    def previous(self, rev_id):
        ids = self.list()
        if rev_id not in ids:
            return None
        idx = ids.index(rev_id)
        if idx == 0:
            return None
        return self.get(ids[idx - 1])
