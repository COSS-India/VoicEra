#!/usr/bin/env bash
# Start the Voicera Docker stack (FerretDB + API on :8000).
# Ensures a root .env with required secrets, selects STORAGE_PROVIDER, then
# runs docker compose with the matching object storage (local-minio profile,
# a Compose profile in docker-compose.yaml, or none for an external S3 bucket).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# shellcheck source=application-compose.sh
source "$ROOT_DIR/scripts/application-compose.sh"

ENV_FILE=".env"

fail() {
    echo "Error: $*" >&2
    exit 1
}

generate_secret() {
    if command -v python3 >/dev/null 2>&1 && python3 -c 'import secrets; print(secrets.token_urlsafe(32))'; then
        return
    fi

    if command -v openssl >/dev/null 2>&1 && openssl rand -base64 32 | tr -d '=\n+/'; then
        return
    fi

    fail "Could not generate a secret. Install python3 or openssl, or set secrets manually in .env."
}

dotenv_value() {
    local key=$1
    local line

    [[ -f "$ENV_FILE" ]] || return 1

    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in
            "$key"=*)
                printf '%s\n' "${line#*=}"
                return 0
                ;;
        esac
    done < "$ENV_FILE"

    return 1
}

set_dotenv_value() {
    local key=$1
    local value=$2
    local tmp_file="${ENV_FILE}.tmp.$$"
    local line
    local updated=false

    if [[ -f "$ENV_FILE" ]]; then
        while IFS= read -r line || [[ -n "$line" ]]; do
            case "$line" in
                "$key"=*)
                    printf '%s=%s\n' "$key" "$value"
                    updated=true
                    ;;
                *)
                    printf '%s\n' "$line"
                    ;;
            esac
        done < "$ENV_FILE" > "$tmp_file"

        if [[ "$updated" != "true" ]]; then
            printf '%s=%s\n' "$key" "$value" >> "$tmp_file"
        fi

        mv "$tmp_file" "$ENV_FILE"
    else
        printf '%s=%s\n' "$key" "$value" > "$ENV_FILE"
    fi
}

[[ -f docker-compose.yaml ]] || fail "docker-compose.yaml not found at repo root. Re-run from the Voicera checkout."

if [[ ! -f "$ENV_FILE" ]]; then
    if [[ -f .env.example ]]; then
        cp .env.example "$ENV_FILE"
        echo "Created $ENV_FILE from .env.example."
    else
        touch "$ENV_FILE"
        echo "Created empty $ENV_FILE."
    fi
fi

# --- Application secrets ---------------------------------------------------
# Only a blank value is generated, so an existing install keeps its secrets.
# Each value is captured in a variable first: with `set -e`, a failed
# generator then stops the script instead of writing a blank value.

if [[ -z "$(dotenv_value SECRET_KEY || true)" ]]; then
    new_value="$(generate_secret)"
    set_dotenv_value SECRET_KEY "$new_value"
    echo "Created SECRET_KEY in $ENV_FILE."
else
    echo "SECRET_KEY is already set in $ENV_FILE."
fi

if [[ -z "$(dotenv_value INTERNAL_API_KEY || true)" ]]; then
    new_value="$(generate_secret)"
    set_dotenv_value INTERNAL_API_KEY "$new_value"
    echo "Created INTERNAL_API_KEY in $ENV_FILE."
else
    echo "INTERNAL_API_KEY is already set in $ENV_FILE."
fi

generate_fernet_key() {
    if command -v python3 >/dev/null 2>&1 && python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'; then
        return
    fi
    fail "Could not generate PROVIDER_AUTH_ENCRYPTION_KEY. Install python3 + cryptography, or set it manually in .env (Fernet.generate_key())."
}

if [[ -z "$(dotenv_value PROVIDER_AUTH_ENCRYPTION_KEY || true)" ]]; then
    new_value="$(generate_fernet_key)"
    set_dotenv_value PROVIDER_AUTH_ENCRYPTION_KEY "$new_value"
    echo "Created PROVIDER_AUTH_ENCRYPTION_KEY in $ENV_FILE."
