from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import audit, publish_k8s
from app.api.dns import dns_out
from app.config import get_settings
from app.db import get_db
from app.k8s_sync import sync_from_cluster
from app.models import DnsConnection, Node
from app.schemas import DnsConnectionOut
from app.dns_ops import CredentialUnreadable, is_oauth_connection, list_provider_zones, read_credential
from gatehouse_discovery.tailscale import collect_tailnet
from gatehouse_dns.base import ProviderError
from gatehouse_dns.registry import get_provider

router = APIRouter()


def _map_os(raw):
    value = (raw or '').strip().lower()
    if value == 'linux':
        return 'linux'
    if value == 'windows':
        return 'windows'
    return 'other'


def _first_ipv4(ips):
    for ip in ips or []:
        if '.' in ip and ':' not in ip:
            return ip
    return ''


@router.post('/nodes/sync-tailscale')
def sync_tailscale_nodes(db: Session = Depends(get_db)):
    nodes, _warning = collect_tailnet()
    created = 0
    updated = 0
    for tail_node in nodes:
        name = tail_node.hostname or ''
        if not name:
            continue
        ip = _first_ipv4(tail_node.ips)
        os_name = _map_os(tail_node.os)
        status = 'online' if tail_node.online else 'offline'
        # Tailscale hostnames are not unique (several runners are all "localhost"); the tailnet IP is.
        existing = None
        if ip:
            existing = db.query(Node).filter(Node.tailscale_ip == ip, Node.archived == False).first()
        if existing is None:
            existing = db.query(Node).filter(Node.name == name, Node.tailscale_ip.is_(None), Node.archived == False).first()
        if existing is None:
            node = Node(name=name, os=os_name, address=ip, tailscale_ip=ip or None, kind='discovery_only', status=status)
            db.add(node)
            created += 1
        else:
            existing.os = os_name
            existing.tailscale_ip = ip or None
            existing.address = ip
            existing.status = status
            updated += 1
    db.commit()
    audit.record(db, 'api', 'nodes.sync_tailscale', 'node', '', {'created': created, 'updated': updated})
    return {'created': created, 'updated': updated}


@router.post('/services/sync-kubernetes')
def sync_kubernetes_services(db: Session = Depends(get_db)):
    try:
        return sync_from_cluster(db)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except OSError:
        raise HTTPException(status_code=502, detail='could not read services from the Kubernetes API')


@router.post('/dns-connections/{conn_id}/validate', response_model=DnsConnectionOut)
async def validate_dns_connection(conn_id: str, read_only: bool = Query(default=False), db: Session = Depends(get_db)):
    conn = db.query(DnsConnection).filter(DnsConnection.id == conn_id).first()
    if conn is None:
        raise HTTPException(status_code=404, detail='dns connection not found')
    settings = get_settings()
    if not settings.gatehouse_live_dns and not read_only:
        return JSONResponse(status_code=409, content={'error': {'code': 'live_dns_disabled', 'message': 'set GATEHOUSE_LIVE_DNS=1 to contact the DNS provider'}})
    try:
        credential = read_credential(conn)
        provider = get_provider(conn.provider, credential)
        valid = await provider.validate_credentials()
    except CredentialUnreadable:
        valid = False
    except ProviderError:
        valid = False
    if not valid and is_oauth_connection(conn):
        try:
            await list_provider_zones(conn)
            valid = True
        except CredentialUnreadable:
            valid = False
        except ProviderError:
            valid = False
    conn.status = 'valid' if valid else 'invalid'
    db.commit()
    db.refresh(conn)
    return dns_out(conn)


@router.get('/ingress/tunnel')
def get_ingress_tunnel():
    try:
        from gatehouse_ingress.cloudflare_tunnel import inspect_tunnel
    except ImportError:
        return {'status': 'UNAVAILABLE', 'reason': 'ingress package not installed', 'rules': []}
    config_path = os.environ.get('GATEHOUSE_CLOUDFLARED_CONFIG') or None
    return inspect_tunnel(config_path)


@router.get('/ingress/tunnel/connector')
def get_tunnel_connector():
    """Whether the cloudflared connector Gatehouse runs in this namespace is up. Read-only, and it never
    reports a token. This does not depend on any cloudflared configuration on a host machine."""
    settings = get_settings()
    name = settings.gatehouse_tunnel_connector.strip()
    return {'configured': bool(settings.gatehouse_tunnel_name.strip()), 'name': name, **publish_k8s.connector_state(name)}
