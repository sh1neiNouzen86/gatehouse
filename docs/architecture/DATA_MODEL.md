# Data model

Source: apps/api/app/models.py and Alembic 0001 initial, 0002 monitoring. 0002 revises 0001; head is 0002.

Verified 2026-12-02 on a throwaway SQLite DB: upgrade to head, alembic check reported no new upgrade operations, downgrade to base then upgrade again returned to 0002.

## Conventions

- String ids are UUIDs generated in Python; probe_samples and traffic_buckets use integer autoincrement ids.
- Timestamps default to Python _utcnow, not a DB default.
- Alembic env reads GATEHOUSE_DATABASE_URL, default sqlite:///./data/gatehouse.db, with Base.metadata as target.
- nodes 1-to-many services via services.node_id; services 1-to-many deployments, probe_samples, traffic_buckets; dns_connections 1-to-many domains; spans group by trace_id, root has no parent_id.

## 0001 - initial

### audit_events

- id: String PK, at: DateTime, actor: String default api, action: String, target_type: String, target_id: String, detail: Text

### dns_connections

- id: String PK, provider: String, label: String, credential_encrypted: Text, status: String default unvalidated, created_at: DateTime

### nodes

- id: String PK, name: String, os: String default linux, address: String, tailscale_ip: String nullable, kind: String default agent, status: String default unknown, last_heartbeat: DateTime nullable, created_at: DateTime, archived: Boolean default false

### domains

- id: String PK, zone: String, dns_connection_id: String FK dns_connections.id, provider: String, created_at: DateTime

### services

- id: String PK, name: String, node_id: String FK nodes.id, node_name: String, address: String, port: Integer, protocol: String default http, source: String default manual, classification: String default unknown, classification_reason: String, health: String default unknown, exposure: String default private, notes: String nullable, created_at: DateTime, archived: Boolean default false

### deployments

- id: String PK, service_id: String FK services.id, service_name: String, hostname: String, ingress: String default tailscale, access: String default private, state: String default DRAFT, errors_json: Text default '[]', revision: String nullable, created_at: DateTime, updated_at: DateTime

## 0002 - monitoring

### spans

- id: String PK, the span id, trace_id: String indexed, parent_id: String nullable, name: String, kind: String default probe, service_id: String nullable indexed, started_at: DateTime indexed, duration_ms: Float, status: String default ok, attrs_json: Text default '{}'
- kind is probe, phase, or request; status is ok or error.

### probe_samples

- id: Integer PK autoincrement, service_id: String FK services.id indexed, at: DateTime indexed, up: Boolean, status_code: Integer nullable, total_ms: Float nullable, connect_ms: Float nullable, tls_ms: Float nullable, ttfb_ms: Float nullable, error: String
- One row per health probe of one service; timings in milliseconds.

### traffic_buckets

- id: Integer PK autoincrement, service_id: String FK services.id indexed, minute: DateTime indexed, requests: Integer, errors: Integer for HTTP 5xx, duration_sum_ms: Float, duration_max_ms: Float
- Unique constraint uq_traffic_service_minute on service_id plus minute; one row per service per minute, from the Traefik access log.
