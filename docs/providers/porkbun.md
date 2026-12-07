# Porkbun

Adapter: `gatehouse_dns/porkbun.py`. API: `https://api.porkbun.com/api/json/v3`.

## Credential

`<apikey>:<secretapikey>`, split on the first colon; both parts must be non-empty. Both are sent in the JSON body of every request (`apikey`, `secretapikey`), never in the URL or a header, so the URLs in error messages carry no secret. Porkbun requires API access to be switched on per domain in its dashboard; that is Porkbun's rule and was not tested here.

## Calls

| Method | Request |
|---|---|
| `validate_credentials` | `POST /ping`; true when `status == "SUCCESS"` |
| `list_zones` | `POST /domain/listAll` |
| `list_records` | `POST /dns/retrieve/{domain}` |
| `create_record` | `POST /dns/create/{domain}`, then a companion record (below) |
| `update_record` | ownership check, then `POST /dns/edit/{domain}/{id}` |
| `delete_record` | ownership check, `POST /dns/delete/{domain}/{id}`, then the companion record, best effort |
| `verify_record` | list the records and look for the same type, name and content |

The zone id is the domain name. A response whose `status` is not `SUCCESS` raises `Porkbun <action> failed` with no body.

## Ownership

Porkbun records have no comment field, so each record Gatehouse creates gets a companion `TXT` record at `_gatehouse.<name>` (`_gatehouse` for the apex) whose content is `managed-by=gatehouse`. A record counts as owned when a companion exists for its full name. `list_records` hides companions and reports the marker on the record they cover. Ownership is therefore per name, not per record id (see the shared note in `README.md`).

If the companion cannot be created after the main record was, the call raises and the main record stays; Gatehouse can then no longer change it. If deleting the companion fails after the main record was deleted, the companion is left behind; this is swallowed and harmless.

## Not handled

- `domain/listAll` is paged by a `start` index in Porkbun's API; the adapter sends none, so it reads only the first page. An account with a very large number of domains would be cut short without an error.
- Records are retrieved in one call; Porkbun returns them all.

## Verification

- Mock: a listing parses, and an error response (HTTP 500) raises without the credential in the message (test in `test_dns.py`).
- Live: never run.
