# DNS providers

Five adapters live in `packages/dns-providers/gatehouse_dns/`. All implement the interface in `base.py`: `validate_credentials`, `list_zones`, `list_records`, `create_record`, `update_record`, `delete_record`, `verify_record`. `registry.get_provider(name, credential)` builds one.

**No adapter has ever talked to a real provider.** Every result below comes from code reading, mock transports, or (once) a published AWS example. A mock proves the adapter parses the shapes its author expected; it does not prove the provider sends those shapes.

## What the API does with them today

- Adding a connection stores the credential Fernet-encrypted (`app/security.py`) and returns only the last four characters (`credential_hint`).
- `POST /api/v1/dns-connections/{id}/validate` is the only call that contacts a provider, and only when `GATEHOUSE_LIVE_DNS=1`; otherwise it answers 409 `live_dns_disabled` without any network traffic.
- Applying a deployment writes Traefik files only. Creating, verifying or deleting DNS records through the adapters is **not wired to any endpoint**: the preview shows the record that would be created and nothing more. Acceptance item 7 (create and verify an approved record) is therefore not met: the adapter methods exist and are mock-tested, but no endpoint calls them, so even with credentials nothing could be demonstrated.
- Listing zones through an adapter is not exposed either: the Domains page takes a typed zone name. Acceptance item 5 is therefore only partly met: a typed zone appears in the GUI and can be selected for a deployment, but no zone is ever fetched from a provider.

## Shared behaviour (`base.py`)

- Credential format is provider-specific and given on each page. A wrong format raises `ProviderError` when the adapter is built.
- Requests time out after 30 seconds. A `429` is retried once after `Retry-After`, capped at 5 seconds. Any other status of 400 or above raises `ProviderError('request to <url> failed with status <n>')`.
- Error text carries the status and the URL, never a response body, header or credential. The URLs contain zone and record identifiers only, **except Namecheap**, which does not use this path (see its page).
- List calls follow pagination for Cloudflare, DigitalOcean and Route 53, up to 100 pages, then raise instead of returning a silently short list. Before 2026-12-02 these three returned only the provider's first page (for example 20 zones for Cloudflare and 20 items for DigitalOcean, by their documented defaults), so a larger account would have lost zones and records without any error.
- `httpx` request logging is pinned to WARNING by the API (`install_logging_filter`), because it logs full URLs at INFO.

## Ownership rule

An adapter may change or delete only records Gatehouse created. How each one marks them:

| Provider | Marker | Granularity |
|---|---|---|
| Cloudflare | `comment` on the record equals `managed-by=gatehouse` | the record itself |
| Porkbun | companion `TXT` record at `_gatehouse.<name>` containing the marker | the name (every record at that name counts as owned) |
| DigitalOcean | same companion `TXT` | the name |
| Route 53 | same companion `TXT` | the name |
| Namecheap | none possible, so **writes are disabled** (`docs/DECISIONS.md` item 6) | n/a |

Companion records mean ownership is decided per name, so an unrelated record that happens to share the name of an owned record would pass the check. Gatehouse only ever asks to change record ids it created, but the adapter would not stop a caller that asked about another record at an owned name. If the companion record fails to be created after the main record succeeded, the main record exists but Gatehouse can no longer change or delete it (the safe direction).

## Verification matrix

| Provider | Unit/mock | Live | Notes |
|---|---|---|---|
| Cloudflare | yes (create sets marker, unowned delete refused); pagination checked inline with a mock | no | |
| Porkbun | yes (list parses, errors hide credentials) | no | |
| DigitalOcean | pagination checked inline with a mock; otherwise none | no | module says "NOT verified against the live API" |
| Route 53 | SigV4 matched AWS's published IAM example once, inline; pagination checked inline with a mock | no | never signed a real Route 53 request |
| Namecheap | none; writes disabled | no | docstring: "NOT verified against the live API" |

Acceptance item 4 ("at least two independent adapters") is met for mocks only and is NOT VERIFIED live.
