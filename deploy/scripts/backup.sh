#!/usr/bin/env bash
# Back up the Gatehouse data volume (SQLite db, secret.key, generated
# Traefik dynamic files, acme.json) to a timestamped tarball.
# Usage: deploy/scripts/backup.sh [backup-dir]
# Default backup dir is deploy/backups. Stops the stack first so the
# SQLite db and acme.json are not mid-write, then starts it again.
# Needs ../.env to exist (docker compose loads it) and the
# gatehouse-data volume to exist (created by the first docker compose up).
set -euo pipefail
SCRIPT_DIR=$(dirname "$0")
BACKUP_DIR=$(realpath -m "${1:-$SCRIPT_DIR/../backups}")
VOLUME=gatehouse_gatehouse-data
mkdir -p "$BACKUP_DIR"
if ! docker volume inspect "$VOLUME" >/dev/null 2>&1; then
  echo 'data volume not found: run docker compose up -d once first'
  exit 1
fi
FILE=gatehouse-backup-$(date +%Y%m%d-%H%M%S).tar.gz
cd "$SCRIPT_DIR/.."
echo 'Stopping Gatehouse stack for a consistent backup...'
docker compose stop
trap 'docker compose up -d' EXIT
docker run --rm -v "$VOLUME:/data:ro" -v "$BACKUP_DIR:/backup" alpine tar czf "/backup/$FILE" -C /data .
trap - EXIT
docker compose up -d
tar tzf "$BACKUP_DIR/$FILE" >/dev/null
echo 'Backup written and verified:' "$BACKUP_DIR/$FILE"
ls -l "$BACKUP_DIR/$FILE"
