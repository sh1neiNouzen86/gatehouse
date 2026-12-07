# Amazon Route 53

Adapter: `gatehouse_dns/route53.py`. API: `https://route53.amazonaws.com`, version `2013-04-01` (XML). Requests are signed by hand with AWS Signature Version 4 (service `route53`, region `us-east-1`, host `route53.amazonaws.com`), with no AWS SDK.

## Credential

`<AccessKeyId>:<SecretAccessKey>`, split on the first colon, both non-empty. Temporary credentials with a session token are **not supported**: no `X-Amz-Security-Token` header is sent. Per AWS's documentation the IAM user needs `route53:ListHostedZones`, `route53:ListResourceRecordSets` and `route53:ChangeResourceRecordSets` on the zones concerned; that was not tried here.

## Calls

| Method | Request |
|---|---|
| `validate_credentials` | `GET /2013-04-01/hostedzone` (first page only); true if it returns |
| `list_zones` | `GET /2013-04-01/hostedzone`, following `IsTruncated` / `NextMarker` |
| `list_records` | `GET /2013-04-01/hostedzone/{id}/rrset`, following `IsTruncated` / `NextRecordName` / `NextRecordType` / `NextRecordIdentifier` |
| `create_record` | refuse if a record with the same name and type exists without the marker; then `CREATE` the record and a companion `TXT` |
| `update_record` | ownership check, then `UPSERT` |
| `delete_record` | ownership check, `DELETE` the record, then its companion, best effort |
| `verify_record` | list the records and look for the same type, name and content |

The zone id is the hosted zone id without the `/hostedzone/` prefix. A record's id is synthetic: `<name>|<type>|<content>`. Pagination stops with an error after 100 pages.

## Ownership

Same companion `TXT` at `_gatehouse.<name>` as Porkbun, per name. `create_record` additionally refuses to touch a name and type that already exist without the marker.

## Behaviour to know

- Route 53 groups values: one record set per name and type can hold several values. `list_records` reports one record per value, `UPSERT` replaces the whole set with the single value given, and `DELETE` must match the existing set exactly. Deleting one value of a multi-value set therefore fails with a 400 from AWS (safe), and updating an owned multi-value set would drop the other values. Gatehouse creates single-value `A` records only.
- `TXT` values are wrapped in double quotes on write and unwrapped on read; a TXT value longer than 255 characters would need splitting, which the adapter does not do.
- `extra_headers` on `_signed_headers` is accepted but unused by the adapter.
- A failed request raises `Route53 request failed with status <n>`; neither the response body nor any header is included.

## Verification

- Signing: the output matched the signature in AWS's published IAM `ListUsers` example once, by an inline check on 2026-12-02. No saved test. That example is for a different service and a fixed date; it proves the canonicalisation and key derivation, not that Route 53 accepts these requests.
- Inline, not saved: two pages of zones and two of record sets are all returned, with the right continuation parameters.
- Live: never run. The adapter has never signed a real Route 53 request.
