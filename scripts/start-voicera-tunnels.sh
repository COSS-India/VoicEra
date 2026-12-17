#!/usr/bin/env bash
# Public URLs via cloudflared quick tunnels (no root, no ngrok account):
#   :7860 runtime → VOICE_SERVER_BASE_URL
#   :3000 frontend → FRONTEND_URL
# Optional: --ngrok for frontend instead of second cloudflared (needs authtoken).
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/.env"
BIN="${HOME}/.local/bin"
export PATH="${BIN}:${PATH}"

USE_NGROK=0
for arg in "$@"; do
  case "$arg" in
    --ngrok) USE_NGROK=1 ;;
    -h|--help)
      echo "Usage: $0 [--ngrok]"
      echo "  default: two cloudflared tunnels (3000 + 7860), updates .env"
      echo "  --ngrok: cloudflared on 7860, ngrok on 3000 (requires ngrok authtoken)"
      exit 0
      ;;
  esac
done

install_cloudflared_if_missing() {
  if command -v cloudflared >/dev/null; then
    return 0
  fi
  mkdir -p "$BIN"
  echo "Installing cloudflared to ${BIN} (user install, no sudo)..."
  curl -fsSL -o "${BIN}/cloudflared" \
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
  chmod +x "${BIN}/cloudflared"
}

set_dotenv_value() {
  local key=$1
  local value=$2
  local tmp_file="${ENV_FILE}.tmp.$$"
  local line
  local updated=false

  [[ -f "$ENV_FILE" ]] || touch "$ENV_FILE"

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
}

wait_cloudflared_url() {
  local log=$1
  local url=""
  local i
  for i in $(seq 1 90); do
    url=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$log" 2>/dev/null | head -1 || true)
    if [[ -n "$url" ]]; then
      printf '%s' "$url"
      return 0
    fi
    sleep 1
  done
  return 1
}

wait_ngrok_url() {
  local url=""
  local i
  for i in $(seq 1 90); do
    url=$(curl -sf http://127.0.0.1:4040/api/tunnels 2>/dev/null | python3 -c "
import json, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(1)
https = ''
http = ''
for t in data.get('tunnels', []):
    u = t.get('public_url') or ''
    if u.startswith('https://'):
        https = u
    elif u.startswith('http://'):
        http = u
print(https or http)
" 2>/dev/null || true)
    if [[ -n "$url" ]]; then
      printf '%s' "$url"
      return 0
    fi
    sleep 1
  done
  return 1
}

hostname_from_url() {
  python3 -c "from urllib.parse import urlparse; print(urlparse('${1}').hostname or '')"
}

install_cloudflared_if_missing

LOG_DIR="${ROOT_DIR}/.tunnel-logs"
mkdir -p "$LOG_DIR"
CF_RUNTIME_LOG="${LOG_DIR}/cloudflared-7860.log"
CF_FRONT_LOG="${LOG_DIR}/cloudflared-3000.log"
NG_LOG="${LOG_DIR}/ngrok-3000.log"

: >"$CF_RUNTIME_LOG"

echo "Starting cloudflared → http://127.0.0.1:7860 (runtime)"
cloudflared tunnel --url http://127.0.0.1:7860 2>&1 | tee -a "$CF_RUNTIME_LOG" &
CF_RUNTIME_PID=$!

FRONT_PID=""
if [[ "$USE_NGROK" -eq 1 ]]; then
  if ! command -v ngrok >/dev/null; then
    echo "ngrok not in PATH (${BIN}). Install binary there or omit --ngrok." >&2
    exit 1
  fi
  if [[ ! -f "${HOME}/.config/ngrok/ngrok.yml" ]] && [[ -z "${NGROK_AUTHTOKEN:-}" ]]; then
    echo "ngrok needs: ngrok config add-authtoken <token>" >&2
    exit 1
  fi
  : >"$NG_LOG"
  echo "Starting ngrok → http://127.0.0.1:3000 (frontend)"
  ngrok http 3000 --log=stdout 2>&1 | tee -a "$NG_LOG" &
  FRONT_PID=$!
else
  : >"$CF_FRONT_LOG"
  echo "Starting cloudflared → http://127.0.0.1:3000 (frontend)"
  cloudflared tunnel --url http://127.0.0.1:3000 2>&1 | tee -a "$CF_FRONT_LOG" &
  FRONT_PID=$!
fi

cleanup() {
  kill "$CF_RUNTIME_PID" "$FRONT_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo ""
echo "Waiting for public tunnel URLs (up to 90s each)..."

VOICE_URL=""
FRONTEND_URL_VAL=""

if VOICE_URL=$(wait_cloudflared_url "$CF_RUNTIME_LOG"); then
  echo "runtime (7860):  $VOICE_URL"
else
  echo "Warning: no cloudflared URL in $CF_RUNTIME_LOG" >&2
fi

if [[ "$USE_NGROK" -eq 1 ]]; then
  if FRONTEND_URL_VAL=$(wait_ngrok_url); then
    echo "frontend (3000): $FRONTEND_URL_VAL  (ngrok)"
  else
    echo "Warning: ngrok not ready — http://127.0.0.1:4040" >&2
  fi
else
  if FRONTEND_URL_VAL=$(wait_cloudflared_url "$CF_FRONT_LOG"); then
    echo "frontend (3000): $FRONTEND_URL_VAL  (cloudflared)"
  else
    echo "Warning: no cloudflared URL in $CF_FRONT_LOG" >&2
  fi
fi

if [[ -n "$VOICE_URL" ]] || [[ -n "$FRONTEND_URL_VAL" ]]; then
  echo ""
  echo "Updating ${ENV_FILE}"
  [[ -n "$VOICE_URL" ]] && set_dotenv_value "VOICE_SERVER_BASE_URL" "$VOICE_URL"
  [[ -n "$FRONTEND_URL_VAL" ]] && set_dotenv_value "FRONTEND_URL" "$FRONTEND_URL_VAL"
  set_dotenv_value "TUNNEL_UPDATED_AT" "$(date -u +%Y-%m-%dT%H:%M:%SZ)"

  if [[ -n "$FRONTEND_URL_VAL" ]]; then
    host=$(hostname_from_url "$FRONTEND_URL_VAL")
    if [[ -n "$host" ]]; then
      set_dotenv_value "ALLOWED_DEV_ORIGINS" "$host"
    fi
  fi

  echo ""
  echo "  VOICE_SERVER_BASE_URL → cloudflared :7860"
  echo "  FRONTEND_URL          → public :3000"
  echo ""
  echo "Restart to apply:"
  echo "  cd ${ROOT_DIR} && docker compose -f docker-compose.yaml up -d api runtime frontend"
  echo ""
  echo "Telephony: PATCH/recreate agents if VOICE_SERVER_BASE_URL changed."
fi

wait