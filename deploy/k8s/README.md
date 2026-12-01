# Gatehouse on Kubernetes (Rancher Desktop / k3s)

One pod: the API also serves the built web UI. Own namespace `gatehouse`, ClusterIP only (nothing is exposed outside the
cluster), data on a PersistentVolumeClaim, read-only access to Kubernetes Services for discovery.

    deploy\k8s\deploy.ps1 -DryRun     # validate the manifest, show what would happen
    deploy\k8s\deploy.ps1             # build the image locally, create the token Secret once, apply, wait for ready

Then reach it privately with a port-forward and sign in with the API token from the Secret:

    kubectl -n gatehouse port-forward svc/gatehouse 8787:8787
    kubectl -n gatehouse get secret gatehouse-env -o jsonpath="{.data.GATEHOUSE_API_TOKEN}"   # base64

What it does:

- Image `gatehouse:local` is built with the node's Docker engine (`Dockerfile`: a Node stage builds the UI, build context = repo root,
  so a plain git checkout is enough). `deploy.ps1 -Pull` runs `git pull --ff-only` first.
  `imagePullPolicy: Never` because nothing is pushed to a registry.
- `GATEHOUSE_KUBERNETES_SYNC_SECONDS=120` makes the pod list the cluster's Services (never secrets) and register them as private
  Gatehouse services, so the Monitor page probes every one of them (HTTP(S) timings, or a TCP connect for other ports).
  Services that disappear are archived. `GATEHOUSE_PROBE_ALLOW=10.0.0.0/8` lets the prober reach the cluster ranges.
- `/metrics` is annotated for Prometheus scraping. Real DNS stays off (`GATEHOUSE_LIVE_DNS=0`).
- Hardening: non-root, read-only root filesystem, all capabilities dropped, RuntimeDefault seccomp, one replica with `Recreate`
  (SQLite on a ReadWriteOnce volume).

Not covered: ingress (the pod is not published through Traefik), a NetworkPolicy, a Prometheus/Grafana deployment, backups of the volume.
