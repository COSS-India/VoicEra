# Gemma 4 26B A4B

Fills the LLM slot for the sandbox. Like `llm/qwen3.5-4b`, there is no code
here: the Dockerfile is the whole implementation. The matching VoicEra provider
is `apps/providers/local/gemma4`. Local providers are always selectable in the
LLM dropdown, whether or not this slot is running, so start and verify the slot
before the provider code reaches the sandbox.

## Running it on ace-h200

Set these in `model-server/.env`. Compose passes its own defaults for the vLLM
limits, so the values in the Dockerfile do not apply unless they are set here.

```
COMPOSE_PROFILES=...,llm        # add llm to whatever already runs
LLM_MODEL=gemma-4-26b-a4b
LLM_GPU_DEVICE_IDS=1            # GPU 0 has about 21 GB free; this needs about 36 GB
VLLM_MAX_NUM_SEQS=50
VLLM_GPU_MEMORY_UTILIZATION=0.25
VLLM_MAX_MODEL_LEN=8192
```

First start downloads the checkpoint (tens of GB) into the `hf_cache` volume,
so check disk space first and watch `docker compose logs -f llm`. `/health`
answers 503 until the weights are loaded.

## Why each flag

| flag | why |
|---|---|
| `--served-model-name gemma-4-26b-a4b` | vLLM rejects any request whose `model` is not this name. It matches the folder, `models.yaml` and the provider's `GATEWAY_MODEL_ID`. |
| `--quantization int8_per_channel_weight_only` | Set in the Dockerfile because compose does not pass `VLLM_QUANTIZATION` into the container. The vLLM Gemma 4 recipe recommends int8 weight-only for this model; 4-bit hurts its small expert dimensions. Weights drop from about 50 GB (bf16) to about 26 GB (estimate). |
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

## Not yet verified on hardware

The image tag (v0.27.1, released August 2026) post-dates Gemma 4's vLLM support
(April 2026), but none of these flags has been run against this checkpoint here.
The first start should confirm: the memory figure in `nvidia-smi`, that
`/v1/models` lists `gemma-4-26b-a4b`, a streamed reply, and a tool call.
