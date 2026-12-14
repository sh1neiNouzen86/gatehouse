# Publishing cases

One table decides every case: `plan_for` in `apps/api/app/plan.py`. Validation, preview, apply, the setup checks and the UI all read it. A refused case fails validation with the reason shown.

## What works

| Service | Access | Ingress | Result |
|---|---|---|---|
| HTTP or HTTPS | private | tailscale or direct | Route restricted to `GATEHOUSE_PRIVATE_ALLOW`; `A` record to `GATEHOUSE_PROXY_ADDRESS` |
| HTTP or HTTPS | public, public_auth | direct | Route on the public entry point; `A` record to this network's public address (proxied on Cloudflare) |
| HTTP or HTTPS | public, public_auth | tunnel | Route on the tunnel entry point; `CNAME` to the tunnel; the tunnel hostname is added by Gatehouse or by the owner |
| raw TCP | private | tailscale or direct | **Name only**: an `A` record to the node's tailnet address. No proxy is involved, so the tailnet's own rules decide who connects |
| raw TCP | public | direct | Needs `GATEHOUSE_TCP_ENTRYPOINT`. The proxy matches the TLS server name and passes the stream through; the service holds the certificate and clients must connect with TLS |

Refused: public over Tailscale; private over a tunnel; a password on raw TCP; raw TCP over a tunnel; anything public for a service classified `sensitive` (databases, SSH, RDP, admin panels). A sensitive or unknown service needs `reviewed: true` at approval.

## Private names and DNS zones

Discovery registers services as private; it does not publish names or routes. Create a deployment, validate it, approve it, then apply it. `GATEHOUSE_LIVE_DNS=1` enables record writes; private names also require `GATEHOUSE_PRIVATE_DNS=1` and, for HTTP, `GATEHOUSE_PROXY_ADDRESS` set to the proxy host's tailnet IPv4 address. These records are unproxied records at the configured DNS provider. Their names and tailnet addresses are visible in public DNS, while the address and the private route's allow list restrict access. Gatehouse does not configure Tailscale split DNS, MagicDNS aliases, CoreDNS zones, or wildcard records.

Use the provider's actual zone, for example `mashallow.cloud`, and a dotted subdomain such as `penpot.bourbon` to publish `penpot.bourbon.mashallow.cloud`. Registering `bourbon.mashallow.cloud` as a domain requires that to be a real zone at the provider. An existing `penpot.localhost` ingress does not create either DNS record; localhost names refer to the client's own machine.

`GATEHOUSE_MANAGE_CLOUDFLARE` controls zone settings and tunnel configuration, not ordinary DNS record writes. Public deployments still require explicit approval with `confirm_hostname`, and public direct DNS uses a global IPv4 address, never the private proxy address. Applying writes the Traefik route and asks its configured certificate resolver for TLS; an `ACTIVE` deployment confirms configuration/provider readback, not a successful certificate issuance or an external HTTPS request. Check the actual hostname from the intended client after applying.

If DNS fails after a write has been attempted, Gatehouse removes its route and attempts to remove the owned DNS record. If cleanup cannot reach the provider, the deployment reports that the record was left in place; disable or rollback retries cleanup. Records without Gatehouse's ownership marker are preserved.

## Two runtimes

`GATEHOUSE_PUBLISHER=auto` writes objects into Gatehouse's own namespace when it runs in Kubernetes, and a Traefik dynamic file otherwise. What was written is recorded per deployment, so it is removed the same way even if the setting changes.

- Cluster: Service, Endpoints, IngressRoute or IngressRouteTCP, and Middleware, ServersTransport and TLSOption as needed. Traefik 3 calls a source list `ipAllowList`; if the cluster refuses or drops it, `ipWhiteList` is applied instead and read back.
- File: needs Traefik 3.

## Per-publication options

| Option | Use |
|---|---|
| Host header | An app that rejects unknown host names: send it the name it accepts. The setup checks probe for one (`localhost:<port>`, `127.0.0.1:<port>`) and offer it. The app sees that name, so absolute links it builds will use it |
| Accept a certificate that does not verify | A backend with a self-signed certificate |
| Tunnel | Which tunnel a tunnel publication uses |

Options can change only before approval or after a route is down. Changing them returns a validated deployment to `DRAFT`.

## Setup checks

`GET /api/v1/deployments/{id}/readiness` lists what is ready, what is missing, and who does it: route, sign-in, whether the service answers, DNS connection, real DNS, where the name points, certificate, Cloudflare zone settings, router. It changes nothing. Gatehouse cannot see a router or a firewall, so those stay notes.

## Changes outside Gatehouse

Off unless both `GATEHOUSE_LIVE_DNS=1` and `GATEHOUSE_MANAGE_CLOUDFLARE=1`.

| Change | How it is confirmed | Limits |
|---|---|---|
| Zone settings: SSL `strict`, Authenticated Origin Pulls, Always HTTPS, minimum TLS 1.2 | Type the zone name. They affect **every** hostname in the zone | Only settings that fall short are changed; a stricter value is kept. Nothing restores the old values |
| Tunnel hostname | Part of applying an approved deployment with a chosen tunnel | Only remotely managed tunnels. A hostname the tunnel already routes elsewhere is refused. Rollback and disable remove only the rule Gatehouse added. Cloudflare replaces the whole configuration on each write, so it is read back and compared; a simultaneous edit in the dashboard can still be lost |
| Certificate token for the proxy | Type the zone name | Hands the proxy the DNS connection's own token. Cluster: a merge patch on the Secret in `GATEHOUSE_CERT_TOKEN_SECRET`, which Gatehouse may patch but not read. File: `<data>/cf-dns-token`, mode 0600. The proxy must be restarted once |

`GATEHOUSE_TUNNEL_ORIGIN` is this proxy as the tunnel's machine reaches it. An `http://` origin makes tunnel routes plain HTTP on the `web` entry point: Cloudflare ends TLS for the visitor.

## A proxy that demands a client certificate

If the proxy's default TLS option requires one (for example Cloudflare's origin pull certificate), tailnet browsers and tunnels cannot connect. `GATEHOUSE_PRIVATE_TLS_OPTION=own` gives private and tunnel routes a TLS option without that demand. Direct public routes always keep the proxy's default. It is off unless set, because it relaxes what the proxy requires for those routes.

## Verification status (2026-12-02)

| Claim | Evidence | Level |
|---|---|---|
| Every row and refusal above, tunnel add and removal, refusal to overwrite a tunnel rule, undo after a failed or unconfirmed tunnel write and after a DNS refusal, zone settings and token storage with typed confirmation | 37 checks through the API with a fake Cloudflare | integration (mock) |
| Traefik 3.8: allow list refuses and admits, password with the header removed, Host override, self-signed backend, TCP passthrough with the service's certificate, plain-HTTP tunnel route, own TLS option against a default that demands a client certificate, 421 for a mismatched server name and Host | Files written by applying through the API, served by a local Traefik | integration (local) |
| Traefik 2.10: `ipWhiteList` and Host override | Hand-written file, local | integration (local) |
| On a Traefik 2.10 cluster `ipAllowList` is rejected, `ipWhiteList` with a Host middleware applies, reads back and deletes | Production cluster, on an entry point that does not exist | live, nothing served |
| IngressRouteTCP, ServersTransport and TLSOption on a cluster | Not applied to any cluster | NOT VERIFIED |
| Any call to the real Cloudflare API (DNS, zone settings, tunnels) | Never made | NOT VERIFIED |
| A certificate issued for a published route; a route served to the internet | Not run | NOT VERIFIED |
