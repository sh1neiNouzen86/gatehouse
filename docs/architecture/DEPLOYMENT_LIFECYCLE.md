# Deployment lifecycle

Sources: `apps/api/app/deploy.py` and `apps/api/app/api/deployments.py`, as on disk.

## Overview

A deployment exposes one service at one hostname. It is created in `DRAFT`, validated, approved, applied and then `ACTIVE`; from there it can be rolled back or disabled. Before it is applied it can be cancelled. Apply publishes a route and, only with `GATEHOUSE_LIVE_DNS=1`, writes the DNS record for it.

## States and allowed transitions

`ALLOWED_TRANSITIONS` in `deploy.py` is the only transition table. `transition(deployment, target)` raises `ValueError` (`cannot move from <state> to <target>`) when the target is not listed for the current state.

| State | May move to |
| --- | --- |
| DRAFT | VALIDATING, CANCELLED |
| VALIDATING | READY_FOR_APPROVAL, VALIDATION_FAILED |
| VALIDATION_FAILED | VALIDATING, CANCELLED |
| READY_FOR_APPROVAL | APPROVED, VALIDATING, CANCELLED |
| APPROVED | APPLYING, CANCELLED |
| APPLYING | VERIFYING, APPLY_FAILED |
| VERIFYING | ACTIVE, VERIFICATION_FAILED |
| ACTIVE | DISABLED, ROLLED_BACK |
| APPLY_FAILED | APPLYING, DISABLED, ROLLED_BACK |
| VERIFICATION_FAILED | APPLYING, DISABLED, ROLLED_BACK |
| ROLLED_BACK | VALIDATING |
| DISABLED | VALIDATING |
| CANCELLED | none (final) |

Note: `transition()` is only called for the VALIDATING, APPLYING and CANCELLED entries. Other state changes in `deploy.py` and `deployments.py` assign `deployment.state` directly and commit, so they do not go through `transition()`.

## Endpoints

All endpoints are in `app/api/deployments.py`, under `/api/v1` (see `app/main.py`). A missing deployment is 404 (`deployment not found`) via `_get_deployment`.

| Endpoint | Behaviour |
| --- | --- |
| POST /emergency/disable-public | Disables every ACTIVE or VERIFICATION_FAILED public deployment, returns `{disabled}` plus `failed` if a route could not be removed |
| POST /deployments | Creates a deployment in DRAFT, 201 |
| GET /deployments | Lists deployments by `created_at` |
| GET /deployments/{deployment_id} | Returns one deployment |
| GET /deployments/{deployment_id}/preview | Returns `build_preview` |
| POST /deployments/{deployment_id}/validate | DRAFT, VALIDATION_FAILED, ROLLED_BACK or DISABLED only, else 409 |
| POST /deployments/{deployment_id}/approve | READY_FOR_APPROVAL only, else 409 |
| POST /deployments/{deployment_id}/apply | APPROVED only, else 409 |
| POST /deployments/{deployment_id}/rollback | Guarded by `rollback_deployment`: ValueError becomes 409, `RouteNotRemoved` 502 |
| POST /deployments/{deployment_id}/disable | Guarded by `disable_deployment`: ValueError becomes 409, `RouteNotRemoved` 502 |
| POST /deployments/{deployment_id}/cancel | DRAFT, VALIDATION_FAILED, READY_FOR_APPROVAL or APPROVED only, else 409. Touches no route or record |

## Create

`POST /deployments` requires an existing service (404 `service not found`) and domain (404 `domain not found`). A `sensitive` service is rejected with 422 (`sensitive service cannot be deployed`). Hostname is `subdomain.lower() + '.' + domain.zone.lower()`. The new row stores `service_id`, `service_name`, `hostname`, `ingress`, `access`, state `DRAFT`, and empty errors. Audit: `deployment.create` with the hostname.

## Preview

`build_preview(db, deployment)` runs `validate_deployment` and renders the Traefik YAML for the resulting spec when one exists. It returns the service dict (or null), `backend` (empty when there is no spec), `hostname`, `dns_provider`, `dns_changes`, `ingress`, `tls: true`, `access`, `status`, `traefik_yaml`, `conflicts`, and `checks`.

