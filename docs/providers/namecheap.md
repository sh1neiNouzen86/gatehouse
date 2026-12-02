# Namecheap

Adapter: `gatehouse_dns/namecheap.py`. API: `https://api.namecheap.com/xml.response`. **Writes are disabled; this adapter can list and validate only.** Decision recorded in `docs/DECISIONS.md` item 6 (2026-12-02).

## Credential

`<ApiUser>:<ApiKey>:<ClientIp>`, exactly three non-empty parts. Namecheap requires the client IP to be on the account's allow-list; that is Namecheap's rule and was not tested here.

Namecheap's API takes its parameters, including `ApiKey`, in the query string. This is the one adapter where a secret sits in the URL, so it does not use the shared request helper whose errors print the URL. Its own errors contain only: `request failed: <exception class>`, `Namecheap request failed with status <n>`, `invalid XML response from Namecheap`, or `Namecheap <command> failed: <text of Namecheap's own error elements>`. The key is not in any of them.

`httpx` writes every request URL, query included, to its INFO log. With the root logger at INFO (the Windows service installer does exactly that) the key appeared verbatim in the log; this was reproduced with a mock transport on 2026-12-02. The API now pins `httpx` and `httpcore` to WARNING (`install_logging_filter` in `app/security.py`) and the same experiment prints nothing. The fix has been running in production since 2026-12-02; the leak experiment itself was run locally with a mock transport, never against a real Namecheap account. Any other use of the adapter outside the API must do the same.

## Calls

| Method | Behaviour |
|---|---|
| `validate_credentials` | `namecheap.domains.getList`; false on any `ProviderError` |
| `list_zones` | `namecheap.domains.getList`, one zone per `Domain` element (first page only) |
| `list_records` | `namecheap.domains.dns.getHosts`, converted to full names |
| `verify_record` | list the records and look for the same type, name and content |
| `create_record` | raises `Namecheap writes are disabled: setHosts replaces every record and is unverified` before any network call |
| `update_record`, `delete_record` | raise `not supported safely for Namecheap` |

The code that would write is still present after the `raise` in `create_record` and is unreachable. It is kept as the starting point for a future version, not as a working feature.

## Why writes are off

`namecheap.domains.dns.setHosts` replaces the **entire** host list of a domain, and can reset email settings. Namecheap records carry no comment, so Gatehouse cannot mark the ones it owns. A write would be a read-merge-write that could drop or overwrite records Gatehouse never created, which breaks the ownership rule every other adapter keeps. Enabling it needs, together: a read-merge-write that preserves every existing host, a verified ownership marker (a companion TXT as Route 53 uses), and a run against a Namecheap sandbox account. None of that exists.

## Not handled

- `getList` and `getHosts` return pages in Namecheap's API; the adapter reads the first page only.
- `_split_zone` splits at the first dot, which is correct for `example.com` and `example.co.uk` and wrong for a subdomain passed as a zone. Zones come from `getList`, which lists registered domains only.
- The XML is parsed with the standard library's `ElementTree` from a response over HTTPS from Namecheap; no untrusted party writes that XML.

## Verification

None: no test, no mock run, no live call.
