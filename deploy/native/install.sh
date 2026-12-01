#!/usr/bin/env bash
# Install Gatehouse natively (no containers) as a systemd USER service. One process: the API also serves the built web UI.
#
# Usage: deploy/native/install.sh [--bind ADDR] [--port N] [--proxy-address IP] [--no-build] [--dry-run]
#        deploy/native/install.sh --uninstall
#
# Changes only: the repo's .venv and apps/web/dist (build), ~/.local/share/gatehouse (data), ~/.config/gatehouse/gatehouse.env
# (tokens, mode 600, created only if missing, never printed) and ~/.config/systemd/user/gatehouse.service.
# Never binds 0.0.0.0, never enables real DNS (GATEHOUSE_LIVE_DNS=0), never downloads anything, needs no root.
# --uninstall removes the unit only; data and the env file are kept.
set -euo pipefail
REPO=$(cd "$(dirname "$0")/../.." && pwd)
BIND=127.0.0.1; PORT=8787; PROXY=''; BUILD=1; DRY=0; UNINSTALL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --bind) BIND=${2:?--bind needs an address}; shift 2;;
    --port) PORT=${2:?--port needs a number}; shift 2;;
    --proxy-address) PROXY=${2:?--proxy-address needs an address}; shift 2;;
    --no-build) BUILD=0; shift;;
    --dry-run) DRY=1; shift;;
    --uninstall) UNINSTALL=1; shift;;
    -h|--help) sed -n '2,11p' "$0"; exit 0;;
    *) echo "unknown option: $1" >&2; exit 2;;
  esac
done
if [ "$BIND" = 0.0.0.0 ] || [ "$BIND" = '::' ]; then echo 'refusing to bind all interfaces: use 127.0.0.1 or this host'"'"'s Tailscale IP' >&2; exit 1; fi
case "$PORT" in ''|*[!0-9]*) echo 'port must be a number' >&2; exit 1;; esac
DATA=${XDG_DATA_HOME:-$HOME/.local/share}/gatehouse
CONF=${XDG_CONFIG_HOME:-$HOME/.config}/gatehouse
ENVFILE=$CONF/gatehouse.env
UNIT_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
UNIT=$UNIT_DIR/gatehouse.service
run() { if [ "$DRY" = 1 ]; then echo "[dry-run] $*"; else "$@"; fi; }

if [ "$UNINSTALL" = 1 ]; then
  run systemctl --user disable --now gatehouse 2>/dev/null || true
  run rm -f "$UNIT"
  run systemctl --user daemon-reload
  echo "Removed the gatehouse user service. Data ($DATA) and $ENVFILE were kept."
  exit 0
fi

command -v uv >/dev/null || { echo 'uv is required (https://docs.astral.sh/uv/). Install it first; this script downloads nothing.' >&2; exit 1; }
cd "$REPO"
run uv sync --python 3.13 --no-dev
if [ "$BUILD" = 1 ] && [ ! -f apps/web/dist/index.html ]; then
  command -v npm >/dev/null || { echo 'apps/web/dist is missing and npm is not installed: build the UI elsewhere or install Node, or use --no-build' >&2; exit 1; }
  run npm --prefix apps/web ci
  run npm --prefix apps/web run build
fi
run mkdir -p "$DATA" "$CONF" "$UNIT_DIR"
if [ ! -f "$ENVFILE" ]; then
  if [ "$DRY" = 1 ]; then
    echo "[dry-run] would create $ENVFILE (mode 600) with random GATEHOUSE_API_TOKEN and GATEHOUSE_AGENT_TOKEN, GATEHOUSE_LIVE_DNS=0${PROXY:+, GATEHOUSE_PROXY_ADDRESS=$PROXY}"
  else
    ( umask 077
      {
        echo "GATEHOUSE_API_TOKEN=$(openssl rand -hex 24)"
        echo "GATEHOUSE_AGENT_TOKEN=$(openssl rand -hex 24)"
        echo 'GATEHOUSE_LIVE_DNS=0'
        [ -n "$PROXY" ] && echo "GATEHOUSE_PROXY_ADDRESS=$PROXY"
        true
      } > "$ENVFILE" )
    chmod 600 "$ENVFILE"
  fi
else
  echo "$ENVFILE already exists and is left untouched."
fi
PP="$REPO/apps/api:$REPO/packages/shared:$REPO/packages/proxy-engine:$REPO/packages/dns-providers:$REPO/packages/service-discovery:$REPO/packages/ingress:$REPO/packages/certificate-manager:$REPO/agents"
render() {
cat <<UNITEOF
[Unit]
Description=Gatehouse control plane (native, no containers)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DATA
Environment=GATEHOUSE_BIND_ADDRESS=$BIND GATEHOUSE_PORT=$PORT
Environment=GATEHOUSE_DATA_DIR=$DATA GATEHOUSE_WEB_DIR=$REPO/apps/web/dist
Environment=PYTHONPATH=$PP PYTHONDONTWRITEBYTECODE=1
EnvironmentFile=$ENVFILE
ExecStart=$REPO/.venv/bin/python -m uvicorn app.main:app --host \${GATEHOUSE_BIND_ADDRESS} --port \${GATEHOUSE_PORT}
Restart=on-failure
RestartSec=5
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=$DATA

[Install]
WantedBy=default.target
UNITEOF
}
if [ "$DRY" = 1 ]; then echo "[dry-run] would write $UNIT:"; render; exit 0; fi
render > "$UNIT"
systemctl --user daemon-reload
systemctl --user enable --now gatehouse
for _ in $(seq 1 20); do
  if curl -fsS "http://$BIND:$PORT/health" >/dev/null 2>&1; then
    echo "Gatehouse is up: http://$BIND:$PORT/  (sign in with the API token in $ENVFILE)"
    echo "To keep it running when you are logged out: loginctl enable-linger \$USER"
    exit 0
  fi
  sleep 1
done
echo "The service did not answer /health in 20 s. See: journalctl --user -u gatehouse -n 50" >&2
exit 1