else
    echo "PROVIDER_AUTH_ENCRYPTION_KEY is already set in $ENV_FILE."
fi

# VoicEra Secure: AES-256 contact-vault key and a separate blind-index key.
generate_aes_key() {
    if command -v python3 >/dev/null 2>&1 && python3 -c 'import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'; then
        return
    fi
    if command -v openssl >/dev/null 2>&1 && openssl rand -base64 32 | tr '+/' '-_'; then
        return
    fi
    fail "Could not generate a vault key. Install python3 or openssl, or set SECURE_VAULT_KEYS manually in .env."
}

existing_vault_keys="$(dotenv_value SECURE_VAULT_KEYS || true)"
if [[ -z "$existing_vault_keys" || "$existing_vault_keys" == *REPLACE_WITH* ]]; then
    set_dotenv_value SECURE_VAULT_KEYS "v1:$(generate_aes_key)"
    set_dotenv_value SECURE_VAULT_ACTIVE_KEY_VERSION "v1"
    echo "Created SECURE_VAULT_KEYS in $ENV_FILE."
else
    echo "SECURE_VAULT_KEYS is already set in $ENV_FILE."
fi

existing_index_key="$(dotenv_value SECURE_VAULT_INDEX_KEY || true)"
if [[ -z "$existing_index_key" || "$existing_index_key" == *REPLACE_WITH* ]]; then
    set_dotenv_value SECURE_VAULT_INDEX_KEY "$(generate_aes_key)"
    echo "Created SECURE_VAULT_INDEX_KEY in $ENV_FILE."
else
    echo "SECURE_VAULT_INDEX_KEY is already set in $ENV_FILE."
fi

# --- Infrastructure passwords (FerretDB/Postgres, object storage, Redis) ---
# Same rule: only a blank value is generated. Alphanumeric only, because these
# are interpolated into connection URLs and redis-server's command line.
generate_password() {
    if command -v python3 >/dev/null 2>&1 && python3 -c 'import secrets, string; a = string.ascii_letters + string.digits; print("".join(secrets.choice(a) for _ in range(32)))'; then
        return
    fi

    if command -v openssl >/dev/null 2>&1 && openssl rand -hex 16; then
        return
    fi

    fail "Could not generate a password. Install python3 or openssl, or set passwords manually in .env."
}

# Compose resolves the project name from the shell first, then from .env, then
# from the folder name, and normalises it. Mirror that, so the volume check
# below looks at the volume Compose will actually mount.
compose_project_name() {
    local name="${COMPOSE_PROJECT_NAME:-}"
    [[ -n "$name" ]] || name="$(dotenv_value COMPOSE_PROJECT_NAME || true)"
    [[ -n "$name" ]] || name="$(basename "$ROOT_DIR")"
    printf '%s\n' "$name" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-'
}

# Postgres applies its password only when its data volume is first created,
# and object-store data is tied to the root credentials it was set up with. A
# new password against an existing volume would lock the stack out of its own
# data, so refuse to generate one when the volume exists. If Docker is
# installed but not answering, the volume cannot be checked, so refuse too --
# otherwise the password written now would be "already set" on the next run
# and the check would never happen.
refuse_if_volume_exists() {
    local key=$1
    local volume=$2
    local project

    command -v docker >/dev/null 2>&1 || return 0   # no Docker: no volumes yet

    docker info >/dev/null 2>&1 || fail "$key is blank in $ENV_FILE, but Docker is not responding, so the script cannot check for an existing '$volume' volume. Start Docker (or fix access to its socket) and re-run, or set $key in $ENV_FILE yourself."

    project="$(compose_project_name)"
    if [[ -n "$(docker volume ls -q \
            --filter "label=com.docker.compose.project=$project" \
            --filter "label=com.docker.compose.volume=$volume")" ]] \
        || docker volume inspect "${project}_${volume}" >/dev/null 2>&1; then
        fail "$key is blank in $ENV_FILE, but volume '${project}_${volume}' already exists and keeps the password it was created with. Put that password in $ENV_FILE (the old default was $3), or remove the volume if its data is disposable."
    fi
}

