#!/usr/bin/env bash
# Start, stop or inspect the build worker. It is off by default because it uses the Docker
# socket, which is as powerful as root on this computer. Read docs/CICD.md before starting it.
# Usage: scripts/worker.sh [start|stop|logs|status]
source "$(dirname "$0")/common.sh"
require_docker
require_env

case "${1:-status}" in
  start) docker compose --profile ci up -d --build worker && echo "Build worker started." ;;
  stop) docker compose --profile ci stop worker && echo "Build worker stopped." ;;
  logs) docker compose --profile ci logs --tail 100 worker ;;
  status) docker compose --profile ci ps worker ;;
  *) die "Usage: $0 [start|stop|logs|status]" ;;
esac
