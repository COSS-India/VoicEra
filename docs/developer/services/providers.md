---
title: Providers (apps/providers)
description: The providers package — layout, public API, and dependency model.
---

`apps/providers` holds Pydantic configs and a factory that build Pipecat STT, TTS, and LLM services. It is a library, not a container: it is copied into both the `api` and `runtime` images. The API imports it to generate provider catalogs; the runtime imports it to build live services for a call.

<Note>
This page walks through the package layout and public API. Why the registry is shaped this way, and what it buys you, is in [Provider registry](../reference/provider-registry.md). To add a vendor, follow [Adding an AI provider](../guides/adding-a-provider.md).
</Note>

## Public API

```python
from apps.providers import (
    AgentConfig,
    Kind,
    create_stt_service,
    create_tts_service,
    create_llm_service,
)
from apps.providers.languages import LANGUAGES, label

agent = AgentConfig.model_validate({
    "stt_config": {"provider": "deepgram", "api_key": "...", "model": "nova-3"},
    "tts_config": {"provider": "openai", "api_key": "..."},
    "llm_config": {"provider": "openai", "api_key": "...", "model": "gpt-4.1-mini"},
})

stt = create_stt_service(agent)
tts = create_tts_service(agent)
llm = create_llm_service(agent)
```

`cloud/factory.py` is a compatibility re-export of the same symbols and is marked deprecated. New code imports from `apps.providers` or `apps.providers.factory`.

### Schema dump for the API

Provider availability, field requirements, secrets, suggested models, and supported languages live on the config classes. Dump a readable catalog — not raw JSON Schema — rather than maintaining a second list in a router or a UI:

```python
from apps.providers import Kind, provider_schemas, configuration_defaults

openai = provider_schemas(Kind.LLM)["openai"]
# {
#   "provider": "openai",               # from provider: Literal["openai"] = "openai"
#   "name": "OpenAI",                   # UI display name from config.name
#   "provider_type": "cloud",           # cloud | adapter | local
#   "description": "...",
#   "required": ["api_key"],
#   "secrets": ["api_key"],             # auth fields at a glance
#   "fields": {
#     "api_key": {"type": "...", "secret": true},
#     "model": {"type": "string", "examples": [...], "input_mode": "both"},
#     "base_url": {"type": "string", "input_mode": "input"},
#   },
# }

deepgram_lang = provider_schemas(Kind.STT)["deepgram"]["fields"]["language"]
# deepgram_lang["examples"]         → flat canonical ids
# deepgram_lang["model_options"]    → model → [canonical ids]
# deepgram_lang["language_codes"]   → model → {canonical: vendor_code}
# deepgram_lang["input_mode"]       → "options" | "input" | "both"

defaults = configuration_defaults()
```

Catalogs are derived from the discriminated unions in `factory.py`, so there is no `$defs`, `$ref`, or `anyOf` to walk. `provider_type` comes from the config module path. `input_mode` is derived from Field `examples` and `model_options` plus `allow_custom_input`: `options` for a list only, `input` for free text, `both` for select-or-type. Secrets carry no `input_mode`. Language extras come from each vendor's `STT_CAPABILITIES` / `TTS_CAPABILITIES` via `languages_map()` and `language_schema_extra()`.

These dumps are what `GET /api/v1/configuration/{stt,tts,llm}` returns.

## Layout

| Path | Role |
|------|------|
| `base.py` | Shared `Kind` / `ProviderType` enums and Auth/Settings/Config bases |
| `registry.py` | `@register_*` maps, `load_providers()`, creator helpers (`api_key`, `llm_settings`) |
| `factory.py` | Discriminated unions from registry + thin `create_*` dispatch |
| `schema.py` | `provider_schemas` / `configuration_defaults` readable catalog dump |
| `languages.py` | Canonical language ids → labels; `language_schema_extra()` |
| `cloud/<vendor>/` | Pipecat-backed vendors (`catalog`, `config`, `languages`, `service`) → `provider_type=cloud` |
| `adapters/<vendor>/` | First-party services (`service.py` + optional `tts.py`) → `provider_type=adapter` |
| `local/<vendor>/` | VoicEra's own model server, reached via the gateway rather than a vendor SDK → `provider_type=local` |

