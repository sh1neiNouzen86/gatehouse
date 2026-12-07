# Cloudflare

Adapter: `gatehouse_dns/cloudflare.py`. API: `https://api.cloudflare.com/client/v4`.

## Credential

A Cloudflare API token, stored as given and sent as `Authorization: Bearer <token>`. Per Cloudflare's documentation a token scoped to the zones concerned with `Zone: Read` and `DNS: Edit` is enough; Gatehouse does not need a global API key and does not accept one. That permission set is from Cloudflare's docs and was not tried here.

## Calls

| Method | Request |
|---|---|
| `validate_credentials` | `GET /user/tokens/verify`; true when `success` and, if a status is present, `status == "active"` |
| `list_zones` | `GET /zones?page=N&per_page=50`, all pages |
| `list_records` | `GET /zones/{zone}/dns_records?page=N&per_page=100`, all pages |
| `create_record` | `POST /zones/{zone}/dns_records` with `comment: "managed-by=gatehouse"` |
| `update_record` | `GET` the record, refuse unless its comment holds the marker, then `PUT` (the marker is re-written) |
| `delete_record` | `GET` the record, refuse unless its comment holds the marker, then `DELETE` |
| `verify_record` | list the records and look for the same type, name and content |

Zone id is Cloudflare's own zone id (not the name). Pagination follows `result_info.total_pages` and stops with an error after 100 pages instead of returning a short list.

## Ownership

The marker lives in the record's `comment` field, so ownership is per record. A record without the marker, or with someone else's comment, is refused with `refusing to modify record not owned by Gatehouse`. Comments are a Cloudflare feature; whether they are available on every plan was not checked.

## Not handled

- `create_record` does not check for an existing record with the same name and type, so it can create a duplicate; Cloudflare may reject some of these itself.
- `proxied` is passed through as given; the adapter does not decide it. Apply asks for proxied records for `direct` and `tunnel` deployments and unproxied ones for tailnet routes.

## Changes beyond DNS

`app/cloudflare_outside.py`, used only as described in `docs/architecture/PUBLISHING.md`.

| Purpose | Calls | Token permission (from Cloudflare's docs, not tried) |
|---|---|---|
| Zone settings | `GET` and `PATCH /zones/{zone}/settings/{ssl, tls_client_auth, always_use_https, min_tls_version}` | Zone Settings: Read to check, Edit to change |
| Tunnels | `GET /accounts/{account}/cfd_tunnel`, `GET` and `PUT .../cfd_tunnel/{id}/configurations` | Account, Cloudflare Tunnel: Read to list, Edit to change |

A token without a permission gets `refused`, not a partial result. Give these only to a token used for that purpose.

## Verification

- Mock: create sets the marker; deleting an unowned record raises (test in `packages/dns-providers/tests/test_dns.py`).
- Inline, not saved as tests: three pages of zones and two of records are all returned; a mock that pages forever ends in `ProviderError`.
- Zone settings and tunnels: a fake API, local.
- Live: never run. No Cloudflare API call has been made by Gatehouse.
