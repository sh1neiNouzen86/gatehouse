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
    # Public publishing (direct ingress). The name of an existing internet-facing Traefik entrypoint in the cluster; empty turns the
    # Kubernetes publisher off. Gatehouse only adds objects in its own namespace, and only when an approved deployment is applied.
    gatehouse_public_entrypoint: str = ''
    # Traefik certificate resolver used for public hostnames.
    gatehouse_public_cert_resolver: str = ''
    # Public IPv4 address direct DNS records point at; empty detects it when a record is written.
    gatehouse_public_address: str = ''
    # Target of tunnel CNAME records (<tunnel id>.cfargotunnel.com). The tunnel itself is never touched.
    gatehouse_tunnel_target: str = ''
    # Secret in Gatehouse's own namespace that holds the basic-auth users line.
    gatehouse_basic_auth_secret: str = 'gatehouse-public-auth'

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