Each vendor `config.py` stacks three layers. **Auth** holds credentials, with secrets marked `json_schema_extra={"secret": True}`. **Settings** holds vendor knobs — `voice`, `speed`, `base_url`, `grpc_url`. **Config** combines both with the `Base*Config` fields `provider`, `model`, and `language`. Credentials never live on the bases, and endpoints and hosts belong on Settings, not Auth.

## Provider types

The inventory is **23 cloud vendors, 5 adapters, and 10 local providers**. The adapters are `bhashini` (STT and TTS), `raya` (STT and TTS), `bodhan` (STT and TTS), `mahavistaar` (LLM only) and `mahavistaar-dls` (LLM only); the local providers are `gemma4` (LLM), `indic_orpheus` (TTS), `rumik_oss` (TTS), `indic_parler` (TTS), `indic_mio` (TTS), `higgs_tts` (TTS), `maya2_native` (TTS), `indic_nemotron` (STT), `indic_conformer` (STT) and `indic_transcribe` (STT) — so no single kind lists all 38. This table was generated by calling `provider_schemas()` on the checked-out tree:

```python
from apps.providers import Kind, provider_schemas
for kind in (Kind.STT, Kind.TTS, Kind.LLM):
    for pid, entry in sorted(provider_schemas(kind).items()):
        print(kind.value, pid, entry["name"], entry["provider_type"])
```

| Kind | Count | Providers |
| --- | --- | --- |
| STT | 17 | `assemblyai`, `azure_speech`, **`bhashini`** (adapter), **`bodhan`** (adapter), `cartesia`, `deepgram`, `elevenlabs`, `gladia`, `google`, **`indic_conformer`** (local), **`indic_nemotron`** (local), **`indic_transcribe`** (local), `openai`, **`raya`** (adapter), `sarvam`, `smallest`, `speechmatics` |
| TTS | 23 | `azure_speech`, **`bhashini`** (adapter), **`bodhan`** (adapter), `camb`, `cartesia`, `deepgram`, `elevenlabs`, `google`, **`higgs_tts`** (local), **`indic_mio`** (local), **`indic_orpheus`** (local), **`indic_parler`** (local), `inworld`, `kenpathlabs`, `lmnt`, **`maya2_native`** (local), `openai`, **`raya`** (adapter), `rime`, **`rumik_oss`** (local), `sarvam`, `smallest`, `xai` |
| LLM | 12 | `atlascloud`, `aws_bedrock`, `azure_openai`, **`gemma4`** (local), `google`, `google_vertex`, `groq`, **`mahavistaar`** (adapter), **`mahavistaar-dls`** (adapter), `openai`, `openrouter`, `sarvam` |