if [[ -z "$(dotenv_value MONGODB_PASSWORD || true)" ]]; then
    refuse_if_volume_exists MONGODB_PASSWORD voicera_oss_ferretdb_postgres_data admin123
    new_value="$(generate_password)"
    set_dotenv_value MONGODB_PASSWORD "$new_value"
    echo "Created MONGODB_PASSWORD in $ENV_FILE."
else
    echo "MONGODB_PASSWORD is already set in $ENV_FILE."
fi

# --- Object storage -----------------------------------------------------------
# Prefer an explicit shell override (STORAGE_PROVIDER=rustfs make …), then .env.
# Interactive shells prompt once when unset; non-interactive defaults to minio.
resolve_storage_provider() {
    local from_env from_shell

    from_shell="${STORAGE_PROVIDER:-}"
    if [[ -n "$from_shell" ]]; then
        printf '%s\n' "$from_shell"
        return 0
    fi

    from_env="$(dotenv_value STORAGE_PROVIDER || true)"
    if [[ -n "$from_env" ]]; then
        printf '%s\n' "$from_env"
        return 0
    fi

    if [[ ! -t 0 ]]; then
        printf '%s\n' "minio"
        return 0
    fi

    echo "" >&2
    echo "Select object storage provider:" >&2
    echo "  1) minio      (default — bundled, local development)" >&2
    echo "  2) rustfs" >&2
    echo "  3) seaweedfs" >&2
    echo "  4) ceph       (demo image; linux/amd64; memory-heavy)" >&2
    echo "  5) s3         (external bucket, e.g. AWS S3 in production)" >&2
    echo "     For s3, set in .env before continuing: S3_BUCKET, TTS_PREVIEW_BUCKET," >&2
    echo "     S3_REGION, S3_ENDPOINT (empty for AWS), S3_ACCESS_KEY, S3_SECRET_KEY, S3_SECURE=true." >&2
    read -r -p "Provider [minio]: " answer
    case "${answer,,}" in
        ""|1|minio) printf '%s\n' "minio" ;;
        2|rustfs) printf '%s\n' "rustfs" ;;
        3|seaweedfs) printf '%s\n' "seaweedfs" ;;
        4|ceph) printf '%s\n' "ceph" ;;
        5|s3) printf '%s\n' "s3" ;;
        *)
            fail "Unknown storage provider '$answer' (expected: $STORAGE_PROVIDERS)"
            ;;
    esac
}

unset_dotenv_value() {
    local key=$1
    local tmp_file="${ENV_FILE}.tmp.$$"
    local line

    [[ -f "$ENV_FILE" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        case "$line" in
            "$key"=*) ;;
            *) printf '%s\n' "$line" ;;
        esac
    done < "$ENV_FILE" > "$tmp_file"
    mv "$tmp_file" "$ENV_FILE"
}

# First non-empty value among the given keys.
first_dotenv_value() {
    local key value
    for key in "$@"; do
        value="$(dotenv_value "$key" || true)"
        if [[ -n "$value" ]]; then
            printf '%s\n' "$value"
            return 0
        fi
    done
    return 1
}

storage_volume() {
    case "$1" in
        minio) printf '%s\n' "voicera_oss_minio_data" ;;
        rustfs) printf '%s\n' "voicera_oss_rustfs_data" ;;
        seaweedfs) printf '%s\n' "voicera_oss_seaweedfs_data" ;;
        ceph) printf '%s\n' "voicera_oss_ceph_data" ;;
    esac
}

