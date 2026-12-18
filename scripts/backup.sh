#!/usr/bin/env bash
# Back up PostgreSQL and MinIO into ./backups. The API is paused for a consistent copy.
source "$(dirname "$0")/common.sh"
require_docker
require_env

docker compose build backend
trap 'docker compose up -d --wait' EXIT
docker compose stop frontend backend
run_tool create
