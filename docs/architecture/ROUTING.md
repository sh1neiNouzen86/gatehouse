# Routing

How a deployment becomes a Traefik route, and what each part really does. Sources: `packages/proxy-engine/gatehouse_proxy/traefik.py`, `apps/api/app/deploy.py`, `deploy/traefik/traefik.yml`, `deploy/examples/`. Verification status is at the end; read it before relying on any claim here.

## What Gatehouse writes

One file per deployment: `<GATEHOUSE_TRAEFIK_DYNAMIC_DIR>/gh-<deployment-id>.yml`. The id is a server-generated `uuid4` (`app/models.py`), so the path is never built from user input. The file starts with the header `# managed-by=gatehouse — do not edit by hand` and holds YAML from `yaml.safe_dump(sort_keys=True)`.

Shape of a private route (`build_dynamic_config`):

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

Every router, service and middleware Gatehouse writes is named `gh-...`. `validate_config` rejects a config containing any other name, so Gatehouse cannot write into a router it does not own.

## Access modes

| `access` | Middleware | What it means |
|---|---|---|
| `private` | `gh-private-only`: `ipAllowList` of `100.64.0.0/10` | Only requests whose **source address** is in the Tailscale range are served. This is an address check at Traefik, not a network boundary: if Traefik sits behind another proxy or NAT that rewrites the source address, the check sees that address instead. |
| `public` | none | Served to anyone who can reach the entry point. |
| `public_auth` | `gh-auth`: `basicAuth` with `usersFile: /etc/traefik/users` | Needs that file inside the Traefik container. It is **not shipped**; create it with `htpasswd` first (`deploy/traefik/traefik.yml`). The sign-in form in the UI does not write it: that form feeds cluster routes only. Until the file exists Traefik leaves the route disabled. |

Any other `access` value makes the generator raise (`invalid access`); it never falls back to "no middleware".

## Ingress

`ingress` (`tailscale`, `tunnel`, `direct`) decides which DNS record is proposed and written (`DEPLOYMENT_LIFECYCLE.md`) and, for public `direct` deployments, where the route goes. The Traefik file itself is the same for all three.

Nothing stops `public` access with `tailscale` ingress. The API accepts it, and the record would point at a tailnet address.

## Public routes in a Kubernetes cluster

With `GATEHOUSE_PUBLIC_ENTRYPOINT` set, a public `direct` deployment is published as objects in Gatehouse's own namespace instead of a file (`apps/api/app/publish_k8s.py`):

| Object | Purpose |
|---|---|
| Service (no selector) and Endpoints | point at the backend IPv4 address and port; loopback and link-local are refused |
| Middleware `basicAuth` (`public_auth` only) | users from the Secret `gatehouse-public-auth`; the header is removed before the backend |
| IngressRoute | `Host(...)` on exactly the configured entrypoint, TLS with `GATEHOUSE_PUBLIC_CERT_RESOLVER` |

All are named `gh-<deployment-id>` and labelled `app.kubernetes.io/managed-by=gatehouse`; Gatehouse refuses to change or delete an object without that label, and discovery skips them. The IngressRoute is applied last and deleted first. The cluster's own Traefik, its entrypoints, certificate resolver and TLS options belong to whoever runs the cluster: Gatehouse does not read or change them.

## Entry points and TLS

Every generated file route is built with `tls=True` on entry point `websecure`; the `web` entry point is never used by a generated route. The names must exist in the Traefik static config, and `deploy/traefik/traefik.yml` defines them:

| Access | `certResolver` | Challenge |
|---|---|---|
| `public`, `public_auth` | `letsencrypt` | ACME HTTP-01 on `web`: the hostname must reach this Traefik on public port 80 |
| `private` | `letsencrypt-dns` | ACME DNS-01: Traefik writes a temporary TXT record with its own token (`CF_DNS_API_TOKEN`) |

A private hostname points at a Tailscale address (`100.64.0.0/10`) that the certificate authority cannot reach, so only a DNS challenge can validate it (`docs/DECISIONS.md` item 8). The token belongs to Traefik, not to Gatehouse: limit it to the zone, DNS Edit and Zone Read. The shipped config names the `cloudflare` provider; for another DNS host change `provider` and its variables. No certificate has been issued with either resolver: acceptance item 8 stays NOT VERIFIED.

## Backends

The backend is `<protocol>://<address>:<port>` from the service row (`build_route_spec`). `address` is the node's Tailscale address or address, or the ClusterIP for a Kubernetes service. The generated route only works if the machine running Traefik can reach that address.

