# model-server tests

Run without a GPU. The NeMo / torch / Parler-runner layers are stubbed in
`stubs/`, so everything else -- routing, batching, protocol, transport -- is the
real code.

```bash
pip install -r tests/requirements-dev.txt
pytest tests/ -v
ruff check .
```

`test_model_switching` shells out to `docker compose config`, which interpolates
without needing a running daemon; it skips if the `docker` CLI is absent.

These guard the things the revamp could silently break:

| Test | Guards |
|---|---|
| `test_stt_audio_parity` | multipart upload decodes to the same samples as the old base64 path |
| `test_tts_request_parity` | `voice` + `instructions` recompose into the exact prompt the model used to get |
| `test_pcm_chunk_boundaries` | a chunk ending mid-float does not desynchronise the audio |
| `test_gateway_streaming` | the gateway streams rather than buffers, and a client disconnect evicts upstream (barge-in) |
| `test_page_table` | the KV page allocator never hands one page to two calls |
| `test_catalogue` | catalogue and folders agree in both directions, and profiles stay slot names |
| `test_model_switching` | naming a different model really builds a different folder, and the slot's service name and port do not move |
| `test_llm_wiring` | the LLM's model id means the same string in the Dockerfile, the catalogue, the voice server and the provider mapping |
| `test_setup_selection` | setup.sh offers a menu per slot instead of assuming a model, and runs the chosen model's `fetch.sh` |
| `test_llm_slot` | an empty slot answers 503 rather than 404 or a hang, is not advertised at `/v1/models`, and does not mark health degraded; a filled one routes and streams token by token |
| `test_tts_format_negotiation` | the client decodes by declared format, so 44.1 kHz float32 and 24 kHz int16 both work; gain never wraps; a sample split across chunks survives at either width |
| `test_model_extras` | a model folder that brings a `compose.extra.yml` merges cleanly and does not disturb its slot's service name, port or route |
| `test_stt_streaming` | the live transcription socket relays binary and text both ways, unbuffered, and a caller hanging up reaches the model; an empty slot explains itself instead of failing the handshake |
| `test_client_selection` | every model marked `ready` can actually be named by an agent config, and every name the client accepts has a model behind it |

Reading the table top to bottom: the early entries guard the audio itself, the
middle ones guard the wiring between files, and the last two guard the seam
between the model-server and the voice pipeline -- which is where a mistake is
invisible until a live call.

Two scripts are not part of the suite because they need real models on a GPU:

| Script | Use |
|---|---|
| `smoke_gpu.py` | end-to-end round trip on the box: TTS speaks, STT transcribes it back |
| `bench_tts.py` | latency and real-time factor, sequential or at a chosen concurrency |
| `bench_llm.py` | LLM bursts: N requests at once, time to first spoken token and decode speed per level |
| `bench_llm_calls.py` | simulated phone calls on the LLM alone: growing context, real speaking pace, optional knowledge-base excerpts (`--kb`), reads vLLM `/metrics` for cache and queue |
| `bench_stt_frames.py` | live STT streams at 20 ms vs 160 ms frames: time from `flush_eos` to final, timeouts, rate warnings |
| `bench_e2e_calls.py` | whole browser calls against the runtime websocket: greeting and reply wait, unanswered turns, audible stutter; `make-clips` records caller audio with the TTS first |
| `mock_models.py` | instant stand-ins for STT, TTS and the LLM on one port, to load-test the runtime and orchestration without GPUs |

To find the runtime's own call ceiling, point the runtime's `MODEL_SERVER_URL`,
`MODEL_SERVER_WS_URL` and `MODEL_SERVER_REALTIME_URL` at `mock_models.py`, then
run `bench_e2e_calls.py run` against it. With real models, results on ace-h200
(Dec 2026): one runtime process carries about 10 calls; 14 replicas behind
nginx with STT on its own GPU carried 60 calls with no unanswered turns; with
mock models, 50 replicas and a 4-worker API carried 300.

Concurrency testing of the live STT and TTS endpoints (a single batch of N
requests, and N random arrivals within 1 s, up to N = 256, judged on real-time
factor) lives in [`concurrency-bench/`](concurrency-bench/README.md). It needs
real models too, and runs from any machine that can reach the server.
