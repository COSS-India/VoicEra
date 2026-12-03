# Contract samples

One valid sample of each contract in `apps/evals/contracts/`, checked by `apps/evals/tests/contracts/`.

| File | Contract |
| :--- | :--- |
| `scenario.yaml` | `Scenario` |
| `expectations.yaml` | `Expectations` |
| `target.json` | `Target` |
| `call_artifact_bundle.json` | `CallArtifactBundle` (a bundle's `manifest.json`) |
| `caller_log.jsonl` | Caller log events, one of each type |
| `finding.json` | `Finding` |
| `issue.json` | `Issue` |
| `call_result.json` | `CallResult` |
| `run.json` | `Run` |

Each file is a standalone example of its format. They reuse ids such as `call_789` for readability, but they do not describe one consistent call. For example, the caller log contains every event type, including a `caller_error` that would make a real call invalid.

All data here is synthetic. When a contract changes, update its sample in the same pull request.
