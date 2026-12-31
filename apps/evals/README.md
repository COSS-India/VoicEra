# VoicEra Evals

Places simulated calls against a VoicEra agent, checks them against rules and judge rubrics, records findings and writes a report. Evals is optional: an install that does not enable it behaves exactly as before.

> Status: foundation only. The package layout and data formats (contracts) are in place; the caller, runs, checks, findings and report are still to come.

## Layout

| Path | What it holds |
| :--- | :--- |
| `__main__.py` | Command line, `python -m apps.evals`. Only dispatches; each area adds its sub-commands from its own `cli.py` |
| `app.py` | Evals service (FastAPI, port 8100): `GET /health`, and the runs router under `/api/v1/evals` |
| `contracts/` | Shared data formats as Pydantic models, and their JSON Schema in `contracts/schema/` |
| `common/` | Service pieces: auth, secrets, storage, target client, and the config loader (`common/config.py`) |
| `common/target_client.py` | Client for a target VoicEra API (agent, web call, call record, transcript, metrics, recording). See Target API |
| `common/extcall_log.py` | External-call metadata logger (`external_call`) writing to `eval_extcalls` (X-R17). See Call log |
| `common/safety.py` | Owner-written allow-list (`allowlist.yaml`) lookup by `target_id`, `Run.allow_production` confirmation, pre-run summary, `confirm_run` (refuses allow-list drift), per-instance parallel cap and per-run call limit |
| `config/` | Limits, thresholds and the allow-list, as YAML. See Configuration |
| `caller/` | The eval caller |
| `runs/` | Orchestrator, collector, Run API (`runs/api.py`) and CLI (`runs/cli.py`) |
| `runs/scenarios.py` | Scenario loader: YAML files into validated `Scenario` records. See Scenario files |
| `report/` | Aggregation and the HTML report. |
| `fixtures/` | Synthetic test data only, never real call data. `fixtures/contracts/` has one valid sample per contract |
| `assets/` | Manifest of audio clips and models, and their fetch script. No audio in git |
| `tests/` | Tests, one folder per area |

Dependency rule: `apps/evals` may import `apps.providers`, `apps.storage`, `apps.telephony`, and from `apps.runtime` only `services/ai_service_factory.py`, `services/backend.py` and `constants.py`. Nothing outside `apps/evals` imports `apps.evals`.

## Running

From the repo root, with `PYTHONPATH` set to it:

```bash
pip install -r apps/runtime/requirements.txt -r apps/evals/requirements.lock

python -m apps.evals --help
uvicorn apps.evals.app:app --port 8100
pytest apps/evals/tests
```

Tests that call a real staging instance are marked `staging` and deselected by default. Run them with `pytest apps/evals/tests -m staging`.

`uvicorn` binds to 127.0.0.1 unless given `--host 0.0.0.0`, which the container needs.

## Hands-on testing

From the repo root:

- `make evals-setup` creates the Python 3.11 venvs (`~/.venvs/evals` and `~/.venvs/api`) with `uv`.
- `make evals-test` runs the evals and API tests and the schema check.
- `make evals-smoke` runs smoke checks for contracts, config and the target client (no network).
- `make evals-demo` runs offline demo calls against the mock agent (optional `CASE=normal|talk-over|ignored|too-short`).
- `make evals-noise` downloads the field-noise clips from `assets/manifest.yaml` and checks their checksums.
- `make evals-target-local` runs `TargetClient` against the local stack.
- `make evals-target-staging` runs `TargetClient` against staging.

Neither needs an agent ID or call ID. They use the newest websocket agent and its latest completed call. Set `AGENT_ID=...` or `CALL_ID=...` only to pick another.

The `evals-*` targets default to `~/.venvs/evals/bin/python` and `~/.venvs/api/bin/python` (matching CI); override with `PYTHON=...` / `API_PYTHON=...`.

`evals-target-*` need `make application-up`. `target_local.py` and `target_staging.py` ask for logins with hidden passwords. The staging target leaves one `in_progress` call on staging.

