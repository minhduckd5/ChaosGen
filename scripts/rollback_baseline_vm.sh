#!/usr/bin/env bash
set -euo pipefail

# --- START MODIFICATION ---
# Restore the pinned pre-baseline VM configuration and published endpoints.
ROOT=/opt/observability
BACKUP="$ROOT/backups/chaosgen-baseline-20260929"
test -s "$BACKUP/docker-compose.yml"
test -s "$BACKUP/collector.yaml"
test -s "$BACKUP/loki.yaml"
cp -p "$BACKUP/docker-compose.yml" "$ROOT/docker-compose.yml"
cp -p "$BACKUP/collector.yaml" "$ROOT/config/otel/collector.yaml"
cp -p "$BACKUP/loki.yaml" "$ROOT/config/loki/loki.yaml"
docker compose --project-directory "$ROOT" -f "$ROOT/docker-compose.yml" \
    up -d --no-deps --force-recreate prometheus loki otel-collector tempo
sudo -n systemctl disable --now chaosgen-baseline-ingress.service
sudo -n /usr/local/sbin/chaosgen-baseline-ingress-guard remove
printf 'VM observability configuration restored from %s\n' "$BACKUP"
# --- END MODIFICATION ---
