# DigitalOcean

Adapter: `gatehouse_dns/digitalocean.py`. API: `https://api.digitalocean.com/v2`. The module's own docstring says it was written from the public API docs and **not verified against the live API**.

## Credential

A personal access token, sent as `Authorization: Bearer <token>`. It must be non-blank. DigitalOcean's docs describe read and write scopes; which scope the domain endpoints need was not checked here.

## Calls

| Method | Request |
|---|---|
| `validate_credentials` | `GET /account`; true when the response has an `account` object |
| `list_zones` | `GET /domains?page=N&per_page=200`, all pages |
| `list_records` | `GET /domains/{domain}/records?page=N&per_page=200`, all pages; companion records are hidden |
| `create_record` | `POST /domains/{domain}/records`, then a companion `TXT` |
| `update_record` | ownership check, then `PUT /domains/{domain}/records/{id}` |
| `delete_record` | ownership check, `DELETE` the record, then its companion, best effort |
| `verify_record` | list the records and look for the same type, name and content |

The zone id is the domain name. Pagination follows `links.pages.next` and stops with an error after 100 pages.

The pagination matters most here: DigitalOcean returns 20 items per call by default, and the ownership check reads the record list to find the record and its companion. Before pagination was added, a record past the first 20 would be reported as "record not found" and could not be updated or deleted (a safe failure, but a broken one).

## Ownership

DigitalOcean records have no comment field, so ownership uses the same companion `TXT` at `_gatehouse.<name>` as Porkbun, decided per name. Failure modes are the same as on that page.

`DELETE` does not use the shared helper, so it does not retry on 429; it raises `request to <url> failed with status <n>`.

## Verification

- Inline, not saved: three pages of domains and records are all returned.
- Live: never run. No test exists for this adapter.