Many vendors appear under more than one kind — `openai`, `google`, `sarvam`, `deepgram`, `cartesia`, `elevenlabs`, `azure_speech`, `smallest`, `bhashini`, `raya`, and `bodhan` each register two or three. Credentials are stored once per vendor in `ProviderAuth` and shared across its slots. `gemma4`, `indic_orpheus`, `rumik_oss`, `indic_parler`, `indic_mio`, `higgs_tts`, `maya2_native`, `indic_nemotron`, `indic_conformer` and `indic_transcribe` have no stored credentials at all — see [The local providers](#the-local-providers).

Regenerate this table rather than editing it by hand. `provider_schemas()` reads the registry, so it cannot drift from the code the way a hand-written list does.

## Dependencies and extras

Core: `pydantic`, `loguru`, `pipecat-ai` plus the per-vendor Pipecat extras. The Bhashini adapter needs `grpcio`, `protobuf`, and `numpy` for TTS; `websockets` for Dhruva WebSocket STT; `python-socketio[asyncio_client]` for English Socket.IO STT; and `tritonclient[grpc]` for Bhili NVCF STT. The Agrillm adapter needs `PyJWT` and `cryptography`, both in `apps/runtime/requirements.txt`.

The two images install only what they use. `apps/runtime/requirements.txt` pins `pipecat-ai[deepgram,cartesia,openai,silero,websocket]==1.8.1` — five extras, not twenty-two. `apps/api/requirements.txt` does not install `pipecat-ai` at all.

That's deliberate, which is why the next section matters.

## Import-time safety

Every vendor's `service.py` imports Pipecat **inside** its creator function, never at module scope:

```python
@register_tts
def create_tts(cfg: BhashiniTTSConfig):
    from .tts import BhashiniTTSService   # imported on call, not on import

    return BhashiniTTSService(...)
```

`load_providers()` imports every `*.service` module under `cloud/`, `adapters/`, and `local/` so the `@register_*` decorators run. If a vendor imported its Pipecat extra at module scope, that discovery sweep would raise `ImportError` on the first vendor whose extra is not installed — and the whole catalog would be unavailable.

Deferring the import means the registration decorator runs with no vendor SDK present. The API can therefore enumerate all 38 providers, validate agent configs against them, and serve `GET /configuration/*` while installing none of them. Only the runtime, and only at the moment it creates a service for a call, needs the extra on disk.

`apps/providers/__init__.py` extends the same idea to the package root. `AgentConfig`, `STTConfig`, `TTSConfig`, `LLMConfig`, and the three `create_*_service` functions are resolved lazily through a module-level `__getattr__`, because `factory.py` imports `loguru`. Importing `apps.providers` for a catalog dump therefore does not pull in the factory at all.

<Warning>
A provider that appears in a catalog is not proof its SDK is installed. `create_*_service` raises at call time — during a live call — if the extra is missing. When you enable a new vendor, add its extra to `apps/runtime/requirements.txt` and rebuild the runtime image before you route a call to it.
</Warning>

## The adapters

### Bhashini

`adapters/bhashini/` holds first-party Pipecat service subclasses rather than wrappers over a Pipecat vendor integration. STT has three backends selected by catalog model in `service.py`: `stt.py` (Dhruva WebSocket Indic Conformer), `socketio_stt.py` (Dhruva Socket.IO Whisper for English), and `bhili_stt.py` (NVCF Triton gRPC for Bhili). TTS is `tts.py` (NVCF gRPC). `service.py` registers both kinds with `@register_stt` and `@register_tts` exactly like a cloud vendor.

Bhashini covers **STT and TTS**. Dhruva STT backends authenticate with `api_key`. Bhili STT uses its own NVCF pair `bhili_auth_token` + `bhili_function_id` (distinct from TTS even when the token value matches). TTS uses `auth_token` + `function_id`. Bhili’s catalog language is canonical `bhb` (see `languages.py`); the Triton STT wire code is `bhb` and the NVCF TTS wire code is `bhli` (Marathi speakers), both applied at service construction via `resolve_wire_language`.

One Bhashini `ProviderAuth` holds all five secrets — `provider_level_auth("bhashini")` reports `api_key`, `bhili_auth_token`, `bhili_function_id`, `auth_token`, and `function_id`. Keep Bhili STT and TTS function ids separate; they are different NVCF functions.

### Agrillm

`adapters/agrillm/` is an LLM adapter for Maharashtra Vistaar and Bharat Vistaar. It registers with `@register_llm` and is **LLM only**.

| | |
| --- | --- |
| Auth | Three RSA PEM secrets matching mono `agrillm_llm`: `private_key` (`jwt_private_key.pem`, Vistaar `iss: voice-provider`), `bharat_prod_private_key` (`prod_private_key_bh.pem`), `bharat_dev_private_key` (`dev_private_key_bh.pem`) for Bharat `iss: samvaad`. Catalog `MODEL_AUTH_SECRETS` / `resolve_auth_secret(model)` selects which field is required. |
| Model as environment | `model` selects backend + environment: `vistaar-prod (Marathi, Bhili)`, `vistaar-dev (Marathi, Bhili)`, `bharatvistaar-prod (English, Hindi)`, or `bharatvistaar-dev (Indic)`. Each maps to its own base URL (and Bharat completions path) in `catalog.py`; `base_url` overrides the host. |

**Vistaar:** `source_lang` / `target_lang` default to `mr` (`mr`, `bhb`). Marathi uses streaming `GET {base_url}/api/voice/` (JWT always). When `source_lang` is `bhb`, Agrillm calls the catalogued Voice Bhili URL (`…/api/voice-bhili/`) with JSON `response`. Voice Bhili follows redirects and sends JWT only on Vistaar prod.

**Bharat Vistaar:** implemented in `bharat_vistaar_llm.py` (dispatched from `service.py`). No Voice Bhili. Prod and dev both use `POST {base}/api/v1/chat/completions` (`https://chat-vistaar.da.gov.in` and `https://dev-vistaar.da.gov.in`) with OpenAI-style SSE (`model: bharatvistaar-voice`), headers `X-Tenant-ID` / `X-User-ID` / `X-Session-ID` / `X-Language`, and full chat history. A `language_switch` event (`{"type":"language_switch","language":"kn"}`) before the first `audio` event switches STT and TTS. Audio text has no `<lang:CODE>` marker. The event is omitted when the language stays the same. Odia wire `od` maps to pipeline id `or`. The next turn sends that language as `X-Language`. Prod sends `Authorization: Bearer` signed with `bharat_prod_private_key`. Dev sends no bearer token. Prod languages: `en`, `hi`. Dev adds `or`, `pa`, `ta`, `te`, `kn`, `ml`, `gu`, `mr`, `bn`, and `as`.

Agrillm is the one provider that reads the call id. `run_pipeline()` calls `llm.set_call_id(call_id)` when the service exposes that method — Vistaar `session_id` / Bharat session headers. Without it each turn falls back to a fresh `uuid4()`.

<Warning>
`private_key`, `bharat_prod_private_key`, and `bharat_dev_private_key` are secrets stored encrypted in `ProviderAuth`. They are multi-line PEMs — send with real newlines in the JSON string, not escaped literals. Do not mix Vistaar and Bharat keys (wrong PEM → 401 signature verification failed).
</Warning>

### Bodhan

`adapters/bodhan/` is the hosted Bodhan early-access API (`https://api.bodhan.ai`). It covers **STT and TTS**. Diarization is not registered.

**STT** is `indic-transcribe-realtime` on the OpenAI Realtime transcription websocket: `wss://api.bodhan.ai/v1/realtime?model=indic-transcribe-realtime&intent=transcription`. `stt.py` subclasses Pipecat `OpenAIRealtimeSTTService`, the same client local Indic Transcribe uses, with a real key, required language, `turn_detection=False` (Silero ends the turn), and `lookahead_ms` (live default 320). There is no auto-detect. The catalog lists 27 languages.

**TTS** is `IndicSpeak-v2` on `POST /v1/audio/speech`. The request is OpenAI-shaped (`model`, `input`, `voice`, `instructions`), but `instructions` is a JSON object string with `language`, `style`, and `pace`, the voice roster is Bodhan's own, and the reply is streamed WAV. `tts.py` peels the WAV header and yields 16-bit PCM frames. Preview uses the same speech endpoint and returns the WAV body.

Keys are per model. One Bodhan `ProviderAuth` holds `stt_api_key` (Virtual Key for `indic-transcribe-realtime`) and `tts_api_key` (Virtual Key for `IndicSpeak-v2`). Creators refuse a call if the key for that kind is missing.

### All adapters

The registry treats them identically to any cloud vendor at every layer — discovery, discriminated union, catalog dump, dispatch. The only difference a caller sees is `provider_type: "adapter"` in the schema, which exists so a UI can group or label it.

## The local providers

`local/` holds providers that talk to VoicEra's own [model server](../model-server/overview.md) gateway instead of a third-party API. Ten ship today.

### Gemma 4 26B A4B (LLM)

`local/gemma4/` points Pipecat's OpenAI-compatible LLM service at the model server's `/v1/chat/completions` gateway. There is no `Auth` class — the gateway has no auth layer, so `create_llm` passes a placeholder `api_key="not-needed"` because the OpenAI SDK rejects an empty string. `resolve_base_url()` reads `MODEL_SERVER_URL` and raises `RuntimeError` if it's unset. The catalog model id is the slot id `gemma-4-26b-a4b`; vLLM rejects any other `model` value at call time.

### Indic Orpheus (TTS)

`local/indic_orpheus/` wraps the model server's OpenAI-compatible `/v1/audio/speech` endpoint. Like every local TTS provider, its `tts.py` is a small subclass of the shared client in `local/_openai_speech.py` (`ModelServerSpeechTTSService`, an `AsyncOpenAI` streaming PCM client), setting only its log label, native sample rate, whether `style` is sent as `instructions`, and whether `voice` may be empty. There is no `Auth` class — the gateway has no auth layer, so `create_tts` passes a literal `api_key="not-needed"` purely because the OpenAI SDK rejects an empty string. `resolve_base_url()` reads `MODEL_SERVER_URL` and raises `RuntimeError` if it's unset.

The catalog models **one speaking style axis independent of voice** (`TTS_STYLES`, 14 options — default `news`, plus `AIR style news`, `TV style news`, `educational lecture`, and the happy/sad/anger/fear/surprise/disgust emotion tags) alongside the usual **voice implies language** rule. `TTS_SPEAKERS` maps each of 23 Orpheus vendor language codes to a fixed roster of speaker names (Hindi alone has two, `Kavya` and `Amit`; the newest addition, `bhb`/Bhili, has seven), and picking a speaker fixes the language on the wire — the same shape as the Orpheus TTS documented for Bhashini, since it's the same underlying roster. This is the `voices-v2.json` roster; see [TTS models → orpheus](../model-server/tts-models.md#orpheus) for the older `voices.json` this catalog no longer targets.

### Rumik OSS (TTS)

`local/rumik_oss/` wraps the same OpenAI-compatible `/v1/audio/speech` endpoint as Indic Orpheus, on the same 24 kHz signed-16-bit wire, with the same no-`Auth` arrangement — but it models the opposite of the **voice implies language** rule. Rumik OSS-1 has four voices (Ira, Aisha, Siya, Zoya) and every one of them covers every language, so `voice` and `language` are independent and the roster is the same four names under each of the 22 canonical ids the catalog declares.

`style` is the other difference. Orpheus matches `instructions` against a fixed roster and ignores anything that does not match; Rumik conditions on free text, so the catalog marks `style` as `input_type: "both"` with `allow_custom_input` — the options are a starting point, in the model's own `emotion, accent, pace` shape, not a vocabulary. A typo therefore changes how a line is read rather than being silently dropped.

The language map is 21 Indic languages plus English, not the 22 the model card claims. The card never enumerates them; what Rumik publishes is WER and CER for 21, which are the Eighth Schedule languages with only Sindhi absent. Adding the missing one on the strength of an inference would mean agents configured for a language nobody has tested, so `catalog.py` leaves it out and records why — see [TTS models → rumik-oss-1](../model-server/tts-models.md#rumik-oss-1) for the licence, which is non-commercial.

### Indic Parler (TTS)

`local/indic_parler/` subclasses the same shared client, with two differences that come from the model. It runs at **44.1 kHz** — Parler's DAC vocoder rate — and, like every local TTS provider, asks for `response_format: "pcm"` (16-bit), here because the engine's native float32 would read as noise. The shared client checks `X-Sample-Rate` for all four and logs a mismatch rather than playing at the wrong speed. And **`voice` is optional**: the server prompts the model with `"{voice}. {instructions}"`, and ignores `language` — the model reads the language from the text's script.

The speaker roster is the model card's, identical to the Bhashini adapter's Parler roster. Languages the card names speakers for get a dropdown; the six it does not (`kok`, `ks`, `mai`, `sat`, `sd`, `ur`) get a free-text `voice` defaulting to empty, so `style` alone sets the voice. Bhili has no speakers of its own and borrows the Marathi ones, as the Bhashini adapter does. `style` is free text (`input_type: "both"`), as for Rumik. The catalog covers 25 languages: models.yaml's 23 plus English and Chhattisgarhi (`hne`) from the model card.

### Indic-Mio (TTS)

`local/indic_mio/` is the same shared client at 44.1 kHz, as for Indic Parler, minus the style (`SENDS_STYLE = False`): Indic-Mio accepts `instructions` and ignores it, so the provider has no `style` field rather than one that does nothing. `language` is informational on the wire too. What sets how a line sounds is the **voice**, a speaker embedding from the server's own roster (`voices/manifest.json`, also `GET /v1/voices`): Aditi, Meera, Ananya, Rahul and Arjun. Every voice speaks every language, as Rumik's do, but each carries the accent of the one AI4Bharat Rasa clip it was built from — Hindi, Tamil, Bengali, Hindi and Telugu respectively — so the per-language default is the voice recorded in that language where there is one, and Aditi otherwise.

<Warning>
Indic-Mio has **not yet been run on hardware** (models.yaml). The 23 languages — the 22 Eighth Schedule languages plus English — are the model card's unenumerated claim, listed as such, not measured.
</Warning>

### Higgs TTS (TTS)

`local/higgs_tts/` is the shared client at **24 kHz**, like Orpheus and Rumik, for Boson AI's Higgs TTS 3 (`tts/higgs-tts-3`). The **voices** are the same five as Indic-Mio — Aditi, Meera, Ananya, Rahul, Arjun, each carrying the accent of the Rasa clip it is cloned from — with the same per-language defaults; the server clones from the clip and its transcript on every request.

**`style` is a fixed vocabulary, not free text** — the opposite of Rumik and Parler. Higgs is steered by its own control tags (`<|emotion:...|>`, `<|style:...|>`, `<|prosody:...|>`) and reads anything else aloud, so the server refuses unknown `instructions` with a 400. The catalog therefore offers `style` as a dropdown with `allow_custom_input: false`: `none` (plain delivery, the default, sent as no `instructions` at all) and each single tag in `category:value` form — 21 emotions, three styles, and eight prosody changes. `apps/providers/tests/test_higgs_tts.py` reads the server's own `tags.py` and `voices/manifest.json`, so the dropdown and the roster cannot drift from what the server accepts.

The language map is 13: Boson's tier 1 Indic languages (hi, bn, ta, te, kn, ml, mr, gu, as, ne, ur), English, and Punjabi from tier 2. The rest of the Eighth Schedule is left out because the model does not support it. See [TTS models → higgs-tts-3](../model-server/tts-models.md#higgs-tts-3) for the licence, which is non-commercial, and for why the slot is not ready until the voices' clips are committed.

<Warning>
Higgs TTS has **not yet been run on hardware**, and its reference clips are not in the repository yet; until they are, the slot answers 503 and this provider reads as unavailable.
</Warning>

### Maya 2 Native (TTS)

`local/maya2_native/` is the shared client at 24 kHz signed 16-bit, as for Orpheus and Rumik, with no style (`SENDS_STYLE = False`) — the model has no delivery conditioning, and the server reports `instructions` as ignored. Its voices sit between Orpheus's and Rumik's: each of the 20 named voices was trained on its own set of languages (eight cover all eleven non-Assamese languages; others cover as few as one), so the per-language `voice` dropdown lists only the voices trained on that language, defaulting to Ahana. No voice was trained on Assamese, so `as` offers the eight broad voices, which speak it cross-lingually.

It is the one local TTS provider that **sends the language**. The others leave it to the server, which reads the text's script; Maya takes a language token, and the script cannot tell Marathi from Hindi or Assamese from Bengali. `tts.py` keeps the wire code on `_language` and sends it as an OpenAI `extra_body` field — VoicEra's canonical Odia id is already `or`, which matches the model; the model-server still accepts legacy `od` as an alias. See [TTS models → maya2-native](../model-server/tts-models.md#maya2-native).

<Warning>
Maya 2 Native has **not yet been run on hardware** (models.yaml).
</Warning>

### Indic Nemotron (STT)

`local/indic_nemotron/` hand-rolls a `websockets` client (`stt.py`) against the gateway's raw `/v1/asr/ws`, since there's no OpenAI-shaped STT endpoint to wrap. `resolve_ws_url()` reads `MODEL_SERVER_WS_URL`, same required-env-var pattern. `resolve_wire_language(model, canonical)` translates VoicEra's canonical language id to Nemotron's wire code per model, covering 27 languages including three (`bho`, `hne`, `bgc`) that only exist on this vendor's roster.

### Indic Conformer (STT)

`local/indic_conformer/` has no hand-written wire client. AI4Bharat's Indic Conformer does not serve `/v1/asr/ws`; it serves OpenAI Realtime transcription at `/v1/realtime?intent=transcription`, the protocol the STT slot standardises on, and its server was written against Pipecat's `OpenAIRealtimeSTTService`. So `stt.py` is a thin subclass of that client: the gateway URL from `MODEL_SERVER_REALTIME_URL` (via `resolve_realtime_url()`, same required-env-var pattern — no query string, Pipecat appends `?intent=transcription`), a placeholder API key, and `turn_detection=False` so Silero in the pipeline ends the turn and the service commits the buffer on `VADUserStoppedSpeakingFrame`.

Partial transcripts still arrive mid-utterance — the server re-transcribes the open segment every 600 ms and emits settled words as Realtime deltas — so the caller-facing difference from Nemotron is GPU cost, not latency. The catalog lists 23 languages (Indic only, no English, no auto-detect). Bhili (`bhb` on the wire and in VoicEra) is listed but runs on a second checkpoint the server loads only with `BHILI_ENABLE=yes`; without it every Bhili turn fails with a logged transcription error rather than silently.

### Indic Transcribe (STT)

`local/indic_transcribe/` is the same shape as Indic Conformer — a thin `OpenAIRealtimeSTTService` subclass on `MODEL_SERVER_REALTIME_URL` — because the two models answer the same `/v1/realtime` contract. The model also serves `/v1/asr/ws`, but that is its own older native protocol, not Nemotron's despite the shared path, and the server keeps it only while `/v1/realtime` is proven.

What differs is the decoder: Canary 1.2B decodes incrementally (AlignAtt), so each new word costs one word rather than a re-transcription of the segment. A language change replaces the turn, since a turn's prompt fixes its language, and server-side endpointing stays off — Silero ends the turn and the service commits. The catalog lists the 25 languages the checkpoint's own tokenizer carries — the 22 Eighth Schedule languages plus `bho`, `bhb`, and `en` — not the 27 in upstream's `LANGUAGES` tuple, which advertises `bgc` and `hne` the vocabulary does not have. The server validates the language and rejects an unsupported one with a readable error. The checkpoint is in a private HuggingFace repo, so a deployment needs a read token.

### What makes `local` different from `cloud`/`adapter`

Registration still goes through the ordinary `@register_stt`/`@register_tts`/`@register_llm` decorators, but every `service.py` under `local/` makes one extra call first:

```python
from ...availability import register_local
register_local("indic_orpheus", GATEWAY_MODEL_ID)  # GATEWAY_MODEL_ID = "orpheus"
```

`register_local(provider_id, gateway_model_id)` (`apps/providers/availability.py`) changes what `authenticated` means for that provider id in `GET /configuration/*`:

* **Cloud / adapter**: `authenticated` = this organisation has a stored `ProviderAuth` entry for the provider.
* **Local**: `authenticated` = the model server's `GET {MODEL_SERVER_URL}/models` currently lists `gateway_model_id` in its `data[].id` array (10-second in-process cache; a network failure or unset `MODEL_SERVER_URL` reads as "not deployed," not an error).

`gateway_model_id` is the model server's own slot id (its `models.yaml`/folder name under `model-server/<kind>/`), a separate namespace from the `apps/providers` provider id — `gemma4` → gateway id `"gemma-4-26b-a4b"`, `indic_orpheus` → gateway id `"orpheus"`, `rumik_oss` → gateway id `"rumik-oss-1"`, `indic_parler` → gateway id `"indic-parler"`, `indic_mio` → gateway id `"indic-mio"`, `indic_nemotron` → gateway id `"indic-nemotron"`, `indic_conformer` → gateway id `"indic-conformer"`, `indic_transcribe` → gateway id `"indic-transcribe"`.

<Note>
`gemma4` is the local LLM provider wired to `model-server/llm/gemma-4-26b-a4b/`. `model-server/llm/qwen3.5-4b/` is `status: ready` in the model server's catalog, but nothing under `apps/providers/local/` wires it up, so no agent can select Qwen yet.
</Note>

## Related

* [Provider registry](../reference/provider-registry.md) — the design, and why it is self-describing
* [Provider credentials (ProviderAuth)](../reference/provider-auth.md) — where the secrets live
* [Adding an AI provider](../guides/adding-a-provider.md)
* [Agent configuration](../reference/agent-configuration.md)