# True only when Docker answers and the provider's data volume exists.
storage_volume_exists() {
    local volume project
    volume="$(storage_volume "$1")"
    [[ -n "$volume" ]] || return 1
    command -v docker >/dev/null 2>&1 || return 1
    docker info >/dev/null 2>&1 || return 1
    project="$(compose_project_name)"
    [[ -n "$(docker volume ls -q \
            --filter "label=com.docker.compose.project=$project" \
            --filter "label=com.docker.compose.volume=$volume")" ]] \
        || docker volume inspect "${project}_${volume}" >/dev/null 2>&1
}

storage_provider="$(resolve_storage_provider)"
storage_provider_valid "$storage_provider" \
    || fail "Invalid STORAGE_PROVIDER='$storage_provider' (expected: $STORAGE_PROVIDERS)"
set_dotenv_value STORAGE_PROVIDER "$storage_provider"
echo "STORAGE_PROVIDER=$storage_provider"

# S3_* is canonical. Earlier versions of this script wrote OBJECT_STORAGE_*;
# carry those values over once, then drop them. MINIO_* stays readable as a
# fallback (the apps and Compose read S3_* first, then MINIO_*).
for suffix in ENDPOINT ACCESS_KEY SECRET_KEY BUCKET SECURE ENCRYPTION API_PORT CONSOLE_PORT; do
    old_value="$(dotenv_value "OBJECT_STORAGE_$suffix" || true)"
    if [[ -n "$old_value" && -z "$(dotenv_value "S3_$suffix" || true)" ]]; then
        set_dotenv_value "S3_$suffix" "$old_value"
    fi
    unset_dotenv_value "OBJECT_STORAGE_$suffix"
done

if storage_provider_bundled "$storage_provider"; then
    storage_endpoint="$(storage_provider_endpoint "$storage_provider")"
    set_dotenv_value S3_ENDPOINT "$storage_endpoint"
    echo "S3_ENDPOINT=$storage_endpoint"

    storage_secret="$(first_dotenv_value S3_SECRET_KEY MINIO_SECRET_KEY MINIO_ROOT_PASSWORD || true)"
    if [[ -z "$storage_secret" ]]; then
        refuse_if_volume_exists S3_SECRET_KEY "$(storage_volume "$storage_provider")" minioadmin123
        storage_secret="$(generate_password)"
        echo "Created S3_SECRET_KEY in $ENV_FILE."
    else
        echo "S3_SECRET_KEY is already set in $ENV_FILE."
    fi
    set_dotenv_value S3_SECRET_KEY "$storage_secret"

    storage_access="$(first_dotenv_value S3_ACCESS_KEY MINIO_ACCESS_KEY MINIO_ROOT_USER || true)"
    set_dotenv_value S3_ACCESS_KEY "${storage_access:-minioadmin}"

    # New installs use the dev bucket. An existing local store keeps the bucket
    # its data is in (the old default was voicera-calls).
    storage_bucket="$(first_dotenv_value S3_BUCKET MINIO_BUCKET || true)"
    if [[ -z "$storage_bucket" ]]; then
        if storage_volume_exists "$storage_provider"; then
            storage_bucket="voicera-calls"
        else
            storage_bucket="voicera-local-dev"
        fi
    fi
    set_dotenv_value S3_BUCKET "$storage_bucket"

    # Bundled stores speak plain HTTP on the Compose network.
    set_dotenv_value S3_SECURE "false"
