from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _utcnow():
    return datetime.now(timezone.utc)


def _uuid():
    return str(uuid.uuid4())


class Node(Base):
    __tablename__ = 'nodes'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    os: Mapped[str] = mapped_column(String, nullable=False, default='linux')
    address: Mapped[str] = mapped_column(String, nullable=False, default='')
    tailscale_ip: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, default='agent')
    status: Mapped[str] = mapped_column(String, nullable=False, default='unknown')
    last_heartbeat: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Service(Base):
    __tablename__ = 'services'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    node_id: Mapped[str] = mapped_column(String, ForeignKey('nodes.id'), nullable=False)
    node_name: Mapped[str] = mapped_column(String, nullable=False, default='')
    address: Mapped[str] = mapped_column(String, nullable=False, default='')
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    protocol: Mapped[str] = mapped_column(String, nullable=False, default='http')
    source: Mapped[str] = mapped_column(String, nullable=False, default='manual')
    classification: Mapped[str] = mapped_column(String, nullable=False, default='unknown')
    classification_reason: Mapped[str] = mapped_column(String, nullable=False, default='')
    health: Mapped[str] = mapped_column(String, nullable=False, default='unknown')
    exposure: Mapped[str] = mapped_column(String, nullable=False, default='private')
    notes: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class DnsConnection(Base):
    __tablename__ = 'dns_connections'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False, default='')
    credential_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default='')
    status: Mapped[str] = mapped_column(String, nullable=False, default='unvalidated')
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class Domain(Base):
    __tablename__ = 'domains'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    zone: Mapped[str] = mapped_column(String, nullable=False)
    dns_connection_id: Mapped[str] = mapped_column(String, ForeignKey('dns_connections.id'), nullable=False)
    provider: Mapped[str] = mapped_column(String, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class Deployment(Base):
    __tablename__ = 'deployments'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    service_id: Mapped[str] = mapped_column(String, ForeignKey('services.id'), nullable=False)
    service_name: Mapped[str] = mapped_column(String, nullable=False, default='')
    hostname: Mapped[str] = mapped_column(String, nullable=False, default='')
    ingress: Mapped[str] = mapped_column(String, nullable=False, default='tailscale')
    access: Mapped[str] = mapped_column(String, nullable=False, default='private')
    state: Mapped[str] = mapped_column(String, nullable=False, default='DRAFT')
    errors_json: Mapped[str] = mapped_column(Text, nullable=False, default='[]')
    revision: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class DeploymentOptions(Base):
    """Per-deployment settings and what was actually published. A separate table, so an existing database only gains it."""

    __tablename__ = 'deployment_options'
    deployment_id: Mapped[str] = mapped_column(String, ForeignKey('deployments.id'), primary_key=True)
    host_header: Mapped[str] = mapped_column(String, nullable=False, default='')
    skip_tls_verify: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    tunnel_id: Mapped[str] = mapped_column(String, nullable=False, default='')
    # "cluster" or "file": how the live route was written, so it is always removed the same way.
    published_runtime: Mapped[str] = mapped_column(String, nullable=False, default='')
    # The service URL of the tunnel rule Gatehouse added; empty when it added none.
    tunnel_service: Mapped[str] = mapped_column(String, nullable=False, default='')


class OwnerAccount(Base):
    """The owner's username and password for the web UI. At most one row."""

    __tablename__ = 'owner_account'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    username: Mapped[str] = mapped_column(String, nullable=False)
    password_hash: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class UiSession(Base):
    """A signed-in browser. Only a digest of its token is kept."""

    __tablename__ = 'ui_sessions'
    token_hash: Mapped[str] = mapped_column(String, primary_key=True)
    method: Mapped[str] = mapped_column(String, nullable=False)  # "password" or "oauth"
    identity_id: Mapped[str] = mapped_column(String, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class OAuthProvider(Base):
    __tablename__ = 'oauth_providers'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    kind: Mapped[str] = mapped_column(String, nullable=False)  # "github" or "oidc"
    label: Mapped[str] = mapped_column(String, nullable=False)
    issuer: Mapped[str] = mapped_column(String, nullable=False, default='')
    client_id: Mapped[str] = mapped_column(String, nullable=False)
    client_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class DnsOAuthClient(Base):
    '''A registered OAuth client for a DNS provider: one sign-in profile. Secrets are stored encrypted, '' when absent.'''
    __tablename__ = 'dns_oauth_clients'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    provider: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False, default='')
    client_id: Mapped[str] = mapped_column(String, nullable=False)
    client_secret_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default='')
    scopes: Mapped[str] = mapped_column(Text, nullable=False, default='')
    registration_encrypted: Mapped[str] = mapped_column(Text, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class OAuthIdentity(Base):
    """A provider account the owner linked. No other account can sign in through OAuth."""

    __tablename__ = 'oauth_identities'
    __table_args__ = (UniqueConstraint('provider_id', 'subject'),)
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    provider_id: Mapped[str] = mapped_column(String, ForeignKey('oauth_providers.id'), nullable=False)
    subject: Mapped[str] = mapped_column(String, nullable=False)
    display: Mapped[str] = mapped_column(String, nullable=False, default='')
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


class AuditEvent(Base):
    __tablename__ = 'audit_events'
    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    actor: Mapped[str] = mapped_column(String, nullable=False, default='api')
    action: Mapped[str] = mapped_column(String, nullable=False)
    target_type: Mapped[str] = mapped_column(String, nullable=False, default='')
    target_id: Mapped[str] = mapped_column(String, nullable=False, default='')
    detail: Mapped[str] = mapped_column(Text, nullable=False, default='')


class ProbeSample(Base):
    """One health probe of one service, with the time spent in each phase (milliseconds)."""
    __tablename__ = 'probe_samples'
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service_id: Mapped[str] = mapped_column(String, ForeignKey('services.id'), nullable=False, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, index=True)
    up: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    connect_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    tls_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    ttfb_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str] = mapped_column(String, nullable=False, default='')


class Span(Base):
    """A trace span. A trace is all spans that share a trace_id; the root has no parent_id."""
    __tablename__ = 'spans'
    id: Mapped[str] = mapped_column(String, primary_key=True)  # span id
    trace_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    parent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False, default='probe')  # probe | phase | request
    service_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow, index=True)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String, nullable=False, default='ok')  # ok | error
    attrs_json: Mapped[str] = mapped_column(Text, nullable=False, default='{}')


class TrafficBucket(Base):
    """Real requests that went through Traefik for one service in one minute (from the access log)."""
    __tablename__ = 'traffic_buckets'
    __table_args__ = (UniqueConstraint('service_id', 'minute', name='uq_traffic_service_minute'),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    service_id: Mapped[str] = mapped_column(String, ForeignKey('services.id'), nullable=False, index=True)
    minute: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    requests: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # HTTP 5xx
    duration_sum_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    duration_max_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