`is_valid_backend_url` accepts only `http` or `https`, no credentials, no whitespace or control characters, a path of `''` or `/`, no query or fragment, a port from 1 to 65535, and a host that is an IP address or a list of valid DNS labels. A `tcp` service therefore fails validation with `invalid backend_url`: the router is an HTTP router and cannot serve it. Every service the Linux and Windows agents report is `tcp`, so none of them can be published today.

## Validation and conflicts

Order of checks in `validate_deployment` (details in `DEPLOYMENT_LIFECYCLE.md`):

1. The service exists and is not classified `sensitive`.
2. `is_valid_hostname`: lower-case, at least two DNS labels, each matched with `fullmatch` (a trailing newline used to pass), last label not all digits, 253 characters at most. This is what keeps a hostname from changing the Traefik rule.
3. `detect_conflicts` over the deployments that are `ACTIVE` or `APPROVED`, plus this one:
   - `invalid_hostname`
   - `duplicate_hostname`: the same hostname on two routes.
   - `unsafe_backend`: a link-local, unspecified or multicast host (this includes decimal and hex shorthand such as `2852039166`, which a C resolver reads as an address), or a sensitive port. The generator itself does not check this; the guard is the conflict check, which runs before approval and again inside apply.
4. `build_dynamic_config` then `validate_config`: the `gh-` prefix and a valid id suffix on every name, a router rule that is exactly `Host(`<valid hostname>`)`, every router pointing at an existing service and middleware, and every service having at least one server with a valid URL.

Conflict detection only knows other Gatehouse deployments in those two states. It does not read hand-made files in the dynamic directory, other Traefik providers, or the tunnel's hostnames. `gatehouse_ingress.cloudflare_tunnel.hostname_conflicts` exists for the last case but **nothing calls it**.

## Writing, reverting and removing

- `write_atomic` writes a temporary file in the same directory and `os.replace`s it onto the target, so Traefik never reads a half-written file. The result is mode `0600`, so the Traefik process must be able to read files owned by the API user (it is root in the shipped compose file).
- Each apply stores the same text in `RevisionStore` (`<data>/revisions/<deployment-id>/`): files named `<n>-<rev>.yml`, where `<rev>` is the first 12 hex characters of the SHA-256 of the text. Because the id is a content hash, saving text identical to an earlier revision reuses that revision instead of appending, so the history is a set of distinct configs, not a log. Going from config A to B and back to A leaves two revisions, and "roll back" from A then has nothing earlier to restore.
- Rollback restores the previous revision's text, or, for a first revision, deletes the file. Disable deletes the file. Both act only on that deployment's own file; other routes' files are not opened.
- The `gh-private-only` and `gh-auth` middlewares are defined, identically, in every file that uses them. Whether Traefik's file provider accepts the same middleware name in several files without complaint was not run against a Traefik. The file provider's documented behaviour is to keep the first definition and log a warning for later ones, which is harmless for identical definitions; treat that as expected, not verified.

## Verification status

| Claim | Evidence | Level |
|---|---|---|
| Generated YAML for private, public and public-with-auth routes has the shape above | Unit tests and the preview in the live UI on the production host | unit, live (generation only) |
| The generator refuses an invalid hostname (trailing newline, backtick injection), route id, access value, or backend URL (`tcp://`, credentials, path, no port) | Run directly, each case raised `ValueError` | integration (local) |
| A link-local, shorthand-IP (`2852039166`, `0xa9fea9fe`) or sensitive-port backend is blocked | The generator **builds** these; `detect_conflicts` flags them `unsafe_backend`, which fails the "no conflicts" check before approval and again inside apply | integration (local) |
| Apply writes only that deployment's file, disable removes only that file | Two routes on the production host, the other file byte-identical (sha256) | live |
| Rollback of a first revision removes only that route's file | Live on the production pod with another route active: its file stayed byte-identical | live |
| Rollback of a second revision restores revision 1 byte for byte | Local dev instance only; no production deployment has two revisions | integration (local) |
| Traefik loads the shipped static config and generated files | Traefik 3.8 run locally with networking off: private, public routes enabled, `public_auth` disabled without its users file | PASS (local) |
| Traefik serves a request through a generated file | Not run: no Traefik consumes the data volume on the production host | NOT VERIFIED |
| Cluster objects are built, applied, read back and deleted | Run from the Gatehouse pod against the real cluster API, on an entry point that does not exist; nothing left behind | PASS (live), nothing served |
| The cluster's Traefik serves a published route and enforces the sign-in | Not run | NOT VERIFIED |
| `private` blocks a non-tailnet client, allows a tailnet client | Not run | NOT VERIFIED |
| A certificate is issued for a generated route | Not run; see the open decision above | NOT VERIFIED |
| Shared middleware names across files are tolerated by Traefik | Not run | NOT VERIFIED |
