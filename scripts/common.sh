# Shared helpers. Sourced by the other scripts.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Stop Git Bash on Windows from rewriting container paths.
export MSYS_NO_PATHCONV=1
# Created by us (not Docker) so it belongs to the current user on Linux.
mkdir -p backups

die() { echo "ERROR: $*" >&2; exit 1; }

require_docker() {
  command -v docker >/dev/null || die "Docker is not installed."
  docker info >/dev/null 2>&1 || die "Docker is not running."
}

require_env() { [ -f .env ] || die "No .env file. Run scripts/setup.sh first."; }

run_tool() {
  # On Linux, write backup files as the current user rather than the container user.
  if [ "$(uname -s)" = "Linux" ]; then
    docker compose run --rm -T --user "$(id -u):$(id -g)" tools "$@"
  else
    docker compose run --rm -T tools "$@"
  fi
}
