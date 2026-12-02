# Native install (no containers)

One process: the API also serves the built web UI. Needs `uv` (Python 3.13 is fetched by uv) and, only if `apps/web/dist` does not exist yet, Node and npm.

## Linux (systemd user service)

    deploy/native/install.sh --dry-run      # show what it would do and the unit it would write
    deploy/native/install.sh                # install and start, bound to 127.0.0.1:8787
    deploy/native/install.sh --bind <tailscale-ip> --proxy-address <tailscale-ip>   # reachable on the tailnet
    deploy/native/install.sh --uninstall    # removes the unit; data and the env file are kept

It writes only `~/.local/share/gatehouse` (data), `~/.config/gatehouse/gatehouse.env` (tokens, mode 600, created once, never printed) and `~/.config/systemd/user/gatehouse.service`. It never binds `0.0.0.0` and never enables real DNS. Open the URL it prints and sign in with `GATEHOUSE_API_TOKEN` from the env file (the browser keeps it for that tab only). Run `loginctl enable-linger $USER` to keep it running when logged out.

Verified on the development machine: dry run, install, health and auth checks (401 without the token), sandboxed start, uninstall twice, clean removal. Not verified: upgrades, reboot persistence, `--bind` to a Tailscale address.

## Windows (service)

`deploy/windows/install-gatehouse.ps1` from an elevated PowerShell, see `deploy/windows/README.md`. Not run on Windows yet.

## Traefik without Docker

`traefik.yml.in` is the same static configuration as the Compose stack with paths under `@DATA@`. Install a Traefik binary yourself (nothing here downloads one), render the file as described in its header, and run `traefik --configFile=traefik.yml` with `CF_DNS_API_TOKEN` set if you publish private hostnames. Ports 80/443 need privileges or a capability; the file header explains the unprivileged alternative. Set `GATEHOUSE_TRAEFIK_ACCESS_LOG` in the env file to `<data>/traefik/access.log` to feed per-service traffic into the Monitor page. Never run or tested here: no Traefik binary on the development machine.

## Monitoring without Docker

The built-in Monitor page needs nothing extra. For Prometheus and Grafana, install them from your distribution and reuse `deploy/monitoring/prometheus.yml` with the target changed to `127.0.0.1:8787` and the token file path set; Grafana reads `deploy/monitoring/grafana/provisioning` and `dashboards`. Not run.
