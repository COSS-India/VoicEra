# Changelog

All notable changes to VoicEra are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project intends to follow [Semantic Versioning](https://semver.org/)
once it cuts a release.

> Everything below is the work in progress on `staging`.
> Dates and grouping are derived from the commit history, not from a release.

## [Unreleased]

This entry covers the rebuild of VoicEra from the earlier
`voicera_mono_repository` into the current monorepo. It is a restructure rather
than an increment: services were renamed, the data store was replaced, and
several subsystems are new.

### Added

- **Evals run lifecycle (RN-1)** (`apps/evals/runs/lifecycle.py`) — `create_run`
  saves a run awaiting confirmation, with its code, config, scenario, model and
  prompt versions, seeds and target snapshots, and returns the pre-run summary.
  `finish_run`, `stop_run` and `fail_run` end it; a run already stopped, for
  example by the call limit, keeps its reason. No CLI or route yet.
- **Evals external-call log (FN-8, X-R17)** (`apps/evals/common/extcall_log.py`,
  `apps/evals/common/storage.py`, `apps/evals/common/target_client.py`) — logs
  every external call's service, data type, byte sizes, start time, duration and
  status to `eval_extcalls` (never headers, bodies or URLs), and purges entries
  by age via `python -m apps.evals purge`.
- **Access audit log** (`apps/api/app/services/eventlog`, `GET /api/v1/events`) —
  records each view and download of call recordings and transcripts, including
  those bundled in the OBD report ZIP. Admins can filter and export events from
  the Audit log page and a per-call Activity tab. Events name the call's agent
  and campaign, and can be filtered by any related resource
  (`?resource=agent:<id>`). Artifact routes accept
  `?mode=view|download`. Events are retained for at least 365 days
  (`EVENTLOG_RETENTION_DAYS`).
- **PII redaction for transcripts, logs and the test panel**
  (`apps/runtime/services/privacy`) — opt-in with `PII_REDACTION_ENABLED`.
  Replaces phone, Aadhaar, PAN, card, email, date of birth, OTP and long
  account numbers with one generic placeholder, `[REDACTED_TEXT]` (so redacted
  text does not reveal what kind of detail was removed), before a transcript is
  stored, in every runtime log line, and in the live transcript the browser
  test panel receives. Numbers spoken as words are read as digits (English,
  Hindi and Kannada in full, digits 0–9 in eight more Indian languages), and the
  stored transcript is redacted with the whole call as context, so a number
  split over two turns or repeated in part is caught (VE-122, VE-221). English
  number words that speech recognition writes in Devanagari or Kannada script
  on Hindi, Marathi and Kannada calls (`नाइन एट सेवन ...`, `फिफ्टीन ट्वेल्व
  ट्वेंटी ट्वेंटी वन`) are read as digits too, and a spoken email whose "at"
  was dropped is redacted when the agent asked for an email (VE-221 retest).
  The email patterns no longer backtrack inside words, so redacting a long
  Kannada or Hindi line takes about 2 ms instead of up to 140 ms (PR #301
  review).
- **Call recording switch and PII muting in recordings** (#243) —
  `CALL_RECORDING_ENABLED=false` turns call recording off: no system recording
  and no carrier recording. With `PII_REDACTION_ENABLED=true`, every caller
  utterance and agent sentence that had something redacted in the transcript
  is replaced with a quiet tone in the stored recording before it is uploaded,
  and carrier recordings are not started or stored.
- **Recording muting with word-timestamp TTS** (PR #271 review) — with
  Cartesia and ElevenLabs, which send one text frame per word as the word
  starts, each word is now muted from its own start to the next word's start.
  Before, each word's mute covered the previous word, leaving the end of a
  number audible. Every call-end step now runs even if an earlier one fails,
  and failures are logged; the recording is not stored if the transcript could
  not be redacted.
- **PII redaction follow-ups** (PR #270 review) — phone numbers typed with
  commas or in 3-3-4, 4-3-3 and pair groupings are redacted, and any other
  grouping when a phone or number is mentioned, including a number split over
  two turns. Prices and quantities (`two thousand four hundred rupees`,
  `दो हज़ार चार सौ रुपये`, `पांच छह सात आठ नौ दस किलो`) and years
  (`twenty twenty five`) are no longer partly redacted. Exception tracebacks in
  the runtime logs are redacted too.
- **Encryption at rest for call recordings and transcripts** — opt-in with
  `MINIO_ENCRYPTION=sse-s3` and `MINIO_KMS_SECRET_KEY`. The runtime verifies
  encryption at startup.
- **Maya 2 Native in the TTS slot** (`model-server/tts/maya2-native`, provider
  `maya2_native`) — Maya Research's 12-language, 20-voice streaming TTS on
  OpenAI's `/v1/audio/speech`. Wraps upstream's own OpenAI-compatible server and
  continuous-batching engine (pinned commit) and adds only the slot contract:
  `X-Audio-Format`, `pcm` by default, `or` for Odia (legacy `od` still aliased),
  OpenAI voice names mapped to a fixed default voice. The provider sends
  `language` on every request, since the script cannot tell Marathi from Hindi.
  Not yet run on hardware.
- **Provider registry** (`apps/providers`) — a self-describing catalogue of STT,
  TTS, and LLM vendors. Providers register themselves with decorators; a
  discriminated union in `factory.py` and a readable schema dump in `schema.py`
  drive the `/configuration/*` endpoints, so adding a vendor never means editing
  a central if/elif chain. 22 cloud vendors, the Bhashini (STT/TTS) and MahaVISTAAR
  (LLM) adapters, and local providers — `indic_orpheus`, `rumik_oss`,
  `indic_parler`, `indic_mio`, `higgs_tts` and `maya2_native` (TTS),
  `indic_nemotron`, `indic_conformer` and
  `indic_transcribe` (STT) — reached through the model
  server gateway instead of stored credentials. MahaVISTAAR and its Bharat Vistaar variant detect their own
  "goodbye" end-of-call signal in streamed LLM text, strip it before TTS speaks
  the chunk, and end the pipeline — a provider-specific mechanism alongside the
  config-driven `automatic_call_ending`.
- **Provider credentials** (`ProviderAuth`) — provider-level credentials stored
  per organisation and Fernet-encrypted at rest with
  `PROVIDER_AUTH_ENCRYPTION_KEY`. Members see secrets masked; only secret fields
  are stored.
- **Outbound campaigns** — CSV upload and source sync, an event-driven
  orchestrator on Redis pub/sub, ARQ batch execution, a from-number pool,
  configurable retry policy, calling-hour schedules, a circuit breaker that
  pauses a campaign when the failure rate crosses a threshold, progress
  reporting, and redial.
- **Call concurrency and rate limiting** — organisation- and campaign-scoped
  slots held in Redis, acquired through atomic Lua scripts, with stale-slot
  reclamation.
- **Redis-backed job queue** — an ARQ worker and a campaign orchestrator, both
  built from the API image and distinguished only by their command.
- **Plivo telephony provider**, alongside Vobiz, behind a provider-agnostic
  registry that dispatches clients, answer XML, and frame serializers.
- **Model server** — every self-hosted model behind one gateway on `:8100`, with
  three fixed slots (STT, TTS, LLM) filled by model folders named in `.env`.
  Ships `indic-conformer` and `indic-transcribe` for STT, `indic-parler`,
  `orpheus`, `indic-mio` and `higgs-tts-3` for TTS, and `qwen3.5-4b` for LLM. The
  `indic_orpheus` provider catalog moved to Orpheus's v2 voice roster — 24
  languages (up from 17) and a new set of lowercase style names replacing the
  old all-caps ones, default style `news`.
- **Higgs TTS 3** (`tts/higgs-tts-3`, `higgs_tts` provider) — Boson AI's 4B
  TTS, served by an SGLang-Omni sidecar behind a torch-free adapter that owns
  the OpenAI contract: five reference-clip voices (the Rasa speakers indic-mio
  uses), `instructions` limited to the model's fixed control tags (free text is
  a 400), `speed` as a speed tag rather than a pitch-shifting resample, every
  OpenAI format but `aac`, and SSE. 13 languages. Non-commercial licence.
  Not yet run on hardware, and the voices' clips still have to be fetched once
  from the gated Rasa dataset and committed.
- **Real-time transcription** — both STT models standardised on `WS /v1/realtime`
  with incremental partial transcripts.
- **Knowledge base (RAG)** — PDF ingestion, chunking, embeddings, and per-org
  Chroma collections, retrievable as an LLM tool or as prepended context.
- **Call artifacts** — transcripts and recordings written to MinIO at call end,
  referenced by `minio://` URIs on the call log and served through authenticated
  API proxy routes.
- **Web call registration** — browser websocket sessions now get a
  `call_type: web` CallLog, so they produce transcripts and recordings under the
  same MinIO paths as telephony calls. The runtime registers one on connect via
  `POST /api/v1/calls/web`, or reuses a `call_id` passed on the WebSocket URL.
- **Agent behaviour controls** — hold messages, user-online detection, idle
  handling, barge-in tuning, and automatic call ending via an LLM tool.
- **Custom variables** in agent configuration, substituted into prompts.
- **Inbound call registration** with idempotent handling of repeated provider
  callbacks, plus number backfill for unknown callers.
- **Call log pagination and organisation filtering.**
- **Documentation** — Mintlify source under `docs/`, with site navigation in
  `docs.json` at the repository root. A hosted docs site is not published yet.
- **Dashboard** — a Next.js web console (`frontend/`) added to the Compose
  stack as the `frontend` service, port `3000`.
- **Evals CI checks** (CP-8) — the `tests` workflow runs the `apps/evals` suite
  on Python 3.11, and the `standards` workflow validates the evals app's
  OpenAPI 3.1 document. `apps/evals/tests/test_import_boundary.py` enforces the
  evals dependency rule: `apps/evals` imports only itself, `apps.providers`,
  `apps.storage`, `apps.telephony` and three runtime modules, and nothing else under `apps/`
  imports `apps.evals`.
- **Evals contracts** (FN-1) — the `apps/evals` data models are replaced with the
  Release 1 Technical Spec's Contracts tab (target, run, scenario, test call,
  frame log, turn trace, rule result, word time, rubric, judge verdict, finding), with JSON Schema
  files and samples. The scorer, analysis and suite skeletons are removed.
- **Evals config** (FN-2) — a loader for `apps/evals` limits, thresholds and the
  target allow-list from YAML files in `config/`, with a config version that
  changes with any edit and a code version from `GIT_SHA` or git. The allow-list
  starts empty, so nothing can be called until an entry is added.
- **Evals storage** (FN-4) — run, call and finding records and call files, with `python -m apps.evals purge` deleting runs past `retention_days`.
- **Evals target client** (FN-3) — `apps/evals` gets a client for a target VoicEra
  API (agent, web call, call record, transcript, metrics, recording) with
  timeouts and retries from `config/limits.yaml`. The bearer token is read from a
  new `voicera_target` provider-auth entry, which `/auth/catalog` does not list,
  and never appears in errors or logs.
- Make targets for evals hands-on testing (`evals-test`, `evals-smoke`,
  `evals-target-local`, `evals-target-staging`).
- `make evals-setup` creates the Python 3.11 venvs; evals targets default to
  them and say so when missing; the target tools stop with one line instead of
  a traceback.
- **Evals safety** (FN-7) — `apps/evals/common/safety.py` checks targets against
  the allow-list and `allow_production` (before any token is read), builds the
  pre-run summary, confirms runs (`awaiting_confirmation` → `running`), and
  enforces per-instance concurrency (`InstanceSlots`), per-run call limits with
  a saved `stop_reason` (`CallLimiter`), and per-call duration caps.
- **Evals per-target tokens** — target tokens are stored per target as
  `voicera_target.<target_id>`; `TargetClient` refuses a `token_ref` that does
  not match the target.
- **Mask `voicera_target.*` for every caller** — `POST /api/v1/auth` and
  `GET /api/v1/auth/{provider}` return `voicera_target.*` tokens masked for
  every caller (including admins and bot JWTs); full credentials are read only
  via `GET /api/v1/auth/internal/{provider}` (`X-API-Key`).
- TargetClient.open() fetches the agent and refuses non-websocket agents, other orgs and a mismatched agent_id (#338 review)
- Targets come from the owner's allow-list; runs name them by target_id and confirm production with Run.allow_production (#338 review)
- CallLimiter counts calls on the run record (calls_made), so max_calls_per_run survives a restart (#338 review)

### Changed

- **Data store: MongoDB replaced by FerretDB 2.7** on PostgreSQL with the
  DocumentDB extension. The MongoDB wire protocol is unchanged, so `pymongo`
  still works, but the host port is now `27018` (`27017` inside the container)
  and `MONGODB_AUTH_SOURCE` must be empty.
- **Services renamed and restructured** — `voicera_backend` became `apps/api`,
  and `voice_2_voice_server` became `apps/runtime`.
- **Configuration consolidated** into a single root `.env`, replacing the
  per-service environment files. The model server keeps its own `model-server/.env`.
- **Voice pipeline decomposed** from one module into composable pieces —
  `pipeline`, `factory`, `config`, `lifecycle`, `hold`, `idle`, `call_ending`,
  `audio`, `runners`, and event handlers.
- **Telephony extracted** into `apps/telephony`, shared by the API and the
  runtime, with per-provider modules and no provider branching in the facades.
- **Provider configuration unified** — separate Auth, Settings, and Config
  layers per vendor, with `UserConfig` renamed to `AgentConfig`.
- **Container and volume naming** standardised on the `voicera_oss_*` prefix.
- **Runnable scripts consolidated** into `scripts/`, all invoked from the
  repository root, with a `Makefile` in front of them (`make application-up`,
  `make model-server-setup`, etc.). The model server's own `setup.sh`/`stop.sh`
  moved out of `model-server/` to `scripts/start-model-server.sh` and
  `scripts/stop-model-server.sh`; the root `start_docker.sh`/`stop_services.sh`
  were renamed to `start-application-services.sh`/`stop-application-services.sh`.

### Removed

- The three separate AI4Bharat and LLM server deployments, replaced by the
  single slot-based model server.
- The Integrations credential model, replaced by `ProviderAuth`.
- Hugging Face and MiniMax provider implementations.

### Fixed

- **Evals target client call ID checks** (`apps/evals/common/target_client.py`,
  `apps/evals/tools/target_local.py`, `apps/evals/tools/target_staging.py`) —
  `TargetClient` now rejects non-UUID `call_id` values before sending any
  request (preventing path injection), adds `require_call` with a clear
  wrong-target 404 message, and the target tools check `CALL_ID` on the target
  before registering a web call.
- **Evals safety, target client, and tools** — `CallLimiter` now refuses calls
  unless the run is `running`, `InstanceSlots` rejects use across event loops,
  `TargetClient` wraps non-JSON 2xx responses as `TargetApiError` without
  echoing the body, and the target tools stop rather than overwriting or
  deleting an existing `voicera_target` credential.

### Known gaps

- No tagged release, and no CI.
- A real call through the runtime to a self-hosted model server has not been
  verified end to end. The LLM slot has never been built or started, and has
  no `apps/providers/local/` provider wiring it up yet — a self-hosted LLM
  still requires routing a cloud `openai` config through a custom `base_url`.
- `call_timeout_seconds` and `language.secondary` are accepted by the API but
  not read by the runtime.
- The campaign orchestrator cannot run with more than one replica.

[Unreleased]: https://github.com/COSS-India/voicera/commits/dev
