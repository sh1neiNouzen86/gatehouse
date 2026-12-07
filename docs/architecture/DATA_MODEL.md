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

## Sign-in tables (created by create_all, not Alembic)

Source: apps/api/app/models.py (OwnerAccount, UiSession, OAuthProvider, OAuthIdentity), apps/api/app/accounts.py, apps/api/app/api/auth.py, apps/api/app/db.py, apps/api/app/main.py. No Alembic migration covers these four tables; alembic/versions holds only 0001_initial.py and 0002_monitoring.py. At startup the lifespan in main.py calls init_db(), which runs Base.metadata.create_all(bind=get_engine()). create_all creates a missing table, but does not add a new column to a table that already exists; a column added to one of these models on an existing database needs a migration or a manual ALTER TABLE.

### owner_account

- id: Integer PK, always 1, username: String, password_hash: String, updated_at: DateTime
- At most one row; accounts.owner(db) reads id 1.
- password_hash is bcrypt (basic_auth.hash_credentials, gensalt rounds 12); the password must be 12 to 72 bytes. The plaintext password is never stored.
- Created or replaced by accounts.set_owner via POST /auth/account; there is no delete path. Saving new credentials overwrites the same id-1 row and ends all other sessions (end_sessions, keeping the current one).

### ui_sessions

- token_hash: String PK, method: String, identity_id: String default '', created_at: DateTime, expires_at: DateTime
- method is password or oauth; identity_id is the OAuthIdentity id for OAuth sessions and '' for password sessions.
- Only the SHA-256 hex digest of the token is stored (accounts.digest); the token itself (ghs_ plus secrets.token_urlsafe(32)) is returned once at sign-in and never stored.
- expires_at is created_at plus gatehouse_session_hours (default 12.0).
- Row limit 50 (MAX_SESSIONS in accounts.py): open_session first deletes expired rows, then deletes the oldest rows while the count is 50 or more.
- Created by accounts.open_session on password login and on OAuth login. Deleted by logout (that session only), by end_sessions (all sessions, all except the current one, or all for given identity_ids — used when saving the account, deleting a provider, or deleting an identity), and expired rows are removed on the next open_session. find_session returns None for an expired row but does not delete it.

### oauth_providers

- id: String PK, kind: String, label: String, issuer: String default '', client_id: String, client_secret_encrypted: Text, created_at: DateTime
- kind is github or oidc; issuer is '' for GitHub and an https address for OIDC (http only on localhost).
- client_id is stored in plaintext; client_secret is encrypted, never stored or returned in plaintext: client_secret_encrypted via security.encrypt_credential (Fernet, key from gatehouse_secret_key).
- Row limit 10: POST /auth/providers returns 409 when the count is already 10.
- Created by POST /auth/providers (signed-in user). Deleted by DELETE /auth/providers/{id}, which first ends the sessions of that provider's identities, then deletes those identities, then the provider.

### oauth_identities

- id: String PK, provider_id: String FK oauth_providers.id, subject: String, display: String default '', created_at: DateTime
- Unique constraint on provider_id plus subject; one row per linked provider account. OAuth login requires a matching identity row and returns 403 without one, so no unlinked account can sign in through OAuth.
- display is the provider's email, preferred_username, or name, falling back to subject, truncated to 200 characters (oauth.py).
- Created only by linking: POST /auth/oauth/finish for a link ticket, while signed in, creates the row when no row matches provider_id plus subject, or updates display when one does. A login callback never creates a row.
- Deleted by DELETE /auth/identities/{id}, which ends that identity's sessions first, or when its provider is deleted (delete_provider deletes its identities after ending their sessions). There is no FK cascade in the model; deletion is done explicitly in auth.py.
