#!/usr/bin/env bash
# Resolve docker compose args for the application stack + selected storage provider.
# Source this file from start/stop scripts, or run: scripts/application-compose.sh files
set -euo pipefail

_APPLICATION_COMPOSE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# s3: external bucket, no storage profile. Bundled stores use Compose profiles
# in the root docker-compose.yaml (local-minio, local-rustfs, …).
STORAGE_PROVIDERS="s3 minio rustfs seaweedfs ceph"

# Endpoint the containers use for a bundled store (s3 keeps the user's S3_ENDPOINT).
storage_provider_endpoint() {
    case "$1" in
        minio|rustfs) printf '%s\n' "object-storage:9000" ;;
        seaweedfs)    printf '%s\n' "object-storage:8333" ;;
        ceph)         printf '%s\n' "object-storage:8080" ;;
        *)            return 1 ;;
    esac
}

storage_provider_valid() {
    case "$1" in
        s3|minio|rustfs|seaweedfs|ceph) return 0 ;;
        *) return 1 ;;
    esac
}

storage_provider_bundled() {
    [[ "$1" != "s3" ]]
}

storage_supports_sse() {
    case "$1" in
        s3|minio|rustfs) return 0 ;;
        *) return 1 ;;
    esac
}

storage_compose_profile() {
    case "$1" in
        minio)     printf '%s\n' "local-minio" ;;
        rustfs)    printf '%s\n' "local-rustfs" ;;
        seaweedfs) printf '%s\n' "local-seaweedfs" ;;
        ceph)      printf '%s\n' "local-ceph" ;;
        *)         return 1 ;;
    esac
}

# STORAGE_PROVIDER from the shell, then the root .env, then minio.
current_storage_provider() {
    local provider="${STORAGE_PROVIDER:-}"
    local env_file="${_APPLICATION_COMPOSE_ROOT}/.env"
    local line
    if [[ -z "$provider" && -f "$env_file" ]]; then
        while IFS= read -r line || [[ -n "$line" ]]; do
            case "$line" in
                STORAGE_PROVIDER=*) provider="${line#*=}" ;;
            esac
        done < "$env_file"
    fi
    printf '%s\n' "${provider:-minio}"
}

# Print compose args one per line, e.g.
#   -f docker-compose.yaml --profile local-minio
#   -f docker-compose.yaml --profile local-rustfs
application_compose_files() {
    local provider=${1:-}
    local profile

    [[ -n "$provider" ]] || provider="$(current_storage_provider)"
    storage_provider_valid "$provider" || {
        echo "Error: invalid STORAGE_PROVIDER='$provider' (expected: $STORAGE_PROVIDERS)" >&2
        return 1
    }
    printf '%s\n' "-f" "${_APPLICATION_COMPOSE_ROOT}/docker-compose.yaml"
    case "$provider" in
        s3) ;;
        *)
            profile="$(storage_compose_profile "$provider")"
            printf '%s\n' "--profile" "$profile"
            ;;
    esac
}

# Allow: ./scripts/application-compose.sh files [provider]
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    case "${1:-}" in
        files)
            application_compose_files "${2:-}"
            ;;
        *)
            echo "Usage: $0 files [STORAGE_PROVIDER]" >&2
            exit 1
            ;;
    esac
fi
