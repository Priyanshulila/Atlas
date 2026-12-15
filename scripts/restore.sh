#!/usr/bin/env bash
# Replace the current database with a backup and re-upload its objects.
# Usage: scripts/restore.sh <backup file> --yes
[ $# -ge 1 ] || { echo "Usage: $0 <backup file> --yes" >&2; exit 2; }
# Resolve the path before common.sh changes directory.
[ -f "$1" ] || { echo "ERROR: no such file: $1" >&2; exit 1; }
source_file="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
confirm="${2:-}"
source "$(dirname "$0")/common.sh"

[ "$confirm" = "--yes" ] || die "This replaces the current database. Run again with --yes to confirm."
require_docker
require_env

name="$(basename "$source_file")"
[ "$source_file" -ef "backups/$name" ] || cp "$source_file" "backups/$name"

docker compose build backend
trap 'docker compose up -d --wait' EXIT
docker compose stop frontend backend
run_tool restore "$name" --yes