- `dns_provider` is the longest matching `Domain.zone` that the hostname equals or ends with (`.` + zone); otherwise null.
- The proposed record depends on `record_kind` (a `private` deployment is always treated as `tailscale`):
  - `tailscale`: `A` to `GATEHOUSE_PROXY_ADDRESS`, with the check "proxy address configured".
  - `direct`: `A` to `GATEHOUSE_PUBLIC_ADDRESS`, or "looked up when applied"; proxied when the provider is Cloudflare.
  - `tunnel`: `CNAME` to `GATEHOUSE_TUNNEL_TARGET` when set, otherwise no record. Either way the owner adds the hostname to the existing tunnel; Gatehouse never changes it.
- In cluster mode (below) `traefik_yaml` shows the Kubernetes objects instead of a Traefik file.
- `status` is `ready` when `gatehouse_live_dns` is set, otherwise `skipped (dry run)`. Preview applies nothing.

## Validate

`POST /deployments/{id}/validate` accepts only DRAFT, VALIDATION_FAILED, ROLLED_BACK, or DISABLED; any other state is 409 (`cannot validate from <state>`). It calls `transition(deployment, 'VALIDATING')`, commits, then runs `validate_deployment`.

- All checks pass: state becomes `READY_FOR_APPROVAL`, errors cleared.
- Any check fails, or no spec is produced: state becomes `VALIDATION_FAILED`, `errors_json` is the failing check details.
- Audit: `deployment.validate` with the resulting state and dns `skipped (dry run)`.

`validate_deployment` checks, in order:

1. Service exists. If not, returns the checks and null, with no spec.
2. Service not sensitive. A sensitive service fails with its `classification_reason`; otherwise passes with the reason or `ok`.
3. Hostname valid, via `traefik.is_valid_hostname` on the lowercased hostname. Invalid returns the checks and null, with no spec and no further checks.
4. No conflicts. The spec is checked with `traefik.detect_conflicts` against the specs of other ACTIVE and APPROVED deployments (self excluded, via `_other_specs`), plus this spec. Detail joins each conflict as `kind: detail`.
5. Config valid. `traefik.build_dynamic_config([spec])` is validated with `traefik.validate_config`; any errors fail the check. If the generator itself refuses the spec (invalid route id, access value or backend URL, which includes a `tcp://` backend because the router is HTTP only) it raises `ValueError`, which becomes a failed `config valid` check with the reason as detail and no spec, not a 500.

`build_route_spec` builds the spec: backend is `protocol://address:port` from the service, hostname lowercased, id is the deployment id, with the deployment access and ingress, and `tls: true`.

## Approve

`POST /deployments/{id}/approve` accepts only READY_FOR_APPROVAL, else 409. If the service classification is `unknown` and `reviewed` is false, 422. For `public` and `public_auth`, `confirm_hostname` must equal the hostname exactly, else 422: the typed-hostname gate is enforced by the server, not only by the UI. Audit actor is `payload.approved_by`, event `deployment.approve` with hostname and access.

## Two ways to publish

`uses_cluster` is true for a `direct` deployment with `public` or `public_auth` access when `GATEHOUSE_PUBLIC_ENTRYPOINT` is set. Then the route is a set of objects in Gatehouse's own namespace (`app/publish_k8s.py`): a Service and Endpoints for the backend, a basic-auth Middleware for `public_auth`, and an IngressRoute on that one entrypoint, picked up by the cluster's existing Traefik. Everything else is a Traefik dynamic file. Cluster mode adds the checks "public entrypoint", "cluster route" and, for `public_auth`, "sign-in set".

## Apply

`POST /deployments/{id}/apply` accepts only APPROVED, else 409, moves to APPLYING, then `apply_deployment`:

1. Re-runs validation. Any failed check: `APPLY_FAILED`, nothing is published.
2. Publishes the route (cluster objects or the file) and saves the text in the revision store. A cluster route that cannot be read back, or a file that is missing or invalid, is `VERIFICATION_FAILED`.
3. Only with `GATEHOUSE_LIVE_DNS=1`: writes and verifies the DNS record (`app/dns_records.py`). It refuses to touch a name that holds a record Gatehouse did not create. If this step fails the route is removed again and the state is `APPLY_FAILED` (`VERIFICATION_FAILED` if the route could not be removed). A tunnel deployment without `GATEHOUSE_TUNNEL_TARGET` writes nothing.
4. `ACTIVE`.