else
    echo "" >&2
    echo "STORAGE_PROVIDER=s3 — set these in .env (then re-run if you still need to edit):" >&2
    echo "  S3_BUCKET=...              # required; unique production bucket" >&2
    echo "  TTS_PREVIEW_BUCKET=...     # separate bucket for voice-preview cache (7-day expiry)" >&2
    echo "  S3_REGION=...              # bucket region (e.g. us-east-1)" >&2
    echo "  S3_ENDPOINT=               # empty for AWS; host:port or URL for other S3 APIs" >&2
    echo "  S3_ACCESS_KEY=...          # or leave ACCESS_KEY and SECRET_KEY empty for an IAM role" >&2
    echo "  S3_SECRET_KEY=..." >&2
    echo "  S3_SECURE=true" >&2
    echo "Then verify with: make s3-setup-bucket" >&2
    echo "" >&2

    storage_bucket="$(first_dotenv_value S3_BUCKET MINIO_BUCKET || true)"
    if [[ -z "$storage_bucket" ]]; then
        [[ -t 0 ]] || fail "STORAGE_PROVIDER=s3 needs S3_BUCKET in $ENV_FILE (your production bucket)."
        read -r -p "S3 bucket name: " storage_bucket
        [[ -n "$storage_bucket" ]] || fail "S3_BUCKET is required for STORAGE_PROVIDER=s3."
    fi
    if [[ "$storage_bucket" == "voicera-local-dev" ]]; then
        fail "STORAGE_PROVIDER=s3 rejects S3_BUCKET=voicera-local-dev (local default). Set S3_BUCKET to a unique production bucket in $ENV_FILE."
    fi
    set_dotenv_value S3_BUCKET "$storage_bucket"

    tts_preview_bucket="$(dotenv_value TTS_PREVIEW_BUCKET || true)"
    if [[ -z "$tts_preview_bucket" ]]; then
        [[ -t 0 ]] || fail "STORAGE_PROVIDER=s3 needs TTS_PREVIEW_BUCKET in $ENV_FILE (a bucket separate from S3_BUCKET)."
        read -r -p "TTS preview bucket name: " tts_preview_bucket
        [[ -n "$tts_preview_bucket" ]] || fail "TTS_PREVIEW_BUCKET is required for STORAGE_PROVIDER=s3."
    fi
    if [[ "$tts_preview_bucket" == "$storage_bucket" ]]; then
        fail "TTS_PREVIEW_BUCKET must differ from S3_BUCKET (preview expiry would delete call artifacts)."
    fi
    set_dotenv_value TTS_PREVIEW_BUCKET "$tts_preview_bucket"

    storage_region="$(first_dotenv_value S3_REGION AWS_REGION AWS_DEFAULT_REGION || true)"
    if [[ -z "$storage_region" ]]; then
        [[ -t 0 ]] || fail "STORAGE_PROVIDER=s3 needs S3_REGION in $ENV_FILE (e.g. us-east-1)."
        read -r -p "S3 region (e.g. us-east-1): " storage_region
        [[ -n "$storage_region" ]] || fail "S3_REGION is required for STORAGE_PROVIDER=s3."
    fi
    set_dotenv_value S3_REGION "$storage_region"

    # A bundled-store endpoint left over from a local provider would send
    # traffic to a container that is not running. Blank means AWS S3.
    for key in S3_ENDPOINT MINIO_ENDPOINT; do
        case "$(dotenv_value "$key" || true)" in
            object-storage:*|minio:*)
                set_dotenv_value "$key" ""
                echo "Cleared $key (it pointed at a bundled store); blank means AWS S3."
                ;;
        esac
    done

    storage_secure="$(first_dotenv_value S3_SECURE MINIO_SECURE || true)"
    storage_endpoint_now="$(first_dotenv_value S3_ENDPOINT MINIO_ENDPOINT || true)"
    if [[ -z "$storage_secure" ]]; then
        set_dotenv_value S3_SECURE "true"
    elif [[ -z "$storage_endpoint_now" ]]; then
        case "${storage_secure,,}" in
            false|0|no|off)
                set_dotenv_value S3_SECURE "true"
                echo "Set S3_SECURE=true (AWS endpoint with S3_SECURE=false is invalid for STORAGE_PROVIDER=s3)."
                ;;
        esac
    fi

    storage_access="$(first_dotenv_value S3_ACCESS_KEY MINIO_ACCESS_KEY || true)"
    storage_secret="$(first_dotenv_value S3_SECRET_KEY MINIO_SECRET_KEY || true)"
    if [[ "$storage_access" == "minioadmin" ]]; then
        fail "STORAGE_PROVIDER=s3 rejects S3_ACCESS_KEY=minioadmin (local MinIO default). Set real S3 credentials in $ENV_FILE, or clear both S3_ACCESS_KEY and S3_SECRET_KEY to use the AWS credential chain (IAM role)."
    fi
    if [[ -n "$storage_access" && -z "$storage_secret" ]]; then
        fail "STORAGE_PROVIDER=s3: S3_ACCESS_KEY is set but S3_SECRET_KEY is empty. Set both, or clear both for the AWS credential chain (IAM role)."
    fi
    if [[ -z "$storage_access" && -n "$storage_secret" ]]; then
        fail "STORAGE_PROVIDER=s3: S3_SECRET_KEY is set but S3_ACCESS_KEY is empty. Set both, or clear both for the AWS credential chain (IAM role)."
    fi
    if [[ -z "$storage_access" && -z "$storage_secret" ]]; then
        echo "Using default AWS credential chain (IAM role / AWS_* / shared config)."
    fi
    echo "Using external S3 bucket '$storage_bucket' (region=$storage_region, preview=$tts_preview_bucket). Check it with: make s3-setup-bucket"
