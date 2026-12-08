# Sandbox shared telephony

On the sandbox, orgs that have not connected their own telephony can make
phone calls to their agents through one platform Plivo number
(`SANDBOX_SHARED_NUMBER`). The platform pays for those minutes, so every such
call ("platform call", `platform_telephony: true` on the call log) is bounded.
Leaving `SANDBOX_SHARED_NUMBER` empty turns all of this off.

## Limits

| Limit | Setting | Default |
|---|---|---|
| Call length (Plivo `time_limit` and runtime cap) | `SANDBOX_CALL_TIME_LIMIT_SECONDS` | 180 s |
| Ring timeout | `SANDBOX_RING_TIMEOUT_SECONDS` | 20 s |
| Phone time per org per day (resets midnight IST) | `SANDBOX_TELEPHONY_DAILY_SECONDS` | 3600 s |
| Lines across the sandbox | `SANDBOX_TELEPHONY_MAX_CONCURRENT` | 40 |
| Lines per org | `SANDBOX_ORG_PHONE_CONCURRENCY` | 6 |
| Lines shared by all campaigns | `SANDBOX_CAMPAIGN_POOL` | 30 |
| Lines per campaign (fair share cap) | `SANDBOX_CAMPAIGN_MAX_PER` | 5 |
| Running sandbox campaigns per org | `SANDBOX_MAX_ACTIVE_CAMPAIGNS` | 1 |
| Contact rows per sandbox campaign | `CAMPAIGN_MAX_ROWS` | 10 |

Only Indian mobiles (`+91` followed by 6–9 and nine digits) can be called, and
each phone has at most one active call. These limits apply whether or not
`RATE_LIMIT_ENABLED` is on. Browser tests are separate: no daily cap, bounded
by `DEFAULT_ORG_CONCURRENCY_LIMIT` and `MAX_CONCURRENT_CALLS_PER_IP` (sandbox:
50 and 20).

## Call lifecycle

1. **Admission** (`app/services/sandbox_telephony.admit`), before dialling, in
   order: number check, phone lock (`SET NX EX`), remaining phone time (refused
   under 30 s), then line slots taken all-or-nothing by a Lua script across the
   sandbox, org and (for campaigns) campaign-pool and campaign scopes. A Redis
   error refuses the call. Refusals are HTTP 409 with `{code, message}`:
   `NUMBER_NOT_ALLOWED`, `ALREADY_CALLING`, `DAILY_LIMIT`, `LINES_BUSY`.
2. **Dial.** If Plivo rejects the dial, the slots and lock are given back.
   Once it accepts, they are bound to the call id; if that write fails they are
   kept and expire on their own (stale slots are reaped, the lock has a TTL).
3. **Answer.** The runtime stamps `answered_at_utc` from Plivo's answer webhook,
   which Plivo requests only when the callee picks up. No provider recording is
   started. The agent says a closing line 30 s before the cap; if the agent
   pipeline fails, Plivo's own TTS plays an apology and the call is hung up.
4. **End.** The first update that ends the call releases its lines (idempotent).
   Phone time is added once per call (`phone_time_counted` compare-and-set),
   billed from `answered_at_utc` to the end, whichever end-of-call update
   (runtime finalize or Plivo hangup webhook) arrives first. Calls that only
   rang cost nothing. Plivo hangup cause 5030 is recorded as `LINES_BUSY`.

Phone time is checked at admission, not reserved, so an org with little time
left can run over its hour by up to the calls it already has in flight.

## Endpoints

- `POST /sandbox/calls/test` — "Call me": test call to a phone. Returns `{call_id}`.
- `GET /sandbox/telephony/usage` — `{used_seconds, limit_seconds, resets_at}`.
- `GET /campaign/{id}/rows` — per-row state (`queued`, `processing`,
  `processed`, `failed`, `skipped` with `skip_reason`) for the campaign UI.

## Campaigns

Any agent can run a sandbox campaign. Running campaigns split the campaign pool
fairly: `max(1, min(5, floor(30 / running)))` lines each, where "running" is
tracked by dispatcher heartbeat. Rows wait for a free line; numbers that are not
allowed are skipped. When the org's phone time runs out the campaign pauses with
`paused_reason: DAILY_LIMIT` and `resume_after` (next midnight IST), and the
orchestrator resumes it after that time unless another sandbox campaign in the
org is running. Start and resume take a short per-org Redis lock, so only one
sandbox campaign per org can be running. Redials of a sandbox campaign stay on
the shared number with the same rules.
