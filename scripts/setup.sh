#!/usr/bin/env bash
# Create .env (first run only), build the images and start ATLAS.
source "$(dirname "$0")/common.sh"
env_only="${1:-}"

new_secret() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }

[ "$env_only" = "--env-only" ] || require_docker

if [ -f .env ]; then
  echo ".env already exists; keeping it."
  # Settings added by newer versions of ATLAS are appended; existing values are never changed.
  [ -z "$(tail -c1 .env)" ] || echo >> .env
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in
      [A-Z_]*=*)
        key="${line%%=*}"
        if ! grep -q "^${key}=" .env; then
          case "$line" in *=__GENERATE__) line="${key}=$(new_secret)" ;; esac
          printf '%s\n' "$line" >> .env
          echo "Added missing setting: $key"
        fi ;;
    esac
  done < .env.example
else
  if [ "$env_only" != "--env-only" ]; then
    # A new password cannot open an existing database volume.
    project="${COMPOSE_PROJECT_NAME:-atlas}"
    [ -z "$(docker volume ls -q --filter "name=^${project}_postgres-data$")" ] ||
      die "Volume ${project}_postgres-data exists but .env is missing. Restore your .env, or delete the data with scripts/cleanup.sh --volumes --yes."
  fi
  umask 077
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in
      *=__GENERATE__) printf '%s=%s\n' "${line%%=*}" "$(new_secret)" ;;
      *) printf '%s\n' "$line" ;;
    esac
  done < .env.example > .env
  echo "Created .env with new random secrets."
fi
[ "$env_only" = "--env-only" ] && exit 0

docker compose build
docker compose up -d --wait
docker compose ps
echo
echo "ATLAS is running. Ports are set in .env (defaults: UI 8080, API docs 8000/docs, MinIO console 9001)."
