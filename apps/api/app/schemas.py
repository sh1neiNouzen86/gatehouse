from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

import re

from pydantic import BaseModel, field_validator


_DNS_LABEL = re.compile(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$')


def _dns_name(value: str, min_labels: int) -> str:
    value = value.strip().lower()
    labels = value.split('.')
    if not value or len(value) > 200 or len(labels) < min_labels or not all(_DNS_LABEL.match(label) for label in labels):
        raise ValueError('invalid DNS name')
    return value


class NodeCreate(BaseModel):
    name: str
    os: Literal['linux', 'windows', 'other'] = 'linux'
    address: str = ''
    tailscale_ip: str | None = None
    kind: Literal['agent', 'discovery_only'] = 'agent'


class NodeOut(BaseModel):
    id: str
    name: str
    os: str
    address: str
    tailscale_ip: str | None = None
    kind: str
    status: str
    last_heartbeat: datetime | None = None
    created_at: datetime


class ServiceCreate(BaseModel):
    name: str
    node_id: str
    port: int
    protocol: Literal['http', 'https', 'tcp'] = 'http'
    source: Literal['manual', 'docker', 'process', 'tailscale', 'kubernetes'] = 'manual'


class ServicePatch(BaseModel):
    name: str | None = None
    health: str | None = None
    notes: str | None = None


class ServiceOut(BaseModel):
    id: str
    name: str
    node_id: str
    node_name: str
    address: str
    port: int
    protocol: str
    source: str
    classification: str
    classification_reason: str
    health: str
    exposure: str
    notes: str | None = None
    created_at: datetime


class DnsConnectionCreate(BaseModel):
    provider: Literal['cloudflare', 'porkbun', 'namecheap', 'route53', 'digitalocean']
    label: str = ''
    credential: str


class DnsConnectionOut(BaseModel):
    id: str
    provider: str
    label: str
    credential_hint: str
    status: str
    created_at: datetime


class DomainCreate(BaseModel):
    zone: str
    dns_connection_id: str

    @field_validator('zone')
    @classmethod
    def _zone(cls, value: str) -> str:
        return _dns_name(value, 2)


class DomainOut(BaseModel):
    id: str
    zone: str
    dns_connection_id: str
    provider: str
    created_at: datetime


class DeploymentCreate(BaseModel):
    service_id: str
    domain_id: str
    subdomain: str
    ingress: Literal['tailscale', 'tunnel', 'direct'] = 'tailscale'
    access: Literal['private', 'public', 'public_auth'] = 'private'

    @field_validator('subdomain')
    @classmethod
    def _subdomain(cls, value: str) -> str:
        return _dns_name(value, 1)


class DeploymentOut(BaseModel):
    id: str
    service_id: str
    service_name: str
    hostname: str
    ingress: str
    access: str
    state: str
    errors: list[str] = []
    revision: str | None = None
    created_at: datetime
    updated_at: datetime


class ApproveRequest(BaseModel):
    approved_by: str
    reviewed: bool = False


class PreviewOut(BaseModel):
    service: dict | None = None
    backend: str = ''
    hostname: str = ''
    dns_provider: str | None = None
    dns_changes: list = []
    ingress: str = ''
    tls: bool = True
    access: str = ''
    status: str = ''
    traefik_yaml: str = ''
    conflicts: list = []
    checks: list = []


class AuditEventOut(BaseModel):
    id: str
    at: datetime
    actor: str
    action: str
    target_type: str
    target_id: str
    detail: Any = None


class HeartbeatService(BaseModel):
    name: str
    port: int
    protocol: str = 'http'
    source: str = 'manual'


class HeartbeatRequest(BaseModel):
    node_name: str
    services: list[HeartbeatService] = []


class OverviewOut(BaseModel):
    nodes: int
    services: int
    private_services: int
    public_services: int
    deployments_active: int
    dns_connections: int
    pending_approval: int
