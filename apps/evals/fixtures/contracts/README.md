# Contract samples

One valid sample of each contract in `apps/evals/contracts/`, checked by `apps/evals/tests/contracts/`.

| File | Contract |
| :--- | :--- |
| `target.json` | `Target` |
| `run.json` | `Run` |
| `scenario.yaml` | `Scenario`, scripted |
| `scenario_simulated.yaml` | `Scenario`, simulated caller (not a separate schema) |
| `scenario_simulated_bank.yaml` | `Scenario`, simulated caller in another domain (not a separate schema) |
| `test_call.json` | `TestCall` |
| `frame_log_line.jsonl` | `FrameLogLine`, two lines of `frames.jsonl` |
| `turn_trace.json` | `TurnTrace` |
| `rule_result.json` | `RuleResult` |
| `word_time.json` | `WordTime` |
| `rubric.json` | `Rubric` |
| `judge_verdict.json` | `JudgeVerdict` |
| `finding.json` | `Finding` |

Each file is a standalone example of its format. They reuse ids such as `run_001` and `call_789` for readability, but they do not describe one consistent run.

All data here is synthetic. When a contract changes, update its sample in the same pull request.
