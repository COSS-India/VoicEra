---
title: Overview
description: The deployable units of VoicEra and which Python package each one runs.
---

VoicEra ships as ten containers defined in `docker-compose.yaml`. This page maps each container to the code it runs, the port it listens on, and the order it starts in. Read it before you scale, restart, or debug a single piece of the stack.

<Note>
For the layered picture — system context, containers, and the internals of the API and the runtime — see [Architecture](/docs/guides/concepts/architecture). This page is the operator's index of the same set.
</Note>

## Containers versus packages

Containers and Python packages are not one to one. `apps/api` is a **single** package that runs as **three** containers. All three build from `apps/api/Dockerfile`, share the same image, mount the same code, and differ only in their `command`.

| Container | Builds from | Command | Port | Purpose |
| --- | --- | --- | --- | --- |
| `postgres` | `ghcr.io/ferretdb/postgres-documentdb:17-0.107.0-ferretdb-2.7.0` | image default | none published | Storage engine behind FerretDB. |
| `ferretdb` | `ghcr.io/ferretdb/ferretdb:2.7.0` | image default | `27018` host → `27017` container | MongoDB wire protocol over PostgreSQL. Network alias `mongodb`. |
| `api` | `apps/api/Dockerfile` | `uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` | `8000` | The [REST API](/docs/developer/services/api) — auth, agents, campaigns, RAG, telephony provisioning. |
| `object-storage` | from `deploy/storage/docker-compose.<STORAGE_PROVIDER>.yaml` | provider-specific | S3 API (host `:9000`) | S3-compatible store (MinIO, RustFS, SeaweedFS, or Ceph demo). |
| `object-storage-init` | `mc` or provider CLI | create buckets | none | One-shot job that creates the calls + TTS preview buckets, then exits. |
| `redis` | `redis:7` | `redis-server --requirepass ${REDIS_PASSWORD}` | none published | ARQ job queue, campaign event bus, concurrency slots and rate limits. |
| `arq-worker` | `apps/api/Dockerfile` | `python -m arq app.tasks.arq.WorkerSettings` | none | Runs campaign batches and source syncs. See [Workers and orchestrator](/docs/developer/services/workers). |
| `campaign-orchestrator` | `apps/api/Dockerfile` | `python -m app.services.campaign.campaign_orchestrator` | none | Schedules the next batch and detects campaign completion. |
| `runtime` | `apps/runtime/Dockerfile` | image `CMD` (uvicorn on `:7860`) | `7860` | The [voice runtime](/docs/developer/services/runtime) — answer webhook and Pipecat pipeline. |
| `frontend` | `frontend/Dockerfile` | `npm run start` | `3000` | The [dashboard](/docs/developer/frontend) — the web console. Runs a production Next.js build, proxying `/api/v1` to `api` server-side. |

Two more packages are libraries, not containers. `apps/providers` and `apps/telephony` are copied into both images and imported:

| Package | Copied into | Used by |
| --- | --- | --- |
| [`apps/providers`](/docs/developer/services/providers) | `api`, `runtime` | API builds provider catalogs; runtime builds live STT, TTS, and LLM services. |
| [`apps/telephony`](/docs/developer/services/telephony) | `api`, `runtime` | API provisions applications and numbers; runtime builds answer XML and frame serializers. |

Container names carry the `voicera_oss_` prefix (`voicera_oss_api`, `voicera_oss_arq_worker`, and so on), as do the four volumes.

## Ports

Only five containers publish a host port. Everything else is reachable on the `app-network` bridge by service name.

| Service | Host port | Container port | Override with |
| --- | --- | --- | --- |
| `frontend` | 3000 | 3000 | `FRONTEND_HOST_PORT` |
| `api` | 8000 | 8000 | `API_HOST_PORT` |
| `runtime` | 7860 | 7860 | `RUNTIME_HOST_PORT` |
| `ferretdb` | 27018 | 27017 | `FERRETDB_HOST_PORT` |
| `minio` / `object-storage` | 9000 / 9001 | provider S3 port | `S3_API_PORT` / `S3_CONSOLE_PORT` |

The full table, including model-server ports, is in [Ports and defaults](/docs/developer/reference/ports-and-defaults).

## Start-up order

`depends_on` in `docker-compose.yaml` (plus the storage overlay) defines this graph. `postgres`, `redis`, and `object-storage` gate on a healthcheck (`condition: service_healthy`); every other edge gates on `condition: service_started`, which only waits for the process to launch, not to be ready.

```mermaid
flowchart LR
  PG["postgres<br/>healthy"] --> FDB["ferretdb"]
  FDB --> API["api<br/>:8000"]
  REDIS["redis<br/>healthy"] --> API
  FDB --> ARQ["arq-worker"]
  REDIS --> ARQ
  API --> ARQ
  FDB --> ORCH["campaign-orchestrator"]
  REDIS --> ORCH
  API --> RT["runtime<br/>:7860"]
  API --> FE["frontend<br/>:3000"]
  OS["object-storage<br/>healthy"] --> RT
  OS --> INIT["object-storage-init"]
```

<Note>
`api` waits for `ferretdb` to *start*, not to accept connections, and `ferretdb` itself only waits for `postgres` to pass `pg_isready`. On a cold first boot the API can come up before FerretDB serves queries and log a connection failure. `restart: unless-stopped` recovers it. If a container is stuck restarting, see [Deployment troubleshooting](/docs/guides/troubleshooting/deployment).
</Note>

## Who talks to whom

| From | To | Over | For |
| --- | --- | --- | --- |
| `api` | `ferretdb` | MongoDB wire protocol | All documents — users, agents, calls, campaigns. |
| `api` | `redis` | `REDIS_URL` | Enqueue ARQ jobs, publish campaign events, hold concurrency slots. |
| `api` | `object-storage` | S3 | Serve recordings and transcripts through proxy routes. |
| `api` | Chroma volume | local filesystem | Per-organisation RAG vector store at `/app/app/rag/chroma_data`. |
| `arq-worker` | `redis` | ARQ queue | Pull jobs, publish batch results. |
| `arq-worker` | `ferretdb` | MongoDB wire protocol | Read campaigns and queued runs, write state. |
| `campaign-orchestrator` | `redis` | pub/sub + ARQ | Subscribe to `campaign_events`, enqueue the next batch. |
| `runtime` | `api` | REST, `API_BASE_URL=http://api:8000/api/v1` | Fetch the agent, mint a bot JWT, patch the CallLog. |
| `runtime` | `object-storage` | S3, `S3_ENDPOINT=object-storage:<port>` (or AWS when `STORAGE_PROVIDER=s3`) | Upload `transcript.txt` and `recording.wav`. |
| Telephony provider | `runtime` | HTTPS `/answer`, then WSS | Answer the call and stream audio. |

The runtime never touches FerretDB directly. It reaches every document through the API using a bot JWT minted with `INTERNAL_API_KEY` — see [How it authenticates to the API](/docs/developer/services/runtime#how-it-authenticates-to-the-api).

## Related

* [Architecture](/docs/guides/concepts/architecture) — the C4 view of the same containers
* [Data flow](/docs/guides/concepts/data-flow) — what moves where, per scenario
* [Docker Compose](/docs/guides/deployment/docker-compose) — running and operating the stack
* [Environment variables](/docs/developer/reference/environment-variables)