## Contracts

The models in `contracts/` are the only formats shared between workstreams. They come from the Release 1 Technical Spec, Contracts tab. After changing one:

1. Bump `SCHEMA_VERSION` in `contracts/common.py`.
2. Regenerate the JSON Schema: `python -m apps.evals.contracts.export`. `--check` reports stale files without writing.
3. Update the sample in `fixtures/contracts/`.

The models reject unknown fields and NaN (JSON cannot carry it).

Each change is its own pull request, reviewed by the other workstreams.

## Scenario files

A scenario is one YAML file holding one `Scenario` (`contracts/scenario.py`): ID, version, description, caller input (`turns` or `brief`), expected answer, rules and tags. `fixtures/contracts/scenario.yaml` (scripted) and `scenario_simulated.yaml` (simulated farmer) are examples. The Release 1 spec puts the versioned scenario files under `scenarios/mr/`.

`runs/scenarios.py` loads them:

- `load_scenario(path)` reads one file.
- `load_scenarios(folder)` reads every `.yaml` and `.yml` file (in any letter case) under the folder and its subfolders, and returns them by ID in path order. Symlinked subfolders are not followed.

Both raise `ScenarioError`, which names the file, the field where one is at fault, and the reason, for example `scenarios/mr/a.yaml: turns.1.start: Field required`. `load_scenarios` lists the problems of every bad file at once. It also fails on two files with the same ID (whatever their `version`), an unreadable subfolder, and a folder with no scenario files.

A repeated key is an error, and YAML merge keys (`<<`) are not supported. The loader does not check that audio clips exist.

## Target API

`common/target_client.py` (`TargetClient`) talks to a target VoicEra API under `{api_base_url}/api/v1`. `TargetClient.open(target_id, config)` resolves the target from the allow-list (`config/allowlist.yaml`) and refuses unknown ids or unconfirmed production targets before reading any token. With `run_id`, `open()` takes the target and the production confirmation from the run (and refuses if the allow-list changed since the run was created); `allow_production` is only for callers without a run. It then reads the bearer token from the provider-auth entry `voicera_target.<target_id>` (derived from `target_id` as `target.token_ref`, no `token_ref` field, field `token`) of the org named by the `EVAL_ORG_ID` environment variable. Store the token with `POST /api/v1/auth` and body `{"provider": "voicera_target.<target_id>", "auth": {"token": "..."}}` (one entry per target) in the eval instance's org. `GET /auth/<token_ref>` returns the token masked for every caller; the eval agent reads it through `GET /api/v1/auth/internal/<token_ref>?org_id=<org>` with `X-API-Key: INTERNAL_API_KEY`. Timeout and retry delays come from `config/limits.yaml` (`target_api`). `open()` also fetches the agent record and refuses it unless it is a `websocket` agent of the target's org with the target's `agent_id`; the record is kept on `client.agent`. Call IDs must be UUIDs, and the target tools check that `CALL_ID` exists on the target before registering a web call. The token never appears in errors or logs.

The staging test registers one web call on a real instance. Set `EVAL_ORG_ID` and `EVAL_STAGING_TARGET` (a `target_id` on the allow-list), then run `pytest apps/evals/tests/common/test_target_staging.py -m staging`.

## Configuration

Three files in `config/`, loaded by `common/config.py`:

- `limits.yaml`: hard limits on a run.
- `thresholds.yaml`: pass/fail thresholds and calibration targets. Each value names its PRD rule.
- `allowlist.yaml`: the agents evals may call. Nothing can be called until an entry is added.

The numbers live only in the YAML. A missing or unknown key fails the load, with the file name in the message.

To allow an agent, add an entry to `entries` in `allowlist.yaml`. The shape is in the file's header. Hosts are lower case, with the port only if the URL has one; `production` says whether the agent is a production one.

Any change to a config file, a comment included, gives a new config version. It is recorded in `Run.versions` next to the code version.

