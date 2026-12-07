# Routing

How a deployment becomes a Traefik route, and what each part really does. Sources: `packages/proxy-engine/gatehouse_proxy/traefik.py`, `apps/api/app/deploy.py`, `deploy/traefik/traefik.yml`, `deploy/examples/`. Verification status is at the end; read it before relying on any claim here.

Which combinations exist, and what each publishes, is in `PUBLISHING.md`. This page is about the route itself.

## What Gatehouse writes

File mode writes one file per deployment, `<GATEHOUSE_TRAEFIK_DYNAMIC_DIR>/gh-<deployment-id>.yml`, starting with `# managed-by=gatehouse — do not edit by hand`. The id is a server-generated `uuid4`, so the path is never built from user input. Cluster mode writes objects named `gh-<deployment-id>` (with `-allow`, `-host` and `-tls` for the extra ones), labelled `app.kubernetes.io/managed-by=gatehouse`; Gatehouse refuses to change or delete an object without the label. Objects that restrict a route are applied before the route, and the route is deleted first.

Shape of a private route in a file:

```yaml
http:
  routers:
    gh-<id>:
      rule: Host(`app.example.com`)
      entryPoints: [websecure]
      service: gh-<id>
      tls: {certResolver: letsencrypt-dns}
      middlewares: [gh-private-only]
  services:
    gh-<id>:
      loadBalancer: {servers: [{url: 'http://<address>:<port>'}]}
  middlewares:
    gh-private-only:
      ipAllowList: {sourceRange: ['100.64.0.0/10']}
```

## Restrictions in front of a backend

| Case | What is added | Meaning |
|---|---|---|
| `private` | a source list (`GATEHOUSE_PRIVATE_ALLOW`, nothing wider than `/8`) | An address check at the proxy, not a network boundary: a NAT or proxy in front that rewrites the source defeats it |
| `public` | nothing | Anyone who reaches the entry point is served |
| `public_auth` | `basicAuth` with the header removed before the backend | Users come from the sign-in set in the UI: the Secret `gatehouse-public-auth` in a cluster, `<data>/public-auth.htpasswd` (or `GATEHOUSE_TRAEFIK_USERS_FILE`) in file mode |
| raw TCP, public | `HostSNI` with TLS passthrough | The proxy cannot restrict or sign in anyone |

Any other access value makes both writers refuse; neither falls back to no restriction.

## Certificates

| Route | Resolver | In `deploy/traefik/traefik.yml` |
|---|---|---|
| public direct | `GATEHOUSE_PUBLIC_CERT_RESOLVER`, else `letsencrypt` (file) or none (cluster) | HTTP-01 on `web` |
| private and tunnel | `GATEHOUSE_PRIVATE_CERT_RESOLVER`, else `letsencrypt-dns` (file) or the public one (cluster) | DNS-01 with the proxy's own `CF_DNS_API_TOKEN` |
| plain-HTTP tunnel, raw TCP | none | |

A private hostname points at an address the certificate authority cannot reach, so only a DNS challenge validates it (`docs/DECISIONS.md` item 8). Limit the token to the zone.

## Backends

`<protocol>://<address>:<port>` from the service row: the node's tailnet address or address, or a cluster IP. The proxy must be able to reach it. Cluster mode needs a literal IPv4 address and refuses loopback and link-local. Link-local, unspecified and multicast hosts are refused everywhere, and a sensitive port is refused for anything but a private route.

## Validation and conflicts

The checks are listed in `DEPLOYMENT_LIFECYCLE.md`. Conflict detection only knows other Gatehouse deployments that are `ACTIVE` or `APPROVED`; it does not read hand-made files, other Traefik providers or a tunnel's rules (adding a tunnel hostname does refuse one the tunnel already routes).

## Writing, reverting and removing

- `write_atomic` writes a temporary file in the same directory and `os.replace`s it onto the target, so Traefik never reads a half-written file. The result is mode `0600`, so the Traefik process must be able to read files owned by the API user (it is root in the shipped compose file).
- Each apply stores the same text in `RevisionStore` (`<data>/revisions/<deployment-id>/`): files named `<n>-<rev>.yml`, where `<rev>` is the first 12 hex characters of the SHA-256 of the text. Because the id is a content hash, saving text identical to an earlier revision reuses that revision instead of appending, so the history is a set of distinct configs, not a log. Going from config A to B and back to A leaves two revisions, and "roll back" from A then has nothing earlier to restore.
- Rollback restores the previous revision's text, or, for a first revision, deletes the file. Disable deletes the file. Both act only on that deployment's own file; other routes' files are not opened.
- The `gh-private-only` and `gh-auth` middlewares are defined identically in every file that uses them; Traefik keeps the first definition.

## Verification status

Per-case results are in `PUBLISHING.md`. From earlier work on the production host: apply writes only that deployment's file, disable and a first-revision rollback remove only that file (live). Restoring a second revision was run on a local instance only. No Traefik on that host reads the files.
