"""Read-only discovery of Kubernetes Services through the in-cluster API.

Needs a ServiceAccount that may list services (see deploy/k8s). It never lists secrets, never writes, and never
logs the ServiceAccount token. Outside a cluster `list_services` raises RuntimeError.
"""
from __future__ import annotations

import json
import os
import ssl
import urllib.parse
import urllib.request
from dataclasses import dataclass

SA_DIR = '/var/run/secrets/kubernetes.io/serviceaccount'
SKIP_NAMESPACES = ('kube-system', 'kube-public', 'kube-node-lease')
HTTP_PORTS = {80, 3000, 5000, 8000, 8008, 8080, 8081, 8888, 9000}
HTTPS_PORTS = {443, 8443}
PAGE_SIZE = 500
MAX_PAGES = 20


@dataclass(frozen=True)
class K8sService:
    namespace: str
    name: str
    cluster_ip: str
    port: int
    port_name: str
    protocol: str  # http | https | tcp


def guess_protocol(port: int, port_name: str) -> str:
    """http(s) only when the port name or number says so; everything else is probed as plain TCP."""
    label = (port_name or '').lower()
    if label.startswith('https') or port in HTTPS_PORTS:
        return 'https'
    if label.startswith(('http', 'web')) or port in HTTP_PORTS:
        return 'http'
    return 'tcp'


def parse_services(payload: dict, skip_namespaces=SKIP_NAMESPACES) -> list[K8sService]:
    out: list[K8sService] = []
    for item in (payload or {}).get('items', []) or []:
        meta = item.get('metadata') or {}
        spec = item.get('spec') or {}
        namespace = meta.get('namespace') or ''
        name = meta.get('name') or ''
        cluster_ip = spec.get('clusterIP') or ''
        labels = meta.get('labels') or {}
        if labels.get('app.kubernetes.io/managed-by') == 'gatehouse':
            continue
        if not namespace or not name or namespace in skip_namespaces:
            continue
        if cluster_ip in ('', 'None') or spec.get('type') == 'ExternalName':
            continue  # headless and external services have nothing to probe
        for port in spec.get('ports') or []:
            number = port.get('port')
            if not isinstance(number, int) or (port.get('protocol') or 'TCP') != 'TCP':
                continue
            port_name = port.get('name') or ''
            out.append(K8sService(namespace, name, cluster_ip, number, port_name, guess_protocol(number, port_name)))
    return out


def list_services(timeout: float = 10.0) -> list[K8sService]:
    host = os.environ.get('KUBERNETES_SERVICE_HOST', '')
    port = os.environ.get('KUBERNETES_SERVICE_PORT', '443')
    token_path = os.path.join(SA_DIR, 'token')
    ca_path = os.path.join(SA_DIR, 'ca.crt')
    if not host or not os.path.isfile(token_path):
        raise RuntimeError('not running inside a Kubernetes cluster')
    with open(token_path) as handle:
        token = handle.read().strip()
    context = ssl.create_default_context(cafile=ca_path if os.path.isfile(ca_path) else None)
    hostport = '[' + host + ']' if ':' in host else host
    base = 'https://' + hostport + ':' + port + '/api/v1/services?limit=' + str(PAGE_SIZE)
    items: list = []
    cont = ''
    for _ in range(MAX_PAGES):
        url = base + ('&continue=' + urllib.parse.quote(cont, safe='') if cont else '')
        request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:  # noqa: S310 - fixed in-cluster https URL
            payload = json.loads(response.read(8 * 1024 * 1024))
        items.extend((payload or {}).get('items') or [])
        cont = ((payload or {}).get('metadata') or {}).get('continue') or ''
        if not cont:
            return parse_services({'items': items})
    raise OSError('too many pages of services')
