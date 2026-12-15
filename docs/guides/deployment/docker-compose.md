---
title: Docker Compose
description: The reference Compose stack, service by service.
---

`docker-compose.yaml` at the repository root is the reference deployment: core app containers, one selected object-storage backend, volumes, and one network. Bundled stores live in the same file behind Compose profiles (`local-minio`, `local-rustfs`, `local-seaweedfs`, `local-ceph`); `STORAGE_PROVIDER=s3` uses an external bucket with no storage container. This page explains each part and how to change it.

<Warning>
This stack is built for evaluation and development. It bind-mounts source, runs the API with `--reload`, allows all CORS origins, and ships default passwords. Read [Production deployment](./production.md) before exposing it.
</Warning>

## Starting

```bash
make application-up
# or pick a backend explicitly:
STORAGE_PROVIDER=rustfs make application-up
# or use an external S3 bucket:
STORAGE_PROVIDER=s3 S3_BUCKET=my-prod-bucket make application-up
```

Use `make application-up` rather than a bare `docker compose up`. The start script selects `STORAGE_PROVIDER` and runs `docker-compose.yaml` with the matching Compose profile (`local-minio`, `local-rustfs`, `local-seaweedfs`, `local-ceph`) or on its own for `s3`. A bare `up` against a fresh checkout "will fail or come up misconfigured" — services declare `${SECRET_KEY:?...}` and abort without it.

## The map

```mermaid
flowchart TB
  subgraph net ["app-network"]
    PG["postgres"]
    FDB["ferretdb<br/>alias: mongodb"]
    API["api :8000"]
    RT["runtime :7860"]
    ARQ["arq-worker"]
    ORCH["campaign-orchestrator"]
    FE["frontend :3000"]
    RD["redis"]
    OS["minio / object-storage<br/>alias: object-storage"]
    INIT["minio-init / object-storage-init<br/>runs once"]
  end

  subgraph vols ["volumes — voicera_oss_*"]
    direction LR
    VPG[("ferretdb_postgres_data")]
    VOS[("provider data volume")]
    VCH[("chroma_data")]
    VRD[("redis_data")]
  end

  PG --> VPG
  OS --> VOS
  API --> VCH
  RD --> VRD

  FDB --> PG
  FE --> API
  API --> FDB
  API --> RD
  API --> OS
  ARQ --> FDB
  ARQ --> RD
  ORCH --> FDB
  ORCH --> RD
  RT --> API
  RT --> OS
  INIT --> OS
```

## Services

| Service | Image or build | Published | Command |
| --- | --- | --- | --- |
| `postgres` | `ghcr.io/ferretdb/postgres-documentdb:17-0.107.0-ferretdb-2.7.0` | — | default |
| `ferretdb` | `ghcr.io/ferretdb/ferretdb:2.7.0` | `27018:27017` | default |
| `api` | `apps/api/Dockerfile` | `8000:8000` | `uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload` |
| `runtime` | `apps/runtime/Dockerfile` | `7860:7860` | default |
| `arq-worker` | `apps/api/Dockerfile` | — | `python -m arq app.tasks.arq.WorkerSettings` |
| `campaign-orchestrator` | `apps/api/Dockerfile` | — | `python -m app.services.campaign.campaign_orchestrator` |
| `frontend` | `frontend/Dockerfile` | `3000:3000` | `npm run start` |
| `redis` | `redis:7` | — | `redis-server --requirepass ...` |
| `minio` | `pgsty/silo` (profile `local-minio`) | S3 on host `:9000`, console `:9001` | `server /data` |
| `minio-init` | `pgsty/mc` (profile `local-minio`) | — | creates buckets, exits |
| `rustfs` / `seaweedfs` / `ceph` | profile `local-rustfs` / `local-seaweedfs` / `local-ceph` | S3 on host `:9000` (mapped) | provider-specific |
| `*-init` | `mc` or provider CLI | — | creates buckets, exits |

Three services build from **one image** (`apps/api/Dockerfile`) and differ only by `command`. See [Workers and orchestrator](../../developer/services/workers.md).

