from __future__ import annotations

import hashlib
import ipaddress
import os
import socket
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
    if len(labels) < 2 or not all(_DNS_LABEL.fullmatch(label) for label in labels):
        return False
    return not labels[-1].isdigit()


_ROUTE_ID = re.compile(r'^[a-z0-9-]+$')
# A private hostname points at an address the certificate authority cannot reach, so only a DNS challenge can validate it.
PUBLIC_CERT_RESOLVER = 'letsencrypt'
PRIVATE_CERT_RESOLVER = 'letsencrypt-dns'
_VALID_ACCESS = ('private', 'public', 'public_auth')


def is_valid_route_id(route_id):
    return isinstance(route_id, str) and bool(_ROUTE_ID.fullmatch(route_id))


def is_valid_backend_url(url):
    if not isinstance(url, str) or not url:
        return False
    if any(ord(c) <= 32 for c in url):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ('http', 'https'):
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if not parsed.hostname:
        return False
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is None or not 1 <= port <= 65535:
        return False
    host = parsed.hostname
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    return all(_DNS_LABEL.fullmatch(label) for label in host.split('.'))


def build_dynamic_config(routes):
    routers = {}
    services = {}
    middlewares = {}
    for route in sorted(routes, key=lambda r: r.id):
        if not is_valid_hostname(route.hostname):
            raise ValueError('invalid hostname: refusing to build a router rule from it')
        if not is_valid_route_id(route.id):
            raise ValueError('invalid route id: refusing to build from it')
        if route.access not in _VALID_ACCESS:
            raise ValueError('invalid access: refusing to build from it')
        if not is_valid_backend_url(route.backend_url):
            raise ValueError('invalid backend_url: refusing to build from it')
        name = ROUTE_PREFIX + route.id
        router = {
            'rule': 'Host(`' + route.hostname + '`)',
            'entryPoints': ['websecure'] if route.tls else ['web'],
            'service': name,
        }
        if route.tls:
            router['tls'] = {'certResolver': PRIVATE_CERT_RESOLVER if route.access == 'private' else PUBLIC_CERT_RESOLVER}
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
    http = {'routers': routers, 'services': services}
    if middlewares:
        # Traefik rejects an empty section and then loads none of the files in the directory.
        http['middlewares'] = middlewares
    return {'http': http}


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
        try:
            # Shorthand IPv4 forms (decimal 2852039166, hex 0xa9fea9fe) that a C resolver reads as an address.
            ip = ipaddress.ip_address(socket.inet_aton(host))
        except (OSError, ValueError):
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
        elif not is_valid_route_id(str(name)[3:]):
            errors.append('name ' + str(name) + ' has invalid id suffix')
    for name, router in routers.items():
        if not isinstance(router, dict):
            errors.append('router ' + str(name) + ' is not a mapping')
            continue
        rule = router.get('rule')
        if not rule:
            errors.append('router ' + str(name) + ' has no rule')
        elif not isinstance(rule, str) or not rule.startswith('Host(`') or not rule.endswith('`)') or not is_valid_hostname(rule[6:-2]):
            errors.append('router ' + str(name) + ' has invalid rule')
        svc = router.get('service')
        if not svc:
            errors.append('router ' + str(name) + ' has no service')
        elif svc not in services:
            errors.append('router ' + str(name) + ' references missing service ' + str(svc))
        for mid in router.get('middlewares') or []:
            if mid not in middlewares:
                errors.append('router ' + str(name) + ' references missing middleware ' + str(mid))
    for svc_name, svc in services.items():
        if not isinstance(svc, dict):
            errors.append('service ' + str(svc_name) + ' is not a mapping')
            continue
        servers = (svc.get('loadBalancer') or {}).get('servers') or []
        if not servers:
            errors.append('service ' + str(svc_name) + ' has no servers')
        for server in servers:
            url = server.get('url') if isinstance(server, dict) else None
            if not is_valid_backend_url(url):
                errors.append('service ' + str(svc_name) + ' has invalid backend url')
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
