#!/usr/bin/env bash
# Start, stop or inspect the local Kubernetes cluster (K3s in one container). It is off by default.
# The cluster runs privileged: read docs/KUBERNETES.md first. Its data is lost on `reset`.
# Usage: scripts/k8s.sh [start|stop|reset|logs|status]
source "$(dirname "$0")/common.sh"
require_docker
require_env

case "${1:-status}" in
  start) docker compose --profile k8s up -d k3s && echo "Kubernetes cluster starting (ready in about 30 seconds)." ;;
  stop) docker compose --profile k8s stop k3s && echo "Kubernetes cluster stopped (its contents are kept until reset)." ;;
  reset)
    docker compose --profile k8s rm -sf k3s
    docker compose --profile k8s up -d k3s && echo "Kubernetes cluster recreated empty." ;;
  logs) docker compose --profile k8s logs --tail 100 k3s ;;
  status) docker compose --profile k8s ps k3s ;;
  *) die "Usage: $0 [start|stop|reset|logs|status]" ;;
esac