fi
echo "S3_BUCKET=$storage_bucket"

encryption="$(first_dotenv_value S3_ENCRYPTION MINIO_ENCRYPTION || true)"
encryption="${encryption:-none}"
encryption="${encryption,,}"
if [[ "$encryption" == "sse-s3" ]] && ! storage_supports_sse "$storage_provider"; then
    fail "S3_ENCRYPTION=sse-s3 is not supported for STORAGE_PROVIDER=$storage_provider (use s3, minio or rustfs, or set S3_ENCRYPTION=none)."
fi
set_dotenv_value S3_ENCRYPTION "$encryption"

# Redis keeps no credentials on disk, so a new password needs no volume check.
redis_password="$(dotenv_value REDIS_PASSWORD || true)"
if [[ -z "$redis_password" ]]; then
    redis_password="$(generate_password)"
    set_dotenv_value REDIS_PASSWORD "$redis_password"
    echo "Created REDIS_PASSWORD in $ENV_FILE."
else
    echo "REDIS_PASSWORD is already set in $ENV_FILE."
fi
# Compose rebuilds REDIS_URL for the containers; this is the host-side value
# used when running the apps from source.
if [[ -z "$(dotenv_value REDIS_URL || true)" ]]; then
    set_dotenv_value REDIS_URL "redis://:${redis_password}@localhost:6379"
    echo "Set REDIS_URL from REDIS_PASSWORD."
fi

# --- Warn about publicly known values ----------------------------------------
# Installs created before .env.example was blanked still carry the template's
# fixed secrets, and older defaults for the passwords. Values already set are
# never changed by this script, so say so loudly. The old secrets are compared
# by SHA-256 so they are not written into this file again.
sha256_of() {
    if command -v python3 >/dev/null 2>&1; then
        python3 -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'
    elif command -v sha256sum >/dev/null 2>&1; then
        sha256sum | cut -d' ' -f1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 | cut -d' ' -f1
    fi
}

public_values=()
for key in SECRET_KEY INTERNAL_API_KEY PROVIDER_AUTH_ENCRYPTION_KEY; do
    value="$(dotenv_value "$key" || true)"
    [[ -n "$value" ]] || continue
    case "$(printf '%s' "$value" | sha256_of)" in
        5c9ef729ebf62d5baf2c389ac646c0f9aa1ba15398dd1f21a21ff8013a36d608 | \
        ea48197c693ea1ce998631151543a661b021321145ca4a943701c34a4a80d313 | \
        5f209954d0274329add07ea8e8f7feefdf8894e34f25bc355f6385e591e9cca3)
            public_values+=("$key")
            ;;
    esac
