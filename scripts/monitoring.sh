#!/usr/bin/env bash
# Start, stop or inspect monitoring (Prometheus, Alertmanager, Loki, Alloy, Grafana). Off by default.
# Read docs/MONITORING.md first. `reset` deletes the collected metrics and logs.
# Usage: scripts/monitoring.sh [start|stop|reset|logs|status]
source "$(dirname "$0")/common.sh"
require_docker
require_env
services=(prometheus alertmanager loki alloy grafana)

case "${1:-status}" in
  start)
    docker compose --profile monitoring up -d backend "${services[@]}" &&
      echo "Monitoring started. Grafana: http://127.0.0.1:3000 (user admin, password GRAFANA_ADMIN_PASSWORD in .env; port from GRAFANA_PORT)." ;;
  stop) docker compose --profile monitoring stop "${services[@]}" && echo "Monitoring stopped (data kept)." ;;
  reset)
    docker compose --profile monitoring rm -sf "${services[@]}"
    docker volume rm -f "${COMPOSE_PROJECT_NAME:-atlas}_prometheus-data" "${COMPOSE_PROJECT_NAME:-atlas}_loki-data" "${COMPOSE_PROJECT_NAME:-atlas}_alloy-data" "${COMPOSE_PROJECT_NAME:-atlas}_grafana-data" >/dev/null
    docker compose --profile monitoring up -d "${services[@]}" && echo "Monitoring recreated with empty data." ;;
  logs) docker compose --profile monitoring logs --tail 100 "${services[@]}" ;;
  status) docker compose --profile monitoring ps "${services[@]}" ;;
  *) die "Usage: $0 [start|stop|reset|logs|status]" ;;
esac
