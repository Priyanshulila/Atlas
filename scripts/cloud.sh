#!/usr/bin/env bash
# Start, stop or inspect the local cloud emulators (Moto for AWS, fake-gcs-server for Google Cloud,
# Azurite for Azure Blob). They are off by default. Their data is kept in memory and is lost when
# they stop. Read docs/CLOUD.md first.
# Usage: scripts/cloud.sh [start|stop|reset|logs|status]
source "$(dirname "$0")/common.sh"
require_docker
require_env

case "${1:-status}" in
  start) docker compose --profile cloud up -d moto fake-gcs azurite && echo "Cloud emulators started." ;;
  stop) docker compose --profile cloud stop moto fake-gcs azurite && echo "Cloud emulators stopped." ;;
  reset)
    docker compose --profile cloud rm -sf moto fake-gcs azurite
    docker compose --profile cloud up -d moto fake-gcs azurite && echo "Cloud emulators restarted with empty data." ;;
  logs) docker compose --profile cloud logs --tail 100 moto fake-gcs azurite ;;
  status) docker compose --profile cloud ps moto fake-gcs azurite ;;
  *) die "Usage: $0 [start|stop|reset|logs|status]" ;;
esac