done
[[ "$(dotenv_value MONGODB_PASSWORD || true)" == "admin123" ]] && public_values+=(MONGODB_PASSWORD)
[[ "$(dotenv_value MINIO_ROOT_PASSWORD || true)" == "minioadmin123" ]] && public_values+=(MINIO_ROOT_PASSWORD)
[[ "$(dotenv_value MINIO_SECRET_KEY || true)" == "minioadmin123" ]] && public_values+=(MINIO_SECRET_KEY)
[[ "$(dotenv_value S3_SECRET_KEY || true)" == "minioadmin123" ]] && public_values+=(S3_SECRET_KEY)
[[ "$(dotenv_value REDIS_PASSWORD || true)" == "redissecret" ]] && public_values+=(REDIS_PASSWORD)

if (( ${#public_values[@]} > 0 )); then
    {
        echo ""
        echo "WARNING: $ENV_FILE uses publicly known values for: ${public_values[*]}"
        echo "  These came from an older .env.example and are visible to anyone on GitHub."
        echo "  This script never changes values that are already set. Rotate them before"
        echo "  exposing this stack -- see docs/developer/reference/environment-variables.md"
        echo "  (\"Installs created before the secrets were blanked\")."
        echo ""
    } >&2
fi

mapfile -t COMPOSE_FILES < <(application_compose_files "$storage_provider")

echo ""
echo "This will run:"
echo "  docker compose ${COMPOSE_FILES[*]} up --build -d"
echo ""
api_port="$(dotenv_value API_HOST_PORT || true)"
api_port="${api_port:-8000}"
ferret_port="$(dotenv_value FERRETDB_HOST_PORT || true)"
ferret_port="${ferret_port:-27018}"
storage_api_port="$(first_dotenv_value S3_API_PORT MINIO_API_PORT || true)"
storage_api_port="${storage_api_port:-9000}"
storage_console_port="$(first_dotenv_value S3_CONSOLE_PORT MINIO_CONSOLE_PORT || true)"
storage_console_port="${storage_console_port:-9001}"
runtime_port="$(dotenv_value RUNTIME_HOST_PORT || true)"
runtime_port="${runtime_port:-7860}"
frontend_port="$(dotenv_value FRONTEND_HOST_PORT || true)"
frontend_port="${frontend_port:-3000}"

echo "  Frontend:         http://localhost:${frontend_port}"
echo "  API:              http://localhost:${api_port}"
echo "  OpenAPI docs:     http://localhost:${api_port}/docs"
echo "  Runtime:          http://localhost:${runtime_port}"
echo "  FerretDB:         localhost:${ferret_port}"
if storage_provider_bundled "$storage_provider"; then
    echo "  Object storage:   $storage_provider  (S3 http://localhost:${storage_api_port}, bucket ${storage_bucket})"
else
    storage_endpoint="$(first_dotenv_value S3_ENDPOINT MINIO_ENDPOINT || true)"
    echo "  Object storage:   s3  (bucket ${storage_bucket} at ${storage_endpoint:-AWS S3})"
fi
if [[ "$storage_provider" == "minio" || "$storage_provider" == "rustfs" ]]; then
    echo "  Storage console:  http://localhost:${storage_console_port}"
fi
if [[ "$storage_provider" == "ceph" ]]; then
    echo "  Note: Ceph demo requires linux/amd64 and is memory-heavy (dev only)."
fi
echo ""

if [[ ! -t 0 ]]; then
    echo "Non-interactive shell detected; starting without prompt."
else
    read -r -p "Start Voicera now? [Y/n]: " answer
    case "$answer" in
        [Nn]*)
            echo "Voicera was not started."
            exit 0
            ;;
    esac
fi

# Detached by default so the script returns after containers are up.
# Pass extra compose args after -- if needed, e.g. ./scripts/start-application-services.sh -- --no-build
docker compose "${COMPOSE_FILES[@]}" up --build -d "$@"

echo ""
echo "Voicera is starting in the background."
echo "  Status:  docker compose ${COMPOSE_FILES[*]} ps"
echo "  Logs:    docker compose ${COMPOSE_FILES[*]} logs -f api runtime frontend"
echo "  Stop:    ./scripts/stop-application-services.sh"
