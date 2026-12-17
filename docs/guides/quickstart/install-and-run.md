---
title: Install and run
description: Clone the repository, start the Docker stack, and verify every service is healthy.
---

From empty terminal to your first live call, in five steps. Complete the [prerequisites](./prerequisites.md) first.

## 1. Clone

```bash
git clone https://github.com/COSS-India/VoicEra.git
cd VoicEra
```

## 2. Start

```bash
make application-up
```

`make application-up` (which wraps `./scripts/start-application-services.sh`) must run from the repository root. It:

1. Creates `.env` from `.env.example` if missing.
2. Selects `STORAGE_PROVIDER` (`minio` / `rustfs` / `seaweedfs` / `ceph`) — prompts when unset; override with `STORAGE_PROVIDER=rustfs make application-up`.
3. Generates `SECRET_KEY` and `INTERNAL_API_KEY` if either is blank.
4. Generates `PROVIDER_AUTH_ENCRYPTION_KEY` (a Fernet key) if blank.
5. Generates object-storage credentials and wires `S3_ENDPOINT` (or, for `STORAGE_PROVIDER=s3`, asks for `S3_BUCKET` and uses AWS).
6. Prints the URLs it is about to expose, and asks to confirm.
7. Runs `docker compose -f docker-compose.yaml --profile local-<provider> up --build -d` (or without a profile for `s3`).

Existing values are never overwritten — rerunning is safe.

<Warning>
Do not start with a bare `docker compose up` on a fresh checkout. Three services declare `${SECRET_KEY:?...}`, so Compose aborts without it. `make application-up` exists to generate these secrets.
</Warning>

The first build pulls images and compiles dependencies — expect several minutes. Subsequent starts are fast.

To skip the prompt, pipe from a non-interactive shell, or pass extra Compose arguments after `--`:

```bash
make application-up ARGS="-- --no-build"
```

## 3. What came up

```bash
make application-ps
```

Core containers plus one object-storage backend:

| Container | Purpose | Published |
| --- | --- | --- |
| `voicera_oss_postgres` | Storage engine behind FerretDB | No |
| `voicera_oss_ferretdb` | MongoDB wire protocol | `27018` |
| `voicera_oss_api` | REST API | `8000` |
| `voicera_oss_runtime` | Voice pipeline | `7860` |
| `voicera_oss_arq_worker` | Campaign batches | No |
| `voicera_oss_campaign_orchestrator` | Campaign scheduling | No |
| `voicera_oss_redis` | Queue, events, concurrency | No |
| `voicera_oss_minio` / `_rustfs` / `_seaweedfs` / `_ceph` | S3 object storage (`STORAGE_PROVIDER`) | `9000` (+ console when applicable) |
| `voicera_oss_object_storage_init` | One-shot bucket creation, then exits | No |
| `voicera_oss_frontend` | The web dashboard | `3000` |

`object-storage-init` exiting with code 0 is correct — it creates the buckets and stops.

## 4. Verify

```bash
curl -s localhost:8000/health
```

<Note>
A healthy API returns `{"status": "ok", "database": "up"}` — nothing to run here, just what to expect in the response body.
</Note>

```bash
curl -s localhost:7860/health
```

<Warning>
`/health` returns HTTP **200 even when the database is down** — check the body, not the status code. See [Daily operations](../operator/operations.md#health-endpoints) for every endpoint and response shape.
</Warning>

If both commands returned a body containing `"status": "ok"` (API) and a `200` (runtime), the stack is healthy — you're clear to continue. If either hangs or refuses the connection, see [Common issues](../troubleshooting/common-issues.md) before going further.

Open the dashboard at [http://localhost:3000](http://localhost:3000), or drive the API directly from the interactive console at [http://localhost:8000/docs](http://localhost:8000/docs).

| What | Where |
| --- | --- |
| Dashboard | `http://localhost:3000` |
| API | `http://localhost:8000` |
| OpenAPI console | `http://localhost:8000/docs` |
| ReDoc | `http://localhost:8000/redoc` |
| Runtime | `http://localhost:7860` |
| MinIO console | `http://localhost:9001` — `S3_ACCESS_KEY` / `S3_SECRET_KEY` from `.env` |
| FerretDB | `mongodb://admin:<MONGODB_PASSWORD>@localhost:27018/voicera` |

## 5. Create the first user

There is no seeded account. Signup creates a user, an organisation, and makes you its `super_admin`:

Edit the email, password, name, and org below, then run it — `jq` pulls the `access_token` straight into `$TOKEN`, no copy-paste. If signup fails (duplicate email, weak password, ...), `$TOKEN` stays empty instead of silently becoming the literal string `null`, and the real error prints:

```bash
RESPONSE=$(curl -s -X POST http://localhost:8000/api/v1/users/signup \
  -H "Content-Type: application/json" \
  -d '{
    "email": "<EMAIL-ID>",
    "password": "<PASSWORD>",
    "full_name": "<USER NAME FULL>",
    "organisation_name": "<ORG NAME>"
  }')

export TOKEN=$(echo "$RESPONSE" | jq -r '.access_token // empty')

if [ -z "$TOKEN" ]; then
  echo "Signup failed:"
  echo "$RESPONSE" | jq .
fi
```

Verify it worked:

```bash
echo "$TOKEN"
```

An empty line means signup failed — check the error printed above. Otherwise, confirm the token is valid:

```bash
curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/api/v1/users/me
```

Tokens expire after 120 minutes by default.

## Logs

```bash
docker compose logs -f api runtime
docker compose logs runtime --tail 100
```

Logs rotate at 10 MB with three files kept per container.

## Stop and reset

```bash
make application-down
```

That is `docker compose down` — containers stop, data survives.

<Warning>
`make application-down ARGS="-- -v"` (or `docker compose down -v`) also deletes the volumes: your database, recordings, RAG vectors, and queue. There is no undo. Back up first — see [Daily operations](../operator/operations.md).
</Warning>

## Running the API on your host instead

Useful for development with hot reload:

```bash
docker compose -f docker-compose.yaml up postgres ferretdb
```

Then, in `apps/api`:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Point `.env` at the published database port — `MONGODB_HOST=localhost`, `MONGODB_PORT=27018`. See [Local setup](../../developer/guides/local-setup.md).

## Troubleshooting

| Symptom | Page |
| --- | --- |
| `SECRET_KEY must be set` | [Common issues](../troubleshooting/common-issues.md) |
| Port already in use | [Ports and defaults](../../developer/reference/ports-and-defaults.md) |
| Database connection errors on first boot | [Common issues](../troubleshooting/common-issues.md) |

## Next

* [Create your first agent](../dashboard/create-an-agent.md) — no terminal required from here on
* [Recipes](../../api-reference/recipes.md) — the same tasks over `curl`