Audit: `deployment.apply`, and `dns.record_written` when a record was written. The VERIFYING state is listed in `ALLOWED_TRANSITIONS` but `apply_deployment` does not pass through it.

## Rollback

Only from ACTIVE, APPLY_FAILED or VERIFICATION_FAILED, else 409.

- File mode with a previous revision: restores that text. State `ROLLED_BACK`; DNS untouched.
- File mode with only a first revision, and always in cluster mode: removes the route, so a public route is never left open by a rollback. Then deletes the DNS record this deployment wrote.

## Disable

Same guard. Removes the route, then the DNS record this deployment wrote. State `DISABLED`.

A record is deleted only if this deployment wrote it, no other ACTIVE deployment uses the hostname, and it still carries the ownership marker. If it cannot be deleted (real DNS switched off since, or the provider fails) the route is still removed and `errors` says the record was left. If the route itself cannot be removed, the request fails with 502 and the state does not change.

## Emergency disable-public

`disable_all_public` disables every `public` or `public_auth` deployment in ACTIVE or VERIFICATION_FAILED. A failure on one does not stop the others.

## Keeping a direct record current

`app/workers/public_address.py` runs every 5 minutes. Only with real DNS on, a public entrypoint set and an ACTIVE direct public deployment that wrote a record, it looks up the network's public address and updates Gatehouse's own `A` record if it changed.

## Route file and revisions

- Route file: `settings.gatehouse_traefik_dynamic_dir / ('gh-' + deployment.id + '.yml')` (`_dynamic_path`).
- Revision directory: `settings.gatehouse_data_dir / 'revisions' / deployment.id` (`_revision_dir`), via `traefik.RevisionStore`.
- Apply writes the file with `traefik.write_atomic` and stores the same YAML text with `store.save`, which returns the revision recorded on the deployment.
- In file mode, rollback reads the previous revision with `store.previous(deployment.revision)` and restores it with `write_atomic`; a first-revision rollback deletes the file instead.
- Disable deletes the file. No endpoint in these files deletes the revision directory.
- A revision id is the first 12 hex characters of the SHA-256 of the text, so saving text identical to an earlier revision reuses that revision and does not append. History is a set of distinct configs, not a log: after config A, then B, then A again, there are two revisions, the deployment points at the first, and "previous" from there is nothing, so a rollback removes the file instead of returning to B.

## Output and errors

`deployment_out` returns id, service_id, service_name, hostname, ingress, access, state, errors, revision, created_at, and updated_at. `errors` comes from `deployment_errors`, which parses `errors_json` and returns an empty list when parsing fails.

State-guard failures surface as 409 with a `cannot ... from <state>` detail; the rollback and disable guards surface as 409 with `cannot move from <state> to ROLLED_BACK` or `cannot move from <state> to DISABLED`.

## Verification status

| Claim | Evidence | Level |
| --- | --- | --- |
| Create, validate, approve, apply write one `gh-<id>.yml` and reach ACTIVE | Two private deployments driven through the UI on the production host (2026-12-02), and route B again through the API on the fixed image; files seen on the data volume | live |
| Disable removes only that deployment's file | Deployment B disabled, deployment A's file byte-identical (sha256) before and after; repeated on the fixed image with the roles reversed | live |
| Roll back a first-revision ACTIVE route removes the file and ends ROLLED_BACK | Live on the fixed image: route A (first revision, ACTIVE) returned 200 ROLLED_BACK, its file was removed, and route B's file stayed byte-identical. The same call returned 409 on the previous image | live |
| Roll back a two-revision route restores revision 1 byte for byte | Local dev instance | integration (local) |
| Invalid transitions return 409 for rollback and disable | Live on the fixed image: rollback and disable from ROLLED_BACK and from READY_FOR_APPROVAL returned 409 and the route files were unchanged; also run on a local dev instance | live, integration (local) |
| Apply writes no DNS with `GATEHOUSE_LIVE_DNS=0` | `_write_dns` returns first; the production host runs with 0 | code reading |
| Cluster publishing, DNS write, verify and delete | Mock Kubernetes and DNS transports, local | integration (mock). NOT VERIFIED live |
| Public approval needs the typed hostname; cancel | Local dev instance | integration (local) |
| A written file is served by Traefik | Not verified: no Traefik on the production host consumes the data volume | NOT VERIFIED |
