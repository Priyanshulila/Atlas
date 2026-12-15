#!/usr/bin/env bash
# Run all tests in a separate, disposable Compose project. Your data is not touched.
source "$(dirname "$0")/common.sh"
require_docker
bash scripts/setup.sh --env-only

export COMPOSE_PROJECT_NAME=atlas-test
export MINIO_CONSOLE_PORT=0 # any free port, so a running ATLAS is not in the way
trap 'docker compose --profile test down --volumes --remove-orphans' EXIT

docker compose --profile test build backend-test frontend-test
docker compose --profile test run --rm -T frontend-test
docker compose --profile test run --rm -T backend-test
echo "All tests passed."
