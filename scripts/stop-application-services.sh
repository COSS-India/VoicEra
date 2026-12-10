#!/usr/bin/env bash
# Stop the Voicera Docker stack started via start-application-services.sh.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# shellcheck source=application-compose.sh
source "$ROOT_DIR/scripts/application-compose.sh"

[[ -f docker-compose.yaml ]] || {
    echo "Error: docker-compose.yaml not found at repo root." >&2
    exit 1
}

# Shell override, then .env, then minio (matches the start script's default).
mapfile -t COMPOSE_FILES < <(application_compose_files "$(current_storage_provider)")
docker compose "${COMPOSE_FILES[@]}" down "$@"
