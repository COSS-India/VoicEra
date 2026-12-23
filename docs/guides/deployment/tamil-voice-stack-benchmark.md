# Tamil voice stack — concurrency benchmark

This document records concurrency measurements for the on-prem Tamil stack:

**Indic Nemotron (GPU STT)** + **Indic Tiny TTS Tamil (CPU TTS)** + **Qwen2.5-1.5B via llama.cpp (CPU LLM)**.

Provider ids: `indic_nemotron`, `indic_tiny_tts`, `llamacpp`. Serve llama.cpp with `docker-compose.llamacpp.yaml` (`-ngl 0`, `-np 32`, `--cont-batching`, `-t 28`, `-c 131072`). Runtime env: `LLAMACPP_BASE_URL=http://host.docker.internal:8080/v1`.

**Last measured:** 2026-12-23 on the internal dev host (model-server gateway `:8100`, runtime `:7860`, API `:8000`, llama-server `:8080`).

---

## How we measured

[`scripts/pipecat_agent_concurrency_bench.py`](../../../scripts/pipecat_agent_concurrency_bench.py):

- Registers a web call, connects to `ws://…:7860/agent/{org}/{agent}?call_id=…`.
- Sends client-ready, waits for the greeting to finish, then streams ~2.1s of Tamil PCM at 16 kHz.
- Runs one warm-up, then `--parallel N`.
- After each session, loads `GET /calls/{call_id}/metrics` and reports **pipeline TTFB** — the same **STT (ms) / LLM TTFB (ms) / TTS 1st chunk (ms)** columns as the dashboard Telemetry tab.

User clip TTS:

```bash
BENCH_USER_TTS_MODEL=indic-tiny-tts \
BENCH_USER_TTS_VOICE=female \
BENCH_USER_TTS_LANGUAGE=ta
```

Phrase: `எனக்கு ஒரு சிறிய கதை சொல்லுங்கள்.`

Qwen2.5-1.5B does not stop reliably on Tamil the way it does on Hindi. Uncapped replies ran to the 4096-token slot limit. The bench agent uses `max_tokens: 80` and a short-reply system prompt.

---

## Results (pipeline TTFB, p50 / p95)

Warm runs after the TTS slot stopped serializing ONNX synthesis:

| Parallel | STT | LLM TTFB | TTS 1st chunk | OK |
|----------|-----|----------|---------------|----|
| 10 | ~500 / ~524 ms | ~155 / ~353 ms | ~288 / ~373 ms | 10/10 |
| 32 | ~545 / ~571 ms | ~434 / ~654 ms | ~366 / ~849 ms | 32/32 |

A single idle warm-up call is about **470 ms STT / 70–120 ms LLM / 230–290 ms TTS**. 32-way wall clock was ~**33 s**.

Indic Tiny TTS synthesizes the full utterance before the first PCM chunk, same pattern as sanoTTS. Gateway smoke for one Tamil sentence was ~250 ms TTFB / 3.95 s audio.

---

## Recommended configuration

| Role | Provider | Settings |
|------|----------|----------|
| STT | `indic_nemotron` | `model: indic-nemotron-600m`, `language: ta` |
| TTS | `indic_tiny_tts` | `voice: female`, `language: ta` |
| LLM | `llamacpp` | `model: qwen2.5-1.5b-instruct`, `max_tokens: 80` |

- `STT_MODEL=indic-nemotron`, `TTS_MODEL=indic-tiny-tts`
- `model-server/tts/indic-tiny-tts/fetch.sh` before first start
- `LLAMACPP_GGUF=…/qwen2.5-1.5b-instruct-q4_k_m.gguf`

```bash
LOGURU_LEVEL=ERROR \
BENCH_USER_TTS_MODEL=indic-tiny-tts \
BENCH_USER_TTS_VOICE=female \
BENCH_USER_TTS_LANGUAGE=ta \
python3 scripts/pipecat_agent_concurrency_bench.py \
  --parallel 32 \
  --agent 7dd9274e-a381-406d-9151-ca679264608d \
  --org 004827 \
  --phrase 'எனக்கு ஒரு சிறிய கதை சொல்லுங்கள்.'
```

| Path | Purpose |
|------|---------|
| `scripts/pipecat_agent_concurrency_bench.py` | Full pipeline WS bench |
| `apps/providers/local/indic_nemotron/` | Runtime STT |
| `apps/providers/local/indic_tiny_tts/` | Runtime TTS |
| `apps/providers/local/llamacpp/` | Runtime LLM |
| `model-server/tts/indic-tiny-tts/` | Indic Tiny TTS Tamil slot |
| `docker-compose.llamacpp.yaml` | llama-server sidecar |