<Note>
`minio-init` / `rustfs-init` / `seaweedfs-init` / `ceph-init` exiting with code 0 is correct — it creates the buckets and stops. It is not a crash.
</Note>

## Volumes

| Volume | Holds | Losing it means |
| --- | --- | --- |
| `voicera_oss_ferretdb_postgres_data` | All documents | Everything gone |
| `voicera_oss_minio_data` (or `rustfs` / `seaweedfs` / `ceph_*`) | Recordings, transcripts, CSVs | Call artifacts gone |
| `voicera_oss_chroma_data` | RAG vectors | Re-ingest documents |
| `voicera_oss_redis_data` | Queue, events, slots | Safe to lose; in-flight batches interrupted |

<Warning>
`docker compose down -v` deletes all four at once. Back up before running it — see [Daily operations](../operator/operations.md).
</Warning>

## Network and the mongodb alias

One bridge network, `app-network`. The `ferretdb` service publishes the alias `mongodb`, so in-stack services connect to `mongodb:27017` and nothing refers to FerretDB by name. See [Data store](../../developer/reference/data-store.md).

## Environment precedence

Each service loads `env_file: .env`, then applies its own `environment:` block — **and `environment:` wins**. Some values are pinned there deliberately, because the in-network address differs from the host one:

| Variable | In `.env` | Forced in Compose |
| --- | --- | --- |
| `MONGODB_HOST` | `localhost` | `mongodb` |
| `MONGODB_PORT` | `27018` | `27017` |
| `API_BASE_URL` | `http://localhost:8000/api/v1` | `http://api:8000/api/v1` |
| `S3_ENDPOINT` | `localhost:9000` | `object-storage:9000` (empty for `STORAGE_PROVIDER=s3`) |

Editing these in `.env` has no effect inside the stack. That is intended.

<Note>
`DEBUG` is deliberately **not** interpolated into `environment:`. The compose file explains why: host shells often export `DEBUG=release`, which would override the boolean `False` from `.env`. It reaches containers through `env_file` only — so do not add `DEBUG: "${DEBUG}"`.
</Note>

These variables have no default and abort the run if unset: `SECRET_KEY` on `api`, `arq-worker`, and `campaign-orchestrator`, and the passwords `MONGODB_PASSWORD` and `REDIS_PASSWORD` on every service that uses them. The start script generates `S3_SECRET_KEY` for bundled storage providers.

## Healthchecks and start order

| Service | Gate |
| --- | --- |
| `ferretdb` | waits for `postgres` **healthy** (`pg_isready`) |
| `api` | waits for `ferretdb` **started**, `redis` **healthy** |
| `arq-worker` | waits for `ferretdb` started, `redis` healthy, `api` started |
| `campaign-orchestrator` | waits for `ferretdb` started, `redis` healthy |
| `runtime` | waits for `api` started, and for `minio` **healthy** when the `local-minio` profile is on |

<Note>
`api` waits for FerretDB only to *start*, not to be ready. On a cold first boot it can attempt a query too early and log a connection error. `restart: unless-stopped` recovers it within seconds.
</Note>

## Overriding ports

Every published port reads from `.env`:

```bash
API_HOST_PORT=8080
RUNTIME_HOST_PORT=7870
FERRETDB_HOST_PORT=27019
S3_API_PORT=9010
S3_CONSOLE_PORT=9011
```

Container-side ports do not change. See [Ports and defaults](../../developer/reference/ports-and-defaults.md).

## Logs

Every service uses `json-file` with `max-size: 10m` and `max-file: 3` — about 30 MB per container, so logs cannot fill the disk.

```bash
docker compose logs -f api runtime
docker compose logs campaign-orchestrator --tail 100
```

## Common operations

```bash
# Status
make application-ps

# Restart one service after an .env change
docker compose up -d --force-recreate api

# Rebuild after a code change
docker compose up -d --build api runtime

# Stop, keep data
make application-down

# Stop and DELETE ALL DATA
make application-down ARGS="-- -v"
```

## Related

* [Production deployment](./production.md)
* [Security hardening](./security-hardening.md)
* [Services overview](../../developer/services/index.md)
* [Environment variables](../../developer/reference/environment-variables.md)
