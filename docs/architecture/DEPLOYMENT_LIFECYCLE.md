# Deployment lifecycle

Sources: `apps/api/app/deploy.py` and `apps/api/app/api/deployments.py`, as on disk.

## Overview

A deployment exposes one service at one hostname. It is created in `DRAFT`, validated, approved, applied by writing a Traefik dynamic-config file, and then `ACTIVE`. From there it can be rolled back or disabled. DNS is never applied by these endpoints: preview and the validate/apply audit records note DNS as skipped (dry run).

## States and allowed transitions

`ALLOWED_TRANSITIONS` in `deploy.py` is the only transition table. `transition(deployment, target)` raises `ValueError` (`cannot move from <state> to <target>`) when the target is not listed for the current state.

| State | May move to |
| --- | --- |
| DRAFT | VALIDATING |
| VALIDATING | READY_FOR_APPROVAL, VALIDATION_FAILED |
| VALIDATION_FAILED | VALIDATING |
| READY_FOR_APPROVAL | APPROVED, VALIDATING |
| APPROVED | APPLYING |
| APPLYING | VERIFYING, APPLY_FAILED |
| VERIFYING | ACTIVE, VERIFICATION_FAILED |
| ACTIVE | DISABLED, ROLLED_BACK |
| APPLY_FAILED | APPLYING, DISABLED, ROLLED_BACK |
| VERIFICATION_FAILED | APPLYING, DISABLED, ROLLED_BACK |
| ROLLED_BACK | VALIDATING |
| DISABLED | VALIDATING |

Note: `transition()` is only called for the VALIDATING and APPLYING entries. Other state changes in `deploy.py` and `deployments.py` assign `deployment.state` directly and commit, so they do not go through `transition()`.

## Endpoints

All endpoints are in `app/api/deployments.py`, under `/api/v1` (see `app/main.py`). A missing deployment is 404 (`deployment not found`) via `_get_deployment`.

| Endpoint | Behaviour |
| --- | --- |
| POST /emergency/disable-public | Disables every ACTIVE public deployment, returns `{disabled: count}` |
| POST /deployments | Creates a deployment in DRAFT, 201 |
| GET /deployments | Lists deployments by `created_at` |
| GET /deployments/{deployment_id} | Returns one deployment |
| GET /deployments/{deployment_id}/preview | Returns `build_preview` |
| POST /deployments/{deployment_id}/validate | DRAFT, VALIDATION_FAILED, ROLLED_BACK or DISABLED only, else 409 |
| POST /deployments/{deployment_id}/approve | READY_FOR_APPROVAL only, else 409 |
| POST /deployments/{deployment_id}/apply | APPROVED only, else 409 |
| POST /deployments/{deployment_id}/rollback | Guarded by `rollback_deployment`, ValueError becomes 409 |
| POST /deployments/{deployment_id}/disable | Guarded by `disable_deployment`, ValueError becomes 409 |

## Create

`POST /deployments` requires an existing service (404 `service not found`) and domain (404 `domain not found`). A `sensitive` service is rejected with 422 (`sensitive service cannot be deployed`). Hostname is `subdomain.lower() + '.' + domain.zone.lower()`. The new row stores `service_id`, `service_name`, `hostname`, `ingress`, `access`, state `DRAFT`, and empty errors. Audit: `deployment.create` with the hostname.

## Preview

`build_preview(db, deployment)` runs `validate_deployment` and renders the Traefik YAML for the resulting spec when one exists. It returns the service dict (or null), `backend` (empty when there is no spec), `hostname`, `dns_provider`, `dns_changes`, `ingress`, `tls: true`, `access`, `status`, `traefik_yaml`, `conflicts`, and `checks`.

- `dns_provider` is the longest matching `Domain.zone` that the hostname equals or ends with (`.` + zone); otherwise null.
- Tunnel ingress: appends a `tunnel route` check, ok, noting the existing tunnel is read-only, the owner adds the hostname to the tunnel, and no DNS change is proposed. No `dns_changes`.
- Other ingress: appends a `proxy address configured` check. When `GATEHOUSE_PROXY_ADDRESS` is set, `dns_changes` is one entry: create an A record for the hostname with that address as content. When unset, the check detail says to set `GATEHOUSE_PROXY_ADDRESS` to the proxy host address.
- `status` is `ready` when `gatehouse_live_dns` is set, otherwise `skipped (dry run)`. Preview proposes DNS only; it applies nothing.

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

