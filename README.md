<div align="center">

# 🎙️ VoicEra

**Open-source infrastructure for self-hosted, real-time voice AI.**

Build telephony agents in Indian languages — with **your infrastructure, your data, and your choice of models and carriers.**
<br>

[![Apache 2.0 License](https://img.shields.io/badge/license-Apache%202.0-111827?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-111827?style=flat-square&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Docker](https://img.shields.io/badge/docker-ready-111827?style=flat-square&logo=docker&logoColor=white)](docker-compose.yaml)
[![Docs](https://img.shields.io/badge/docs-read-111827?style=flat-square)](https://voicera.mintlify.app/docs/guides)
[![Contributions](https://img.shields.io/badge/contributions-welcome-111827?style=flat-square)](CONTRIBUTING.md)

<br>

**[Quick Start](#quick-start)** &nbsp; · &nbsp;
**[Architecture](#architecture)** &nbsp; · &nbsp;
**[Low-Resource Languages](#built-for-low-resource-languages)** &nbsp; · &nbsp;
**[Contributing](#contributing)**

</div>


## Why VoicEra?

Voice AI is increasingly powerful, but production deployments can create lock-in around **models, telephony, data, and infrastructure**.

VoicEra is an open infrastructure layer that puts those choices back with the operator.

- **Self-hosted by design** — run the platform on infrastructure you control.
- **Provider neutral** — swap STT, TTS, LLM, and telephony providers without rewriting the platform.
- **Data ownership** — call media, transcripts, and recordings stay in your infrastructure.
- **Public-good friendly** — Apache 2.0 licensed, transparent, forkable, and deployable without a VoicEra-managed service.
- **Composable** — use cloud APIs, local models, or a mix of both.

> **VoicEra is platform you own, not another AI vendor.**

## Quick start

> **Prerequisite:** Docker must be installed and running before you start. Launch Docker Desktop (or your Docker daemon) first — the script fails if it can't reach the Docker daemon.

```bash
git clone https://github.com/COSS-India/VoicEra.git
cd VoicEra

make application-up
```

`make application-up` (wraps `./scripts/start-application-services.sh`) creates `.env` from `.env.example` if needed, generates blank secrets, selects object storage, and starts the stack. Prefer it over a bare `docker compose up` — Compose aborts without `SECRET_KEY` and related passwords.

When `STORAGE_PROVIDER` is unset, the start script prompts:

| Provider | What runs |
|---|---|
| `minio` (default) | Local MinIO via Compose profile `local-minio` |
| `rustfs` / `seaweedfs` / `ceph` | Bundled overlay under `deploy/storage/` |
| `s3` | External bucket (e.g. AWS S3); no storage container |

Override without the menu: `STORAGE_PROVIDER=minio make application-up`.

> **Security:** Do not deploy to any internet-facing environment before rotating all secrets in `.env`. On a fresh clone the script generates `SECRET_KEY`, `INTERNAL_API_KEY`, `PROVIDER_AUTH_ENCRYPTION_KEY`, and the MongoDB, object storage, and Redis passwords automatically — but only for values left blank, so never copy a `.env` from another install. Installs created before these were blanked in `.env.example` must rotate them; see [Environment variables](docs/developer/reference/environment-variables.md).

### Object storage

The API and runtime talk to S3 through **boto3** (`S3_*` env vars; each falls back to the older `MINIO_*` name). Two buckets matter:

| Variable | Holds | Default |
|---|---|---|
| `S3_BUCKET` | Call recordings, transcripts, campaign CSVs, knowledge-base PDFs | `voicera-local-dev` |
| `TTS_PREVIEW_BUCKET` | Short voice-preview WAV cache from the agent builder | `voicera-tts-preview` |

Keep them as **separate** buckets. Preview setup applies a **7-day expiry** to `TTS_PREVIEW_BUCKET`; pointing it at `S3_BUCKET` would eventually delete call artifacts.

**Local (`minio`):** leave the defaults. Init creates both buckets and the preview lifecycle rule.

**AWS / external (`s3`):** set at least:

```bash
STORAGE_PROVIDER=s3
S3_BUCKET=<your-unique-bucket>
TTS_PREVIEW_BUCKET=<your-unique-preview-bucket>
S3_REGION=<bucket-region>
S3_ENDPOINT=                    # empty for AWS
S3_SECURE=true
S3_ACCESS_KEY=<iam-access-key>  # or leave both keys empty to use an IAM role
S3_SECRET_KEY=<iam-secret>
```

Then create and verify both buckets (preview gets the 7-day rule):

```bash
make s3-setup-bucket
# buckets already exist:  make s3-setup-bucket ARGS=--verify-only
# skip preview bucket:    make s3-setup-bucket ARGS=--no-tts
```

Once running:

| Service | URL |
|---|---|
| Dashboard | `http://localhost:3000` |
| API | `http://localhost:8000` |
| OpenAPI | `http://localhost:8000/docs` |
| Runtime | `http://localhost:7860` |
| MinIO console (`STORAGE_PROVIDER=minio`) | `http://localhost:9001` |
| FerretDB | `http://localhost:27018` |

There is no seeded admin — sign up in the dashboard (or via the API), then add STT / LLM / TTS / telephony credentials under **Integrations**.

```bash
make application-down
```

See the [documentation](https://voicera.mintlify.app/docs/guides) for production deployment and configuration, including [object storage env vars](docs/developer/reference/environment-variables.md) and [production S3 setup](docs/guides/deployment/production.md).

You bring the models and telephony account. VoicEra connects them into a deployable system.

## Architecture

```mermaid
flowchart LR
  C["Caller"] <--> T["Telephony<br/>Vobiz · Plivo"]

  T -->|"audio"| R["Voice Runtime<br/>Pipecat"]
  R <--> P["AI Providers<br/>STT · LLM · TTS"]

  U["Operator"] --> D["Dashboard"]
  D --> A["API"]
  A --> R

  A --> DB[("FerretDB<br/>PostgreSQL")]
  A --> S[("S3 object storage<br/>Media & artifacts")]
  A --> Q[("Redis")]
  Q --> W["Workers"]

  R --> S
  W --> DB
```

The platform separates **control plane** from **real-time execution**:

- **API** — agents, configuration, campaigns, authentication, and orchestration.
- **Runtime** — live call audio and model interaction.
- **Dashboard** — operator interface.
- **Workers** — asynchronous jobs and campaign execution.
- **Storage** — FerretDB/Postgres, S3-compatible object storage (local MinIO or external/AWS), and Redis.
- **Providers** — interchangeable AI and telephony integrations.

[Read the architecture guide →](https://voicera.mintlify.app/docs/guides/concepts/architecture)

## Designed for digital public infrastructure

VoicEra follows principles that matter for Digital Public Goods:

| Principle | VoicEra |
|---|---|
| **Open source** | Apache 2.0-licensed source code |
| **Self-hostable** | Deploy on infrastructure you control |
| **Interoperable** | Provider registries and defined integration contracts |
| **No platform lock-in** | Swap model and telephony providers |
| **Data sovereignty** | Operators control call data and storage |
| **Reusable** | API-driven components and provider adapters |
| **Inclusive** | First-class support for Indian languages and low-resource deployments |
| **Transparent** | Public source, documentation, and contribution process |

VoicEra is intended to be **reused, adapted, and independently operated** — including by governments, NGOs, public-interest organisations, and other open-source projects.


## Extending VoicEra

Integrations live behind stable interfaces, so adding a provider should not require changing the core runtime.

### Add an AI provider

Create a provider under:

```text
apps/providers/{cloud,adapters,local}/
```

STT, TTS, and LLM providers register through the provider registry.

[Add an AI provider →](https://voicera.mintlify.app/docs/developer/guides/adding-a-provider)

### Add a telephony provider

Implement the telephony contract under:

```text
apps/telephony/providers/
```

Existing Vobiz and Plivo integrations provide reference implementations.

[Add a telephony provider →](https://voicera.mintlify.app/docs/developer/guides/adding-a-telephony-provider)

### Run models locally

Use the optional model server to expose self-hosted STT, TTS, or LLMs through a common gateway.

```text
Agent
  ↓
VoicEra
  ↓
Model Server
  ├── STT
  ├── TTS
  └── LLM
```

## Built for low-resource languages

VoicEra is designed to make voice AI more accessible for **low-resource and underserved languages** — where commercial models, tooling, and high-quality training data are often limited.

It brings together open and interoperable integrations across speech and language technologies, including:

* **Bhashini** — Indian-language STT and TTS
* **AI4Bharat** — Indic speech and language models
* **Kenpath Vistaar** — LLM support for underserved languages
* **Cloud providers** — additional STT, TTS, and LLM options

The architecture makes it possible to combine these models, self-host them, or replace them as better language technologies emerge.

See the [provider registry](https://voicera.mintlify.app/docs/developer/reference/provider-registry) for the current list.

## Repository

```text
VoicEra/
├── apps/
│   ├── api/            FastAPI control plane
│   ├── runtime/        Pipecat real-time voice runtime
│   ├── providers/      STT · TTS · LLM integrations
│   └── telephony/      Telephony integrations
├── frontend/           Next.js dashboard
├── model-server/       Optional self-hosted model gateway
├── scripts/             Service lifecycle scripts
└── docs/                Mintlify documentation
```

## Bring your own infrastructure

VoicEra does not provide telephony accounts or AI inference.

For a real phone deployment, you need:

1. **STT, TTS, and LLM access** — cloud providers or self-hosted models.
2. **A telephony provider** — currently Vobiz or Plivo.
3. **Infrastructure** to run VoicEra and store your data.

For browser-based testing, telephony is not required.

## Documentation

- [Getting started](https://voicera.mintlify.app/docs/guides)
- [Architecture](https://voicera.mintlify.app/docs/guides/concepts/architecture)
- [Provider registry](https://voicera.mintlify.app/docs/developer/reference/provider-registry)
- [Environment variables](https://voicera.mintlify.app/docs/developer/reference/environment-variables)
- [Model server](https://voicera.mintlify.app/docs/developer/model-server)
- [Operator FAQ](https://voicera.mintlify.app/docs/guides/operator/faq)

## Contributing

VoicEra is built in the open.

```text
Use → Adapt → Integrate → Contribute
```

Before opening a pull request, read [CONTRIBUTING.md](CONTRIBUTING.md).

Security issues should be reported privately according to [SECURITY.md](SECURITY.md).

## License

VoicEra is released under the [Apache License 2.0](LICENSE).

<div align="center">

**Build voice infrastructure. Keep control.**

</div>
