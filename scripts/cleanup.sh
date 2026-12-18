#!/usr/bin/env bash
# Stop ATLAS. Data is kept unless --volumes --yes is given. Only ATLAS resources are touched.
# Usage: scripts/cleanup.sh [--volumes --yes] [--images]
source "$(dirname "$0")/common.sh"
volumes=false images=false yes=false
for arg in "$@"; do
  case "$arg" in
    --volumes) volumes=true ;;
    --images) images=true ;;
    --yes) yes=true ;;
    *) die "Unknown option: $arg" ;;
  esac
done
require_docker
require_env

if $volumes && ! $yes; then
  die "--volumes permanently deletes the database, Redis and MinIO data. Add --yes to confirm."
fi
args=(--profile tools --profile test --profile ci --profile cloud --profile k8s --profile monitoring down --remove-orphans)
if $volumes; then args+=(--volumes); fi
docker compose "${args[@]}"

if $images; then
  project="${COMPOSE_PROJECT_NAME:-atlas}"
  for suffix in backend worker frontend backend-test frontend-test; do
    image="${project}-${suffix}:local"
    if [ -n "$(docker image ls -q "$image")" ]; then docker image rm "$image" >/dev/null; fi
  done
fi
echo "Cleanup complete. Apps that ATLAS deployed (containers named atlas-app-*) keep running; stop them with docker stop."
