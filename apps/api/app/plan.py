"""Decides what a deployment means: whether the combination can work, and exactly what has to be published.

Every publishing case is settled here, in one table, so the route writer, DNS, readiness and the UI agree.
"""
from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass

from gatehouse_shared.models import RouteSpec

from app.config import get_settings

PUBLIC_ACCESS = ('public', 'public_auth')
_SA_TOKEN = '/var/run/secrets/kubernetes.io/serviceaccount/token'
_HOST_HEADER = re.compile(r'^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?(:[0-9]{1,5})?$')


@dataclass(frozen=True)
class Plan:
    supported: bool
    reason: str  # why not, in words the owner can act on; empty when supported
    protocol: str  # "http" | "tcp"
    exposure: str  # "private" | "public"
    auth: bool
    runtime: str  # "cluster" | "file"
    route: str  # "proxy" (the proxy carries the traffic) | "name_only" (only a DNS record: clients connect straight to the node)
    dns: str  # "proxy" | "node" | "public" | "tunnel" | "none"
    proxied: bool  # whether a Cloudflare record should be proxied
    spec: RouteSpec | None


def in_cluster() -> bool:
    return bool(os.environ.get('KUBERNETES_SERVICE_HOST')) and os.path.isfile(_SA_TOKEN)


def runtime() -> str:
    chosen = get_settings().gatehouse_publisher.strip().lower()
    if chosen in ('cluster', 'file'):
        return chosen
    return 'cluster' if in_cluster() else 'file'


def valid_host_header(value: str) -> bool:
    return value == '' or bool(_HOST_HEADER.fullmatch(value))


def allow_list() -> tuple[str, ...]:
    found = []
    for item in get_settings().gatehouse_private_allow.split(','):
        item = item.strip()
        if not item:
            continue
        try:
            network = ipaddress.ip_network(item, strict=False)
        except ValueError:
            continue
        if network.prefixlen >= 8:  # a wider range is not a private route any more
            found.append(str(network))
    return tuple(found)


def users_file() -> str:
    settings = get_settings()
    return settings.gatehouse_traefik_users_file or str((settings.gatehouse_data_dir / 'public-auth.htpasswd').resolve())


def entrypoint_for(kind: str, where: str) -> str:
    """kind: "private" | "public" | "tunnel" | "tcp". Empty means not configured."""
    settings = get_settings()
    if kind == 'private':
        return settings.gatehouse_private_entrypoint or 'websecure'
    if kind == 'tunnel':
        return settings.gatehouse_tunnel_entrypoint or ('web' if settings.gatehouse_tunnel_origin.startswith('http://') else 'websecure')
    if kind == 'tcp':
        return settings.gatehouse_tcp_entrypoint
    return settings.gatehouse_public_entrypoint or ('websecure' if where == 'file' else '')


def resolver_for(exposure: str, where: str) -> str:
    settings = get_settings()
    public = settings.gatehouse_public_cert_resolver or ('letsencrypt' if where == 'file' else '')
    if exposure == 'public':
        return public
    return settings.gatehouse_private_cert_resolver or ('letsencrypt-dns' if where == 'file' else settings.gatehouse_public_cert_resolver)


def plan_for(deployment, service, node=None, options=None) -> Plan:
    protocol = 'tcp' if service.protocol == 'tcp' else 'http'
    exposure = 'public' if deployment.access in PUBLIC_ACCESS else 'private'
    auth = deployment.access == 'public_auth'
    ingress = deployment.ingress
    where = runtime()

    def no(reason: str) -> Plan:
        return Plan(False, reason, protocol, exposure, auth, where, 'proxy', 'none', False, None)

    if service.classification == 'sensitive' and exposure == 'public':
        return no('this service is sensitive (' + service.classification_reason + '): it can only be published privately')
    if exposure == 'public' and ingress == 'tailscale':
        return no('Tailscale cannot put your own domain on the internet: choose direct or tunnel')
    if exposure == 'private' and ingress == 'tunnel':
        return no('a tunnel hostname can be reached by anyone: use tailscale for a private route')

    host = service.address or ''
    if protocol == 'tcp':
        if auth:
            return no('a username and password can only protect web services')
        if ingress == 'tunnel':
            return no('raw TCP through a tunnel needs a Cloudflare Access policy, which Gatehouse does not manage')
        if exposure == 'private':
            tailnet = getattr(node, 'tailscale_ip', None) if node is not None else None
            if not tailnet:
                return no('a private TCP service is reached directly: register its node with a Tailscale address')
            return Plan(True, '', protocol, exposure, False, where, 'name_only', 'node', False, None)
        if not entrypoint_for('tcp', where):
            return no('set GATEHOUSE_TCP_ENTRYPOINT to an internet-facing proxy entry point for TCP')
        spec = RouteSpec(id=deployment.id, hostname=deployment.hostname.lower(), backend_url='tcp://' + host + ':' + str(service.port),
                         access=deployment.access, ingress=ingress, tls=True, protocol='tcp', entrypoint=entrypoint_for('tcp', where),
                         cert_resolver=resolver_for('public', where))
        return Plan(True, '', protocol, exposure, False, where, 'proxy', 'public', False, spec)

    kind = 'private' if exposure == 'private' else ('tunnel' if ingress == 'tunnel' else 'public')
    entrypoint = entrypoint_for(kind, where)
    if not entrypoint:
        return no('set GATEHOUSE_PUBLIC_ENTRYPOINT to the internet-facing entry point of the cluster proxy')
    cidrs = allow_list() if exposure == 'private' else ()
    if exposure == 'private' and not cidrs:
        return no('GATEHOUSE_PRIVATE_ALLOW names no usable network')
    host_header = (getattr(options, 'host_header', '') or '') if options is not None else ''
    if not valid_host_header(host_header):
        return no('the Host header override is not a host name or address')
    # A tunnel that hands over plain HTTP on this host needs no certificate: Cloudflare ends TLS for the visitor.
    tls = not (kind == 'tunnel' and entrypoint == 'web')
    # Tunnel traffic never reaches an HTTP challenge, so it is certified the same way as a private route.
    resolver = resolver_for('public' if kind == 'public' else 'private', where) if tls else ''
    spec = RouteSpec(id=deployment.id, hostname=deployment.hostname.lower(), backend_url=service.protocol + '://' + host + ':' + str(service.port),
                     access=deployment.access, ingress=ingress, tls=tls, protocol='http', entrypoint=entrypoint,
                     cert_resolver=resolver, allow_cidrs=cidrs, host_header=host_header,
                     skip_tls_verify=bool(getattr(options, 'skip_tls_verify', False)) and service.protocol == 'https',
                     users_file=users_file() if auth and where == 'file' else '',
                     own_tls=tls and kind != 'public' and get_settings().gatehouse_private_tls_option.strip().lower() == 'own')
    dns = 'proxy' if exposure == 'private' else ('tunnel' if ingress == 'tunnel' else 'public')
    return Plan(True, '', protocol, exposure, auth, where, 'proxy', dns, dns in ('public', 'tunnel'), spec)
