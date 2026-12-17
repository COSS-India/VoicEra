#!/usr/bin/env bash
# Run the Amul/Gujarati replay eval harness inside the runtime image on the compose network.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -f .env ]]; then
  INTERNAL_API_KEY="$(grep -E '^INTERNAL_API_KEY=' .env | cut -d= -f2- || true)"
  export INTERNAL_API_KEY
fi

CORPUS="${REPLAY_CORPUS:-$HOME/replay-20261125}"
ORG_ID="${ORG_ID:-9a128b}"
AGENT_NAME="${AGENT_NAME:-amul-testing}"
OUT_DIR="${REPLAY_OUT:-$CORPUS/voicera-inference}"
NET="$(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}}{{end}}' voicera_oss_runtime 2>/dev/null || true)"
if [[ -z "$NET" ]]; then
  echo "Error: voicera_oss_runtime is not running. Start the stack first." >&2
  exit 1
fi

if [[ -z "${INTERNAL_API_KEY:-}" ]]; then
  echo "Error: INTERNAL_API_KEY not set in .env" >&2
  exit 1
fi

mkdir -p "$OUT_DIR"
RUN_META="$OUT_DIR/run_meta.json"
if [[ ! -f "$RUN_META" ]]; then
  printf '%s\n' "{\"started_at\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\",\"corpus\":\"$CORPUS\",\"out_dir\":\"$OUT_DIR\",\"org_id\":\"$ORG_ID\",\"agent_name\":\"$AGENT_NAME\",\"mode\":\"turns\"}" > "$RUN_META"
fi

echo "Corpus:    $CORPUS"
echo "Results:   $OUT_DIR"
echo "Org:       $ORG_ID"
echo "Agent:     $AGENT_NAME"
echo "Network:   $NET"
echo ""

docker run --rm \
  --network "$NET" \
  -v "$ROOT_DIR/apps/runtime/tools/replay_eval:/replay:ro" \
  -v "$CORPUS:/corpus:ro" \
  -v "$OUT_DIR:/out" \
  -e API_BASE_URL="${REPLAY_API_BASE_URL:-http://api:8000/api/v1}" \
  -e RUNTIME_WS_BASE="${REPLAY_RUNTIME_WS:-ws://runtime:7860}" \
  -e INTERNAL_API_KEY \
  -e ORG_ID="$ORG_ID" \
  -e AGENT_NAME="$AGENT_NAME" \
  -e REPLAY_CORPUS=/corpus \
  -e REPLAY_OUT=/out \
  voicera-runtime \
  python /replay/replay.py --mode turns "$@"