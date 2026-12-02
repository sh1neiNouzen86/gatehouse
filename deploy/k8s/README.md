# Gatehouse on Kubernetes (Rancher Desktop / k3s)

One pod: the API also serves the built web UI. Own namespace `gatehouse`, ClusterIP only (nothing is exposed outside the
cluster), data in a `hostPath` folder on the D drive (`D:\services\gatehouse\data`, mounted in the distro as `/mnt/d/services/gatehouse/data`),
read-only access to Kubernetes Services for discovery.

    deploy\k8s\deploy.ps1 -DryRun     # validate the manifest, show what would happen
    deploy\k8s\deploy.ps1             # build the image locally, create the token Secret once, apply, wait for ready
    deploy\k8s\deploy.ps1 -Pull       # update: git pull --ff-only in the source checkout, then the same

Then reach it privately with a port-forward and sign in with the API token from the Secret:

    kubectl -n gatehouse port-forward svc/gatehouse 8787:8787
    kubectl -n gatehouse get secret gatehouse-env -o jsonpath="{.data.GATEHOUSE_API_TOKEN}"   # base64

What it does:

- Image `gatehouse:local` is built with the node's Docker engine (`Dockerfile`: a Node stage builds the UI, build context = repo root,
  so a plain git checkout is enough). `imagePullPolicy: Never` because nothing is pushed to a registry.
- `GATEHOUSE_KUBERNETES_SYNC_SECONDS=120` makes the pod list the cluster's Services (never secrets) and register them as private
  Gatehouse services, so the Monitor page probes every one of them (HTTP(S) timings, or a TCP connect for other ports).
  Services that disappear are archived. `GATEHOUSE_PROBE_ALLOW=10.0.0.0/8` lets the prober reach the cluster ranges.
- `/metrics` is annotated for Prometheus scraping. Real DNS stays off (`GATEHOUSE_LIVE_DNS=0`).
- Hardening: non-root, read-only root filesystem, all capabilities dropped, RuntimeDefault seccomp, one replica with `Recreate`
  (SQLite on a single hostPath folder).

Not covered: publishing Gatehouse itself, a NetworkPolicy for the
Gatehouse pod itself, a Prometheus/Grafana deployment, backups of the data folder.

## Before approving a deployment

A deployment cannot pass validation until the proxy address is set (the "proxy address configured" check). It is the proxy host's Tailscale
address and is deployment configuration, not source, so it is set on the cluster and not in `gatehouse.yaml` (a later `deploy.ps1` run keeps it):

    kubectl -n gatehouse set env deployment/gatehouse GATEHOUSE_PROXY_ADDRESS=<proxy host tailscale address>

## Publishing routes

Gatehouse only adds objects in namespace `gatehouse` (Role `gatehouse-publish`); the cluster's own Traefik picks them up. The cases are in `docs/architecture/PUBLISHING.md`. A public route needs an internet-facing entry point that already exists:

    kubectl -n gatehouse set env deployment/gatehouse GATEHOUSE_PUBLIC_ENTRYPOINT=<entrypoint> GATEHOUSE_PUBLIC_CERT_RESOLVER=<resolver>

| Optional | When |
|---|---|
| `GATEHOUSE_TCP_ENTRYPOINT` | public raw TCP |
| `GATEHOUSE_PRIVATE_TLS_OPTION=own` | the proxy's default TLS option demands a client certificate |
| `GATEHOUSE_TUNNEL_ORIGIN`, `GATEHOUSE_MANAGE_CLOUDFLARE=1` | Gatehouse adds tunnel hostnames and changes zone settings (needs live DNS) |
| `deploy.ps1 -CertTokenSecret <namespace>/<name>` | Gatehouse may hand the proxy its DNS token. Creates that Secret empty if missing, never overwrites it, grants patch on it alone and sets `GATEHOUSE_CERT_TOKEN_SECRET`. This is the one thing the script does outside namespace `gatehouse`. The key is `GATEHOUSE_CERT_TOKEN_KEY` (default `token`) |

An app that listens only on the Windows host's loopback is reachable from pods through Rancher's host gateway address; add that address to `GATEHOUSE_PROBE_ALLOW` so it can be checked. The sign-in for `public_auth` routes is set in the UI and kept as a hash in Secret `gatehouse-public-auth`.

Outside Gatehouse, and the owner's to do: router forwarding, firewall, a certificate resolver that can issue for the hostname, and real DNS (`GATEHOUSE_LIVE_DNS=1` plus a provider token typed into the DNS page).

## Verified on the production host (2026-12-02)

Observed on the real cluster, not on mocks:

- The pod runs, SQLite works on the `/mnt/d` 9p mount (probe samples recorded for hours, no lock errors), and the UI and API answer through a port-forward.
- Kubernetes discovery registers every Service as private (18 at the time) and probes them. 15 were healthy and 3 were not.
- Apply writes `gh-<id>.yml` (mode 0600, `managed-by=gatehouse` header, `ipAllowList 100.64.0.0/10` for private routes) into `/data/traefik/dynamic` on the 9p mount. Nothing reads those files: no Traefik is deployed from them, so a route is generated and not live.
- Disabling one route removed only that file; the other route's file stayed byte-identical.
- After rebuilding from `69586e1` (the image the pod runs now): rolling back a first-revision route returned `ROLLED_BACK` and removed only its file while another route's file stayed byte-identical; rollback and disable from a state that does not allow them returned 409 and changed nothing; `/docs` and `/openapi.json` return 404; the proxy address and the rotated token survived the redeploy.
- Stopping a monitored pod turned its service unhealthy within one probe cycle, and restarting it recovered.
- The cluster account Gatehouse runs as can only `get` and `list` Services (`kubectl auth can-i` was `no` for secrets, configmaps, and any create, update, patch or delete in `edge`).

Why some services show unhealthy although the app is up: `duckdb-learn` and `build-llm` carry a NetworkPolicy (`only-traefik`) that admits ingress from
Traefik in `kube-system` only, so the probe from the `gatehouse` namespace is rejected at once ("connection refused" in about 0.1 ms) while the pods stay Ready.
To monitor them, the owner of those namespaces would have to admit the `gatehouse` namespace; Gatehouse never edits other namespaces.
`edge/home` points at a port on the Windows host where nothing listens, which is a real outage.

## Known issue: image build

Inside the Rancher Desktop WSL distro `docker build` could not resolve names (base images and package downloads failed). `build-image.sh` runs the same
build from dockerd's own network namespace, where DNS and egress work. Run it inside the distro
(`wsl -d rancher-desktop -- sh /mnt/d/services/gatehouse/src/deploy/k8s/build-image.sh`), then `deploy.ps1 -SkipBuild`. It changes no Rancher
settings or files; its throwaway Docker config and build log live under /tmp and are removed when it ends.

The script must keep LF line endings. A Windows git checkout converts text files to CRLF by default, and a CRLF script fails at once in the distro (`trap: invalid signal specification`, `nsenter: invalid number`). `.gitattributes` keeps `*.sh` and `Dockerfile*` LF; a checkout made before that file existed still has CRLF, and `git checkout -- deploy/k8s/build-image.sh` on the host rewrites it.
