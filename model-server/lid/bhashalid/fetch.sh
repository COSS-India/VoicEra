#!/bin/bash
# Download Framewise/BhashaLID transformers artifacts into ./models.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$HERE/models"
REPO="${BHASHALID_MODEL_ID:-Framewise/BhashaLID}"

if [ -f "$TARGET/model.safetensors" ] && [ -f "$TARGET/config.json" ]; then
  echo "  BhashaLID weights already present in $TARGET"
  exit 0
fi

mkdir -p "$TARGET"
echo "  Downloading $REPO → $TARGET"

if command -v huggingface-cli >/dev/null 2>&1; then
  huggingface-cli download "$REPO" \
    --local-dir "$TARGET" \
    --include "model.safetensors" "config.json" "configuration_bhashalid.py" \
              "modeling_bhashalid.py" "preprocessor_config.json" "labels.txt" \
              "LICENSE" "README.md" "THIRD_PARTY_NOTICES.md"
elif command -v hf >/dev/null 2>&1; then
  hf download "$REPO" \
    --local-dir "$TARGET" \
    --include "model.safetensors" "config.json" "configuration_bhashalid.py" \
              "modeling_bhashalid.py" "preprocessor_config.json" "labels.txt" \
              "LICENSE" "README.md" "THIRD_PARTY_NOTICES.md"
else
  python3 - <<PY
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id="$REPO",
    local_dir="$TARGET",
    allow_patterns=[
        "model.safetensors",
        "config.json",
        "configuration_bhashalid.py",
        "modeling_bhashalid.py",
        "preprocessor_config.json",
        "labels.txt",
        "LICENSE",
        "README.md",
        "THIRD_PARTY_NOTICES.md",
    ],
)
print("  done")
PY
fi

test -f "$TARGET/model.safetensors" || { echo "ERROR: model.safetensors missing after fetch"; exit 1; }
echo "  BhashaLID fetch complete"
