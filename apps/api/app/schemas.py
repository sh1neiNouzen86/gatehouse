from __future__ import annotations

import ipaddress
import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


_DNS_LABEL = re.compile(r'^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$')

# Request bodies are bounded: a name or label longer than this is a mistake or an attack, never data.
_NAME = Field(min_length=1, max_length=253)
_PORT = Field(ge=1, le=65535)


def _dns_name(value: str, min_labels: int) -> str:
    value = value.strip().lower()
    labels = value.split('.')
    if not value or len(value) > 200 or len(labels) < min_labels or not all(_DNS_LABEL.fullmatch(label) for label in labels):
        raise ValueError('invalid DNS name')
    return value


class NodeCreate(BaseModel):
    name: str = _NAME
    os: Literal['linux', 'windows', 'other'] = 'linux'
    address: str = Field(default='', max_length=253)
    tailscale_ip: str | None = Field(default=None, max_length=64)
    kind: Literal['agent', 'discovery_only'] = 'agent'

    @field_validator('tailscale_ip')
    @classmethod
    def _tailscale_ip(cls, value: str | None) -> str | None:
        if value:
            ipaddress.ip_address(value)
        return value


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
    name: str = _NAME
    node_id: str = Field(min_length=1, max_length=64)
    port: int = _PORT
    protocol: Literal['http', 'https', 'tcp'] = 'http'
    source: Literal['manual', 'docker', 'process', 'tailscale', 'kubernetes'] = 'manual'


class ServicePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=253)
    health: Literal['unknown', 'healthy', 'unhealthy'] | None = None
    notes: str | None = Field(default=None, max_length=2000)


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
    label: str = Field(default='', max_length=100)
    credential: str = Field(min_length=1, max_length=8192)


class DnsConnectionOut(BaseModel):
    id: str
    provider: str
    label: str
    credential_hint: str
    status: str
    created_at: datetime


class DomainCreate(BaseModel):
    zone: str
    dns_connection_id: str = Field(min_length=1, max_length=64)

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
    service_id: str = Field(min_length=1, max_length=64)
    domain_id: str = Field(min_length=1, max_length=64)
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
    approved_by: str = Field(min_length=1, max_length=100)
    reviewed: bool = False
    confirm_hostname: str | None = Field(default=None, max_length=253)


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
    name: str = _NAME
    port: int = _PORT
    protocol: Literal['http', 'https', 'tcp'] = 'http'
    source: Literal['manual', 'docker', 'process', 'tailscale', 'kubernetes'] = 'manual'


class HeartbeatRequest(BaseModel):
    node_name: str = _NAME
    tailscale_ip: str | None = Field(default=None, max_length=64)
    services: list[HeartbeatService] = Field(default_factory=list, max_length=2000)


class OverviewOut(BaseModel):
    nodes: int
    services: int
    private_services: int
    public_services: int
    deployments_active: int
    dns_connections: int
    pending_approval: int
