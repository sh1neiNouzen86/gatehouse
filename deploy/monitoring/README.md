# Gatehouse monitoring (optional Prometheus + Grafana)

Prometheus scrapes Gatehouse `/metrics`; Grafana shows it on the
provisioned `Gatehouse` dashboard. Both run only under the
`monitoring` compose profile, both bind `127.0.0.1` on the host,
and nothing here is public.

## Start

From the repo root, make sure `.env` sets `GATEHOUSE_METRICS_TOKEN`
(the API uses it for `/metrics`; if it is unset, `/metrics` falls
back to the API token, so use that value instead).

Create the token file and set the two required variables:

    printf '%s' "$GATEHOUSE_METRICS_TOKEN" > .metrics_token
    export GATEHOUSE_METRICS_TOKEN_FILE="$PWD/.metrics_token"
    chmod 400 .metrics_token && sudo chown 65534 .metrics_token

The Prometheus container runs as `nobody` (uid 65534), so the file must be readable by that
user. The `chown` above keeps it private to that user; on a single-user host `chmod 644` also
works. `.metrics_token` is in `.gitignore`; never commit it.
    export GRAFANA_ADMIN_PASSWORD='<choose a strong password>'

Then, from `deploy/`:

    docker compose -f docker-compose.yml -f monitoring/docker-compose.monitoring.yml --profile monitoring up -d

Stop with the same `-f` flags and `down` (add `-v` only to wipe
the Prometheus/Grafana volumes). The API itself is unchanged;
the main stack runs as before, with or without this profile.

## Where Grafana is

- Grafana: http://127.0.0.1:3000 (admin / `GRAFANA_ADMIN_PASSWORD`)
- Prometheus: http://127.0.0.1:9090

Both listen on localhost only. To reach Grafana from another
machine, do it over Tailscale via a Gatehouse private route:
register a private service/deployment for Grafana (port 3000) on
the node running Docker, then open it from a Tailscale-connected
device. Do not publish port 3000 publicly and do not route it
through Traefik as a public deployment.

## Linking it from the Monitor page

The Monitor page links to Grafana from `GET /api/v1/monitor/config`
(`grafana_url`). Set it in the repo-root `.env` (the API reads
that file), to the URL you actually open Grafana at:

    GATEHOUSE_GRAFANA_URL=http://127.0.0.1:3000

Use the private Gatehouse route URL instead once one exists.
Then restart the API so it picks the value up:

    cd deploy && docker compose up -d api

Leave it empty/unset to hide the link.

## Files

- `docker-compose.monitoring.yml` - prometheus + grafana services
- `prometheus.yml` - 15s scrape of `api:8787/metrics`, token from
  the compose secret (file holds `GATEHOUSE_METRICS_TOKEN`)
- `grafana/provisioning/datasources/prometheus.yml` - datasource
  `gatehouse-prom`, http://prometheus:9090, default
- `grafana/provisioning/dashboards/provider.yml` - file provider
  for `/var/lib/grafana/dashboards`
- `grafana/dashboards/gatehouse.json` - `Gatehouse` dashboard
  (uid `gatehouse-overview`)

## NOT verified

Docker is not available on this host, so this stack was never
started: `docker compose` was not run, Prometheus never scraped
`/metrics`, and Grafana never rendered the dashboard. YAML/JSON
syntax was validated locally with Python (see below); the live
stack, the secret mount, and the dashboard panels still need a
first run on a Docker host.
