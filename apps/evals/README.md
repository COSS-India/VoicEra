# VoicEra Evals

Places simulated calls against a VoicEra agent, scores them, groups failures into issues and writes a report. Evals is optional: an install that does not enable it behaves exactly as before.

> Status: foundation only. The package layout, data formats (contracts) and hand-over functions are in place; the caller, runs, scoring, analysis and report are still to come.

## Layout

| Path | What it holds |
| :--- | :--- |
| `__main__.py` | Command line, `python -m apps.evals`. Only dispatches; each area adds its sub-commands from its own `cli.py` |
| `app.py` | Evals service (FastAPI, port 8100): `GET /health`, and the runs and analysis routers under `/api/v1/evals` |
| `contracts/` | Shared data formats as Pydantic models, and their JSON Schema in `contracts/schema/` |
| `common/` | Service pieces: auth, secrets, storage, named targets, target client |
| `caller/` | The eval caller |
| `runs/` | Orchestrator, collector, Run API (`runs/api.py`) and CLI (`runs/cli.py`) |
| `scorers/` | Grading framework and graders. Entry point: `score_bundle` |
| `analysis/` | Failure analysis. Entry point: `analyse` |
| `report/` | Aggregation and the HTML report. Entry point: `render_report` |
| `suites/` | Suite tooling (`suites/cli.py`) and the example suite in `suites/example/` |
| `fixtures/` | Synthetic test data only, never real call data. `fixtures/contracts/` has one valid sample per contract |
| `assets/` | Manifest of audio clips and models, and their fetch script. No audio in git |
| `tests/` | Tests, one folder per area |

Dependency rule: `apps/evals` may import `apps.providers`, `apps.telephony`, and from `apps.runtime` only `services/ai_service_factory.py`, `services/backend.py` and `constants.py`. Nothing outside `apps/evals` imports `apps.evals`.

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

## Contracts

The models in `contracts/` are the only formats shared between workstreams. After changing one:

1. Bump `SCHEMA_VERSION` in `contracts/common.py` (once the contracts are signed off).
2. Regenerate the JSON Schema: `python -m apps.evals.contracts.export`. `--check` reports stale files without writing.
3. Update the sample in `fixtures/contracts/`.

The models reject unknown fields and NaN (JSON cannot carry it). Write caller log lines with `dump_caller_log_event`, so every line keeps its `type`.

Each change is its own pull request, reviewed by the other track.

## Adding a sub-command or route

- **Sub-command:** in your area's `cli.py`, add a parser in `register(subparsers)` and set its handler with `set_defaults(handler=fn)`. `fn(args)` returns the exit code.
- **Route:** add it to `router` in your area's `api.py`. It is served under `/api/v1/evals`.

## Dependencies

`requirements.txt` lists only the evals-only dependencies, pinned to exact versions. The runtime's requirements provide FastAPI, Pydantic, httpx and Pipecat, so the caller runs the same Pipecat as the agent it calls. `requirements.lock` is the full resolved set. After editing `requirements.txt`, regenerate it from `apps/evals`:

```bash
uv pip compile requirements.txt --python-version 3.11 --universal -o requirements.lock
```

If two pull requests change the lock at once, the second to merge rebases and regenerates it.