`POST /deployments/{id}/approve` accepts only READY_FOR_APPROVAL, else 409 (`cannot approve from <state>`). If the service classification is `unknown` and the request body has `reviewed` false, it is 422 (`reviewed:true required when classification is unknown`). Otherwise state becomes `APPROVED`. Audit actor is `payload.approved_by`, event `deployment.approve`.

## Apply

`POST /deployments/{id}/apply` accepts only APPROVED, else 409 (`cannot apply from <state>`). It calls `transition(deployment, 'APPLYING')`, commits, then `apply_deployment`:

1. Re-runs `validate_deployment`. If there is no spec or any check fails, state becomes `APPLY_FAILED`, `errors_json` is the failing check details, and it commits and returns. No file is written.
2. Writes the rendered YAML atomically to the route file (see below) and saves it in the revision store; `deployment.revision` is set to the saved revision.
3. If the file does not exist after the write, state becomes `VERIFICATION_FAILED` with error `traefik file missing after write`.
4. If `validate_config` reports errors, state becomes `VERIFICATION_FAILED` with those errors.
5. Otherwise state becomes `ACTIVE` and errors are cleared.

Audit: `deployment.apply` with the resulting state and dns `skipped (dry run)`. The APPLYING and VERIFYING states exist in `ALLOWED_TRANSITIONS` but `apply_deployment` assigns APPLY_FAILED, VERIFICATION_FAILED, or ACTIVE directly; it does not pass through VERIFYING via `transition()`.

## Rollback

`rollback_deployment` refuses any state not in `ALLOWED_TRANSITIONS` for `ROLLED_BACK`, raising `ValueError`; the endpoint turns that into 409. Only ACTIVE, APPLY_FAILED, and VERIFICATION_FAILED list `ROLLED_BACK`, so only those states can roll back.

- With a previous revision: it reads the previous revision text from the revision store, writes it atomically to the route file, sets `deployment.revision` to the previous revision, and sets state `ROLLED_BACK` with errors cleared.
- With no previous revision (first-revision rollback): it removes the route file if it exists, leaves `deployment.revision` unchanged, and sets state `ROLLED_BACK` with errors cleared.

Audit: `deployment.rollback` with the resulting state. Rollback touches only the route file and the deployment row; it does not change DNS and does not delete revision history.

## Disable

`disable_deployment` refuses any state not in `ALLOWED_TRANSITIONS` for `DISABLED`, raising `ValueError`; the endpoint turns that into 409. Only ACTIVE, APPLY_FAILED, and VERIFICATION_FAILED list `DISABLED`, so only those states can be disabled.

It removes the route file if it exists, sets state `DISABLED`, and clears errors. Audit: `deployment.disable` with the resulting state.

## Emergency disable-public

`disable_all_public` queries deployments where access is `public` or `public_auth` and state is `ACTIVE`, calls `disable_deployment` on each, and returns the count. Deployments in other states are not touched by this endpoint, even though `disable_deployment` would allow APPLY_FAILED and VERIFICATION_FAILED. Audit: `emergency.disable_public` with the disabled count.

## Route file and revisions

- Route file: `settings.gatehouse_traefik_dynamic_dir / ('gh-' + deployment.id + '.yml')` (`_dynamic_path`).
- Revision directory: `settings.gatehouse_data_dir / 'revisions' / deployment.id` (`_revision_dir`), via `traefik.RevisionStore`.
- Apply writes the file with `traefik.write_atomic` and stores the same YAML text with `store.save`, which returns the revision recorded on the deployment.
- Rollback reads the previous revision with `store.previous(deployment.revision)` and restores it with `write_atomic`; a first-revision rollback deletes the file instead.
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
| Apply never writes DNS | No DNS call exists in `deploy.py` or `deployments.py`; `GATEHOUSE_LIVE_DNS` is 0 | code reading |
| A written file is served by Traefik | Not verified: no Traefik on the production host consumes the data volume | NOT VERIFIED |
