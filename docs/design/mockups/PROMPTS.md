# Mockup prompts

The five screens were built in Penpot (file "Gatehouse mockups", in the owner's Penpot on the production host) and exported next to this file as `overview.png`, `service-catalog.png`, `publish-service.png`, `dns-providers.png` and `nodes-health.png`, each 1600 by 900. They use the running UI's own tokens: the graphite ramp, one amber lamp that marks public exposure and nothing else, Geist and Geist Mono, and lucide icons. All names, addresses and numbers in them are fictional sample data. Mockups are visual references only: they are not evidence that any feature works.

What the mockups show that the running UI does not have yet (they are intent, not the build):

- Service catalog: the All, Discovered and Published tabs, the machine and source filters, the per-row Publish, Manage and Review actions, and the discovery status panel. The running Services page has node, health and exposure filters and a register form.
- Publish: the step indicator, the access-policy cards and the TLS toggle. The running page is a plain form with Validate, Approve and Apply buttons; the typed-hostname gate for public choices is real and works as drawn.
- DNS: the provider cards, zone sync and the Validate credential step. The running page lists connections and domains and has add forms only. Validation exists in the API (`POST /api/v1/dns-connections/{id}/validate`, which refuses with `live_dns_disabled` while real DNS is off) but no button calls it.
- Nodes: the reachability column (a measured ping or probe) and the topology diagram. The running page lists nodes with their status as reported and probes nothing itself.

Direction for all five: dark-first professional infrastructure control plane, neutral dark slate surfaces, restrained accents, compact tables, strong hierarchy, desktop-first, 16:9, operational software and not a landing page.

## A. Overview (`overview.png`)
Design a high-fidelity desktop UI screenshot for a self-hosted infrastructure control panel named Gatehouse. Dark professional interface, 16:9 composition. Show a compact left navigation sidebar, top header, system health summary, published services count, private versus public route statistics, connected DNS providers, Tailscale node health, Traefik status, TLS certificate status, recent deployment activity, and pending changes. Include realistic infrastructure information architecture and clear status indicators. Sophisticated dark slate surfaces, restrained accent colors, crisp typography, precise alignment, information-dense but readable. This is an operational software dashboard, not a landing page.

## B. Service catalog (`service-catalog.png`)
Design a high-fidelity desktop UI screenshot for Gatehouse, a self-hosted reverse proxy and service orchestration application. Show a service inventory table with columns for service name, machine, discovery source, endpoint, health, exposure policy, and actions. Include filters for machine, health, and exposure. Show example services such as Jupyter, Vaultwarden, and development applications as fictional sample data. Include discovery status and a clear distinction between discovered and published services. Dark professional infrastructure dashboard, restrained accent colors, clean typography, readable compact rows, 16:9.

## C. Publish service and deployment preview (`publish-service.png`)
Design a high-fidelity deployment workflow screenshot for Gatehouse. Show a two-column desktop layout. Left column: selected service, backend machine, port, domain selector, subdomain input, ingress selector, access policy selection for Private Tailscale, Public Tunnel, or Direct Public, and TLS settings. Right column: a detailed deployment preview showing DNS changes, reverse proxy route, target endpoint, ingress path, certificate configuration, and security checks. Include a validation checklist, warning states, and an explicit Deploy button. Make the difference between preview and actual deployment visually unmistakable. Dark professional infrastructure UI, crisp hierarchy, 16:9.

## D. DNS provider connections (`dns-providers.png`)
Design a high-fidelity Gatehouse DNS integrations management screen. Show provider cards for Cloudflare, Porkbun, Namecheap, AWS Route 53, and DigitalOcean. Include connected and disconnected states, masked credential indicators, available domain zones, permission status, credential validation, and last synchronization timestamps. Show a safe add-provider workflow with an explicit credential validation step. Never display real credentials. Dark professional infrastructure management interface, clean card layouts, restrained colors, 16:9.

## E. Nodes and Tailscale health (`nodes-health.png`)
Design a high-fidelity Gatehouse infrastructure nodes screen. Show a machine inventory including Linux nodes, a Windows discovery-only host, Docker environments, and Tailscale devices. Display hostname, operating system, node agent status, Tailscale connectivity, last heartbeat, discovered service count, and reachability. Include a network topology panel connecting the Gatehouse control plane, nodes, private services, and public ingress. Clearly distinguish verified connectivity from unknown or unavailable states. Dark professional infrastructure management dashboard, compact data-rich design, 16:9.
