# Architecture overview

Control plane (FastAPI + SQLite) holds nodes, services, domains, deployments and an audit log. Node agents report services read-only. The proxy engine turns approved deployments into Traefik dynamic config files; DNS adapters create records only when live DNS is explicitly enabled. The web app talks to the API contract in `docs/API.md`.
