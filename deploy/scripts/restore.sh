#!/usr/bin/env bash
# Restore the Gatehouse data volume from a backup tarball made by backup.sh.
# Usage: deploy/scripts/restore.sh <backup-file> [--yes]
# Stops the stack, wipes the volume contents, extracts the tarball, then
# starts the stack again. Current data is destroyed: keep the tarball
# until you have verified the restore. Without --yes it asks for YES.
set -euo pipefail
if [ $# -lt 1 ]; then
  echo 'Usage: restore.sh <backup-file> [--yes]'
  exit 1
fi
BACKUP_FILE=$(realpath "$1")
if [ ! -f "$BACKUP_FILE" ]; then
  echo 'backup file not found:' $BACKUP_FILE
  exit 1
fi
if ! tar tzf "$BACKUP_FILE" >/dev/null 2>&1; then
  echo 'not a readable gzip tarball:' $BACKUP_FILE
  exit 1
fi
if [ "${2:-}" != --yes ]; then
  echo 'This wipes the current Gatehouse data and restores from' $BACKUP_FILE
  printf 'Type YES to continue: '
  read -r answer
  if [ "$answer" != YES ]; then
    echo 'Aborted, nothing changed.'
    exit 0
  fi
fi
SCRIPT_DIR=$(dirname "$0")
BACKUP_BASE=$(basename "$BACKUP_FILE")
BACKUP_DIR=$(dirname "$BACKUP_FILE")
VOLUME=gatehouse_gatehouse-data
cd "$SCRIPT_DIR/.."
if ! docker volume inspect "$VOLUME" >/dev/null 2>&1; then
  echo 'data volume not found: run docker compose up -d once first'
  exit 1
fi
echo 'Stopping Gatehouse stack...'
docker compose stop
trap 'docker compose up -d' EXIT
docker run --rm -v "$VOLUME:/data" -v "$BACKUP_DIR:/backup:ro" -e BACKUP_BASE alpine sh -c 'find /data -mindepth 1 -delete; tar xzf "/backup/$BACKUP_BASE" -C /data'
trap - EXIT
docker compose up -d
echo 'Restored from' $BACKUP_FILE
