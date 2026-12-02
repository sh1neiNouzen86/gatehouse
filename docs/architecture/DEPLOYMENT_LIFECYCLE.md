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

`POST /deployments` requires an existing service (404 `service not found`) and domain (404 `domain not found`). A `sensitive` service with access other than `private` is rejected with 422 (`a sensitive service can only be published privately`). Hostname is `subdomain.lower() + '.' + domain.zone.lower()`. The new row stores `service_id`, `service_name`, `hostname`, `ingress`, `access`, state `DRAFT`, and empty errors. Audit: `deployment.create` with the hostname.

## Preview

`build_preview(db, deployment)` runs `validate_deployment` and shows what applying would publish: the route as cluster objects or a Traefik file (empty for a name-only publication), and the DNS record. `status` is `ready` when real DNS is on, otherwise `skipped (dry run)`. Preview applies nothing.

## Validate

`POST /deployments/{id}/validate` accepts only DRAFT, VALIDATION_FAILED, ROLLED_BACK, or DISABLED; any other state is 409. All checks passing gives `READY_FOR_APPROVAL`; any failure gives `VALIDATION_FAILED` with the failing details as `errors`.

`validate_deployment` checks, in order: the service exists; a `sensitive` service is private; the hostname is valid; the combination is supported (`PUBLISHING.md`); no conflicts with other `ACTIVE` or `APPROVED` deployments; the generated configuration is valid (and in cluster mode that Gatehouse is in a cluster); a sign-in is stored for `public_auth`; the proxy address is set when the record points at the proxy.

## Approve

`POST /deployments/{id}/approve` accepts only READY_FOR_APPROVAL, else 409. A service classified `unknown` or `sensitive` needs `reviewed: true`, else 422. For `public` and `public_auth`, `confirm_hostname` must equal the hostname exactly: the typed-hostname gate is enforced by the server. Audit actor is `approved_by`, event `deployment.approve`.

## Apply

`POST /deployments/{id}/apply` accepts only APPROVED, else 409, then `apply_deployment`:

1. Re-runs validation. Any failed check: `APPLY_FAILED`, nothing is published.
2. Records how it is about to publish, then writes the route (cluster objects or a file; nothing for a name-only publication) and saves the text in the revision store. A route that cannot be read back is `VERIFICATION_FAILED`.
3. Tunnel publication with Cloudflare management on and a tunnel chosen: adds the hostname to the tunnel.
4. With `GATEHOUSE_LIVE_DNS=1`: writes and verifies the DNS record, never over a record Gatehouse did not create.
5. `ACTIVE`.

A failure in step 3 or 4, or anything unforeseen, removes the tunnel rule and the route: `APPLY_FAILED`, or `VERIFICATION_FAILED` if the route could not be removed. Audit: `deployment.apply`, `tunnel.hostname_added`, `dns.record_written`.

## Rollback

Only from ACTIVE, APPLY_FAILED or VERIFICATION_FAILED, else 409.

- A file route with a previous revision: restores that text. State `ROLLED_BACK`; DNS untouched.
- Otherwise, and always for a cluster route: removes the route, so a public route is never left open by a rollback, then the tunnel rule and the DNS record this deployment added.

## Disable

Same guard. Removes the route (as it was written), the tunnel rule Gatehouse added, then the DNS record this deployment wrote. State `DISABLED`.

A record or tunnel rule is removed only if this deployment added it. If it cannot be (management or real DNS switched off since, or the provider fails) the route is still removed and `errors` says what was left. If the route itself cannot be removed, the request fails with 502 and the state does not change.

## Emergency disable-public

`disable_all_public` disables every `public` or `public_auth` deployment in ACTIVE or VERIFICATION_FAILED. A failure on one does not stop the others.

## Keeping a direct record current

`app/workers/public_address.py` runs every 5 minutes. Only with real DNS on and an ACTIVE direct public deployment that wrote a record, it looks up the network's public address and updates Gatehouse's own `A` record if it changed.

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
| The current publishing cases | See `PUBLISHING.md` | mock, local, and live where stated |
| Public approval needs the typed hostname; cancel | Local dev instance | integration (local) |
| A written file is served by Traefik | Not verified: no Traefik on the production host consumes the data volume | NOT VERIFIED |
