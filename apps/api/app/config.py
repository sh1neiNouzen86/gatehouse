from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    gatehouse_api_token: str
    gatehouse_agent_token: str = ''
    gatehouse_secret_key: str | None = None
    gatehouse_data_dir: Path = Path('./data')
    gatehouse_database_url: str | None = None
    gatehouse_traefik_dynamic_dir: Path | None = None
    gatehouse_live_dns: bool = False
    # Opt-in: with live DNS on, let private routes write their record (an unproxied A record to the proxy's or
    # node's tailnet address) into public DNS. Off by default: the tailnet address becomes publicly visible,
    # though it is unreachable from outside the tailnet.
    gatehouse_private_dns: bool = False
    # Address DNS records should point at: the proxy host's Tailscale IP for private routes.
    gatehouse_proxy_address: str = ''
    # Built web app (apps/web/dist). When set, the API serves the UI itself: one process, no Node on the host.
    gatehouse_web_dir: str | None = None
    # Seconds between service health checks; 0 turns the loop off.
    gatehouse_health_interval: float = 30.0
    # Monitoring: how long probe samples, spans and traffic buckets are kept, in hours.
    gatehouse_retention_hours: float = 24.0
    # Traefik JSON access log to ingest for per-service traffic (empty turns ingestion off).
    gatehouse_traefik_access_log: str = ''
    # Optional separate bearer token for Prometheus scraping /metrics (the API token also works).
    gatehouse_metrics_token: str = ''
    # Optional link target shown in the UI when a Grafana is deployed (see deploy/monitoring).
    gatehouse_grafana_url: str = ''
    # Extra CIDRs (comma separated) the health prober may contact, besides loopback and Tailscale (for example the
    # cluster service range when running in Kubernetes). Link-local is always refused and ranges wider than /8 are ignored.
    gatehouse_probe_allow: str = ''
    # Seconds between Kubernetes service syncs (read-only, in-cluster only). 0 turns it off.
    gatehouse_kubernetes_sync_seconds: float = 0.0
    # How routes are written: "cluster" (objects in Gatehouse's namespace), "file" (Traefik dynamic files) or "auto"
    # (cluster when running in Kubernetes). Gatehouse only publishes when an approved deployment is applied.
    gatehouse_publisher: str = 'auto'
    # Proxy entry points by kind of route. The public one is internet-facing and must exist already; in a cluster an empty
    # value means public routes are refused. Empty private/tunnel mean "websecure". Empty TCP refuses public TCP routes.
    gatehouse_private_entrypoint: str = ''
    gatehouse_public_entrypoint: str = ''
    gatehouse_tunnel_entrypoint: str = ''
    gatehouse_tcp_entrypoint: str = ''
    # Certificate resolvers. Empty is automatic: file mode uses the shipped "letsencrypt" (public) and "letsencrypt-dns"
    # (private); a cluster names the public one for both and none if that is empty.
    gatehouse_public_cert_resolver: str = ''
    gatehouse_private_cert_resolver: str = ''
    # Sources allowed on private routes (comma separated).
    gatehouse_private_allow: str = '100.64.0.0/10'
    # 'own': private and tunnel routes use a TLS option Gatehouse creates, for a proxy whose default one demands a client certificate.
    gatehouse_private_tls_option: str = ''
    # File mode: path of the sign-in users file as the proxy sees it. Empty uses the file in the data dir.
    gatehouse_traefik_users_file: str = ''
    # Changes to Cloudflare settings and tunnels. Needs this AND gatehouse_live_dns, and each change is confirmed.
    gatehouse_manage_cloudflare: bool = False
    # What a tunnel should forward to: this proxy as the tunnel host reaches it, for example https://localhost:443.
    gatehouse_tunnel_origin: str = ''
    # Where the certificate token goes in a cluster (namespace/name and key of a Secret that must already exist).
    gatehouse_cert_token_secret: str = ''
    gatehouse_cert_token_key: str = 'token'
    # Public IPv4 address direct DNS records point at; empty detects it when a record is written.
    gatehouse_public_address: str = ''
    # Target of tunnel CNAME records (<tunnel id>.cfargotunnel.com). With GATEHOUSE_TUNNEL_NAME set the tunnel itself
    # is created or reused instead; without it the owner still picks a tunnel and its target must be set here.
    gatehouse_tunnel_target: str = ''
    # A remotely-managed tunnel Gatehouse creates (or reuses) itself, runs its cloudflared connector in this
    # namespace, and points the CNAME at. Empty keeps the old behaviour: the owner picks a tunnel in the options.
    gatehouse_tunnel_name: str = ''
    # Image, object names and token key of the connector Gatehouse writes for the tunnel it manages.
    gatehouse_tunnel_image: str = 'cloudflare/cloudflared:latest'
    gatehouse_tunnel_connector: str = 'gatehouse-cloudflared'
    gatehouse_tunnel_token_key: str = 'tunnel-token'
    # Secret in Gatehouse's own namespace that holds the basic-auth users line.
    gatehouse_basic_auth_secret: str = 'gatehouse-public-auth'
    # Where the browser reaches Gatehouse; OAuth providers send the user back here.
    gatehouse_public_url: str = 'http://127.0.0.1:8787'
    # How long a password or OAuth sign-in lasts.
    gatehouse_session_hours: float = 12.0

    @model_validator(mode='after')
    def _fill_defaults(self):
        self.gatehouse_data_dir.mkdir(parents=True, exist_ok=True)
        if self.gatehouse_database_url is None:
            self.gatehouse_database_url = 'sqlite:///' + str(self.gatehouse_data_dir / 'gatehouse.db')
        if self.gatehouse_traefik_dynamic_dir is None:
            self.gatehouse_traefik_dynamic_dir = self.gatehouse_data_dir / 'traefik' / 'dynamic'
        self.gatehouse_traefik_dynamic_dir.mkdir(parents=True, exist_ok=True)
        if not self.gatehouse_secret_key:
            key_path = self.gatehouse_data_dir / 'secret.key'
            if key_path.exists():
                self.gatehouse_secret_key = key_path.read_text().strip()
            else:
                key = Fernet.generate_key().decode()
                # Created owner-only from the first byte: write_text then chmod leaves a window where the key is world-readable.
                try:
                    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    # Another process created it between the exists() check and here: use its key, never write a second one.
                    self.gatehouse_secret_key = key_path.read_text().strip()
                    return self
                with os.fdopen(fd, 'w') as handle:
                    handle.write(key)
                self.gatehouse_secret_key = key
        return self

    def fernet(self):
        return Fernet(self.gatehouse_secret_key.encode())


def get_settings():
    return Settings()