The code version is `GIT_SHA` if set, else the commit id of the checkout. Set `GIT_SHA` wherever there is no git checkout, for example in a container.

## Storage and retention

`common/storage.py` keeps runs, calls and findings in the Mongo-compatible DB (`MONGODB_*`, as in `apps/api`) and call files in the S3 bucket under `evals/{run_id}/{call_ref}/`. Run IDs, call refs and file names must match `[A-Za-z0-9][A-Za-z0-9._-]*`.

`python -m apps.evals purge [--dry-run]` deletes runs older than `retention_days` (in `thresholds.yaml`), with their calls, findings and files. A run still `running` is purged once older than retention plus the worst-case run length (`max_calls_per_run` x `max_call_s`, in `limits.yaml`), as presumed crashed. Each run is claimed (`purging`) before deletion and cannot change status after. If a purge fails the records stay and the next purge retries; the command then exits 1.

WS1 adds no route that returns results. Any WS3 route that does must use the VoicEra login (X-R20).

## Call log

`common/extcall_log.py` logs every external call (including calls without a run, where `run_id` is `null`) to `eval_extcalls` with `run_id`, `service`, `data_type`, `bytes_out`, `bytes_in`, `started_at`, `ms` and `status`. Headers, bodies and URLs are never stored (enforced at `EvalStore.log_external_call`), and `python -m apps.evals purge` deletes entries older than the retention cutoff by age.

## Safety

`common/safety.py` resolves targets from the owner-written `allowlist.yaml` by `target_id` and requires `allow_production` on the run for production entries (also called by `TargetClient.open` before reading a token). `run_summary` builds the pre-run summary, `confirm_run` is the only path that moves a run to `running` (and both refuse if the allow-list changed since the run was created), and `CallLimiter` with a process-wide `InstanceSlots` enforces the per-instance parallel cap, per-run call limit, counted on the run record so a restart cannot reset it (saving `stop_reason`), and per-call duration cap. `CallLimiter` refuses calls unless the run is `running`, checked again once a slot is free, and `InstanceSlots` is one per process, created in the service loop.

## Adding a sub-command or route

- **Sub-command:** in your area's `cli.py`, add a parser in `register(subparsers)` and set its handler with `set_defaults(handler=fn)`. `fn(args)` returns the exit code.
- **Route:** add it to `router` in your area's `api.py`. It is served under `/api/v1/evals`.

## Dependencies

`requirements.txt` lists only the evals-only dependencies, pinned to exact versions. The runtime's requirements provide FastAPI, Pydantic, httpx and Pipecat, so the caller runs the same Pipecat as the agent it calls. `requirements.lock` is the full resolved set. After editing `requirements.txt`, regenerate it from `apps/evals`:

```bash
uv pip compile requirements.txt --python-version 3.11 --universal -o requirements.lock
```

If two pull requests change the lock at once, the second to merge rebases and regenerates it.

## Run lifecycle

`runs/lifecycle.py` (RN-1) is the Python entry point for one run. It has no CLI or route yet.

1. `create_run` saves a run in `awaiting_confirmation` and returns it with the pre-run summary (targets, planned calls, limits). Planned calls are the sum of each scenario's `repeat`, times the number of targets. The run records the targets, scenario versions, code and config versions, model and prompt versions, seeds and target snapshots. The caller supplies the model and prompt versions, seeds and target snapshots; they are saved as given and not checked. Passed-in versions cannot replace `code` or `config`. It saves nothing if there are no scenarios or targets, a scenario id is repeated, a target is unknown, or a production target lacks `allow_production`.
2. `common.safety.confirm_run` moves it to `running`. `CallLimiter` then stops it at `max_calls_per_run` and saves the reason.
3. `finish_run`, `stop_run` or `fail_run` ends it. Stop and fail need a reason; a stop reason that starts with `max_calls_per_run` is saved as `stop requested: …`, so it is not read as a limit stop. A run that is already `stopped` is returned unchanged, so the first reason stays. A run not yet confirmed can be stopped or failed, not finished.
