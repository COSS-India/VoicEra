# Gemma 4 26B A4B

Fills the LLM slot. Like `llm/qwen3.5-4b`, there is no code here: the
Dockerfile is the whole implementation. The matching VoicEra provider is
`apps/providers/local/gemma4`. It shows as selectable in the LLM dropdown only
while the model-server lists this slot at `GET /v1/models`, and as
"(Not configured)" otherwise.

## Running it

Choose it in `scripts/start-model-server.sh`. The script writes this folder's
`slot.env` into `model-server/.env` (0.35 GPU memory, 50 sequences, 8192
context), because Compose's own defaults of 0.10 and 20 cannot hold the model.
An exported `VLLM_*` variable overrides it, and a re-run keeps your `.env` values.

Pick a GPU with about 50 GB free (0.35 of an H200), with `GPU_DEVICE_IDS` or
`LLM_GPU_DEVICE_IDS`.

Starting it by hand instead, set the same values in `model-server/.env`:

```
COMPOSE_PROFILES=...,llm        # add llm to whatever already runs
LLM_MODEL=gemma-4-26b-a4b
VLLM_MAX_NUM_SEQS=50
VLLM_GPU_MEMORY_UTILIZATION=0.35
VLLM_MAX_MODEL_LEN=8192
```

First start downloads the checkpoint (tens of GB) into the `hf_cache` volume,
so check disk space first and watch `docker compose logs -f llm`. `/health`
answers 503 until the weights are loaded.

## Why each flag

| flag | why |
|---|---|
| `--served-model-name gemma-4-26b-a4b` | vLLM rejects any request whose `model` is not this name. It matches the folder, `models.yaml` and the provider's `GATEWAY_MODEL_ID`. |
| `--quantization int8_per_channel_weight_only` | Set in the Dockerfile because compose does not pass `VLLM_QUANTIZATION` into the container. The vLLM Gemma 4 recipe recommends int8 weight-only for this model; 4-bit hurts its small expert dimensions. Weights plus vLLM overhead measured ~30 GiB on an H200. |
| `--enable-auto-tool-choice --tool-call-parser gemma4` | Without them, requests that carry tools fail or return plain text. |
| `--chat-template .../tool_chat_template_gemma4.jinja` | The tool-calling template from the vLLM recipe. If vLLM fails at start because the file is missing, the path inside the image has moved. |
| `--reasoning-parser gemma4` | Thinking is off unless a request turns it on. The parser keeps any chain of thought out of TTS if it ever does. Also required by `tests/test_llm_wiring.py`. |
| `--limit-mm-per-prompt.image 0` | The model accepts images; voice never sends any, so the vision encoder's memory goes to the KV cache instead. |
| `--enable-chunked-prefill` | Keeps time-to-first-token down when many calls are in flight. |

## Transformers pin

The Dockerfile pins `transformers==5.14.1`. vLLM 0.27.1 ships Transformers 5.15,
and with it Gemma 4 fails before loading weights with
`AmbiguousGlobalPerLayerAttributeError: 'head_dim' is a per-layer attribute`
([vllm#51744](https://github.com/vllm-project/vllm/issues/51744)). Remove the pin
once the vLLM image includes vllm#49797.

## Verified on hardware

Run on an H200 NVL on 3 December 2026 with the settings above and the
Transformers pin:

- At 0.25 the KV cache was only 5.1 GiB (24,152 tokens, ~3 requests at 8k
  context); raised to 0.35 on 7 December it is 90,663 tokens (~11 requests at
  8k, roughly 30 calls of ~3k tokens). The KV cache, not `VLLM_MAX_NUM_SEQS`, is
  what limits concurrent calls: past it, requests queue and replies slow down.
- `/v1/models` listed `gemma-4-26b-a4b`.
- A Hindi reply, a streamed reply and a `get_weather` tool call all worked.

Without a system prompt the model answered in markdown (bold text, plus a
transliteration and an English translation). Agents need a system prompt that
asks for plain spoken text, or TTS may read the formatting aloud.
