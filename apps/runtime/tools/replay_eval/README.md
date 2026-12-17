# Replay eval (Amul / Gujarati corpus)

Batch-replays Kanav’s `~/replay-20261125` corpus through the **amul-testing** websocket agent.

**Default (`--mode turns`)** uses `user_turns/` — **caller-only clips** (`call_001_t01.wav`, …) with one Voicera call session per `call_NNN`, clips played in order (correct multi-turn Amul context).

**Legacy (`--mode full`)** streams whole `audio/call_NNN.wav` files (mixed audio; avoid for eval).

Writes **after each call** (safe to stop/resume; JWT is refreshed per call):

- `~/replay-20261125/voicera-inference/turns.csv` — per-clip STT, LLM reply, latencies
- `~/replay-20261125/voicera-inference/calls_summary.json` — per-call status
- `~/replay-20261125/voicera-inference/run_meta.json` — run metadata (handoff to Kanav)

Corroborate LLM/STT timing with **Langfuse on dev**; capture **first audio** from metrics (`tts_ttfb_ms`) or runtime traces.

## Prerequisites

- VoicEra stack up (`api`, `runtime`, model-server for your STT/TTS).
- Agent **amul-testing** (`websocket`, Amul LLM + Gujarati STT configured).
- Corpus at `~/replay-20261125` (`manifest.csv` + `audio/*.wav`).

## Quick start (pilot: 1 call)

From the repo root:

```bash
chmod +x scripts/run-replay-eval.sh
./scripts/run-replay-eval.sh --limit 1 --ids call_001
```

Full 100 (real-time, ~hours):

```bash
./scripts/run-replay-eval.sh --limit 100
```

Run in `tmux` / `screen`.

## Options

| Flag / env | Meaning |
|------------|---------|
| `--limit N` | First N manifest rows |
| `--offset N` | Skip first N rows |
| `--ids call_001 ...` | Subset only |
| `--rate 1.0` | Playback speed (default real-time) |
| `--resume` / `--no-resume` | Skip calls already `ok` in `calls_summary.json` (default: resume on) |
| `--export-only` | No websocket; pull transcript/metrics for web calls since `run_meta.json` `started_at` (index-aligned to `call_001`…) |
| `REPLAY_BACKFILL_AFTER` | ISO timestamp for `--export-only` if `run_meta.json` is missing |
| `REPLAY_CORPUS` | Host path to corpus (default `~/replay-20261125`) |
| `REPLAY_OUT` | Output dir (default `$CORPUS/voicera-inference`) |
| `ORG_ID` | Default `9a128b` |
| `AGENT_NAME` | Default `amul-testing` |

## Output CSV columns

`replay_call_id`, `voicera_call_id`, `turn_no`, `stt_text`, `llm_reply_text`, `user_turn_start_time`, `stt_ttfb_ms`, `llm_ttfb_ms`, `tts_ttfb_ms`, `notes`

Share `turns.csv` + `calls_summary.json` with Kanav/Gautam; join Langfuse by `voicera_call_id`.