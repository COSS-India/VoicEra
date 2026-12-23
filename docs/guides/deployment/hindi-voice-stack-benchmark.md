# Hindi voice stack — concurrency benchmark

This document records concurrency measurements for the on-prem Hindi stack:

**Indic Nemotron (GPU STT)** + **sanoTTS (CPU TTS)** + **Qwen2.5-1.5B via llama.cpp (CPU LLM)**.

Provider ids: `indic_nemotron`, `sanotts`, `llamacpp`. Serve llama.cpp with `docker-compose.llamacpp.yaml` (`-ngl 0`, `-np 32`, `--cont-batching`, `-t 28`, `-c 131072`). Runtime env: `LLAMACPP_BASE_URL=http://host.docker.internal:8080/v1`.

**Last measured:** 2026-12-23 on the internal dev host (model-server gateway `:8100`, runtime `:7860`, API `:8000`, llama-server `:8080`).

---

## How we measured

[`scripts/pipecat_agent_concurrency_bench.py`](../../../scripts/pipecat_agent_concurrency_bench.py):

- Registers a web call, connects to `ws://…:7860/agent/{org}/{agent}?call_id=…`.
- Sends client-ready, streams ~2.4s of Hindi PCM at 16 kHz.
- Runs one warm-up, then `--parallel N`.
- After each session, loads `GET /calls/{call_id}/metrics` and reports **pipeline TTFB** — the same **STT (ms) / LLM TTFB (ms) / TTS 1st chunk (ms)** columns as the dashboard Telemetry tab.

| Metric | Source |
|--------|--------|
| **STT (ms)** | `latencies.breakdowns[n].ttfb` staged as **stt** |
| **LLM TTFB (ms)** | Same breakdown, **llm** stage |
| **TTS 1st chunk (ms)** | Same breakdown, **tts** stage |

Turn **2** is typically the first user turn (turn **1** is the greeting).

The gateway exposes one STT slot and one TTS slot (`STT_MODEL`, `TTS_MODEL`). Indic Nemotron listens on port **8000** inside the STT container; recreate the gateway after switching STT so `STT_UPSTREAM` is `http://stt:8000`. Bind-mount the real Nemotron `models/` directory (symlinks break inside the container).

Agent used: Hindi demo `7dd9274e-a381-406d-9151-ca679264608d` (org `004827`).

---

## Results (pipeline TTFB, p50 / p95)

| Parallel | llama-server | STT | LLM TTFB | TTS 1st chunk | OK |
|----------|--------------|-----|----------|---------------|----|
| 10 | auto **4 slots** | ~504 / ~515 ms | ~**1.6 s** / ~**4.9 s** | ~37 / ~69 ms | 10/10 |
| 10 | **`-np 10`**, warm | ~510 / ~516 ms | ~**115** / ~**185 ms** | ~64 / ~134 ms | 10/10 |
| 32 | **`-np 32`**, first run after recreate | ~577 / ~609 ms | ~**1.92 s** / ~**1.98 s** | ~93 / ~188 ms | 32/32 |
| 32 | **`-np 32`**, warm | ~**590 / ~603 ms** | ~**310 / ~337 ms** | ~**113 / ~221 ms** | 32/32 |

A single idle call is about **470 ms STT / 50–130 ms LLM / 50–110 ms TTS**. Auto `-np` on this llama.cpp image is **4**, which queues extra turns. With explicit `-np`, `-c` is **total** context split across slots (`131072` → 4096 tokens/slot at 32).

Nemotron `max_batch` is 128; 32-way runs saw `max_batch_seen` **24**. Warm 32× wall clock was ~**28 s**.

---

## Recommended configuration

| Role | Provider | Settings |
|------|----------|----------|
| STT | `indic_nemotron` | `model: indic-nemotron-600m`, `language: hi` |
| TTS | `sanotts` | `voice: hi-nano`, `language: hi` |
| LLM | `llamacpp` | `model: qwen2.5-1.5b-instruct` |

- `STT_MODEL=indic-nemotron`, `TTS_MODEL=sanotts`
- `LLAMACPP_GGUF=…/qwen2.5-1.5b-instruct-q4_k_m.gguf`
- `docker compose -f docker-compose.yaml -f docker-compose.llamacpp.yaml --profile llamacpp up -d llamacpp`
- Confirm `n_slots = 32, n_ctx_slot = 4096`

```bash
LOGURU_LEVEL=ERROR python3 scripts/pipecat_agent_concurrency_bench.py \
  --parallel 32 \
  --agent 7dd9274e-a381-406d-9151-ca679264608d \
  --org 004827
```

| Path | Purpose |
|------|---------|
| `scripts/pipecat_agent_concurrency_bench.py` | Full pipeline WS bench |
| `apps/providers/local/indic_nemotron/` | Runtime STT |
| `apps/providers/local/sanotts/` | Runtime TTS |
| `apps/providers/local/llamacpp/` | Runtime LLM |
| `model-server/tts/sanotts/` | sanoTTS slot |
| `docker-compose.llamacpp.yaml` | llama-server sidecar |
