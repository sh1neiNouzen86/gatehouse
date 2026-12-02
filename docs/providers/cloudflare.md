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
- Zone settings (SSL mode, Authenticated Origin Pulls, Always HTTPS, minimum TLS) are never read or changed.

## Verification

- Mock: create sets the marker; deleting an unowned record raises (test in `packages/dns-providers/tests/test_dns.py`).
- Inline, not saved as tests: three pages of zones and two of records are all returned; a mock that pages forever ends in `ProviderError`.
- Live: never run. No Cloudflare API call has been made by Gatehouse.
