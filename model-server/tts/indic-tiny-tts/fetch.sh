#!/bin/bash
# Download sulabhkatiyar/indic-tiny-tts-tamil into models/tamil.
# Safe to re-run: skips when the ONNX vocoder is already present.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$HERE/models/tamil"
MARKER="$TARGET/onnx/vocoder.onnx"
if [ -f "$MARKER" ] && [ -f "$TARGET/config.json" ]; then
  echo "  indic-tiny-tts Tamil weights already present"
  exit 0
fi
mkdir -p "$TARGET"
echo "  downloading sulabhkatiyar/indic-tiny-tts-tamil"
if command -v hf >/dev/null 2>&1; then
  hf download sulabhkatiyar/indic-tiny-tts-tamil --local-dir "$TARGET"
else
  python3 - <<PY
from huggingface_hub import snapshot_download
snapshot_download("sulabhkatiyar/indic-tiny-tts-tamil", local_dir="$TARGET")
PY
fi
if [ ! -f "$MARKER" ]; then
  echo "fetch.sh: vocoder.onnx missing after download" >&2
  exit 1
fi
