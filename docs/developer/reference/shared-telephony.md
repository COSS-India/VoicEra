---
title: Shared sandbox telephony
description: How sandbox organisations without telephony of their own place phone calls on VoicEra's number, and what bounds them.
---

In the sandbox, an organisation that hasn't connected telephony of its own can still place phone calls to its agents: outbound calls, **Call me** and campaigns go out on VoicEra's own telephony account (`TRY_PHONE_*`) from `SANDBOX_PHONE_NUMBER`, with any agent, browser agents included. VoicEra pays for those minutes, so every such call is bounded. The code is in `apps/api/app/services/shared_telephony.py`.

An organisation that has connected its own Plivo (or other provider) for an agent keeps using it; nothing here applies to those calls beyond the usual [sandbox limits](https://sandbox.voicera.world). Package Builder test calls keep their own path through the preview workspace.

Shared-number calls are on when `SANDBOX_LIMITS_ENABLED` is true and the `TRY_PHONE_*` account, `SANDBOX_PHONE_NUMBER` and `VOICE_SERVER_BASE_URL` are set. Their call logs carry `platform_telephony: true`.

## Limits

| Limit | Setting | Default |
|---|---|---|
| Call length (the carrier's `time_limit` and the runtime's cap) | `SANDBOX_MAX_CALL_SECONDS` | 180 s |
| Ring time | `SANDBOX_RING_TIMEOUT_SECONDS` | 20 s |
| Phone minutes per organisation per day (from midnight India time) | `SANDBOX_PHONE_MINUTES_PER_DAY` | 60 |
| Lines across the sandbox | `SANDBOX_TELEPHONY_MAX_CONCURRENT` | 40 |
| Lines per organisation | `SANDBOX_ORG_PHONE_CONCURRENCY` | 6 |
| Lines all campaigns together | `SANDBOX_CAMPAIGN_POOL` | 30 |
| Lines per campaign (the most its fair share can be) | `SANDBOX_CAMPAIGN_MAX_PER` | 5 |
| Numbers per campaign | `SANDBOX_CAMPAIGN_MAX_ROWS` | 10 |
| Campaigns running per organisation | `SANDBOX_ACTIVE_CAMPAIGNS` | 1 |

Only Indian mobiles (`+91` then 6–9 and nine more digits) can be called, and one phone has at most one shared-number call at a time.

## A call's life

1. **Admission**, before dialling, in order; the first refusal wins and nothing stays held:
   - `NUMBER_NOT_ALLOWED`: not an Indian mobile.
   - `ALREADY_CALLING`: that phone is on a shared-number call (Redis `SET NX`, expiring after `SANDBOX_PHONE_LOCK_SECONDS`).
   - `DAILY_LIMIT`: under 30 seconds of today's phone minutes left.
   - `LINES_BUSY`: no free line in the sandbox's, the organisation's or (for a campaign) the campaign limits. Lines are taken all or none by one Lua script.

   A Redis error refuses the call. Refusals are HTTP 409 with `{"code", "message"}`.
2. **Dial.** If the carrier refuses it, the line and phone are given back. Once it accepts, they're held until the call ends; if recording that fails, they expire on their own.
3. **Answer.** The runtime records `answered_at_utc` from the carrier's answer webhook, which it requests only once the callee picks up. No carrier recording is made. Thirty seconds before the limit the agent says a closing line (`SANDBOX_CLOSING_WARNING_SECONDS`, `SANDBOX_CLOSING_MESSAGE`). If the agent pipeline fails, the runtime asks the API to have the carrier say a short apology and hang up (the runtime never holds the shared account's credentials).
4. **End.** The first update that ends the call releases its line and phone (safe to repeat). A carrier concurrency refusal (Plivo hangup cause 5030) is recorded as `end_reason: LINES_BUSY`.

Phone minutes come from call logs (`sandbox_limits.phone_seconds_today`). A shared-number call counts from `answered_at_utc` to its end, so a call that only rang costs nothing, and neither does one that voicemail picked up; without the stamp, a call the runtime reported answered counts its whole length. Minutes are checked when a call starts, not reserved, so an organisation can run over its day by the calls it already has going.

## Endpoints

- `POST /api/v1/sandbox/calls/test`: **Call me**, `{agent_id, to_number}` → `{call_id}`. 404 while shared-number calls are off. Status from `GET /calls/{call_id}`, minutes from `GET /sandbox/limits`.
- `POST /api/v1/sandbox/calls/{call_id}/fallback`: used by the runtime when an agent fails.
- `GET /api/v1/campaign/{campaign_id}/rows`: every number with its state (`queued`, `processing`, `processed`, `failed`, `skipped` with `skip_reason`), including ones waiting for a free line. Numbers are masked.

## Campaigns

A campaign created with an agent that has no telephony of its own runs on the shared number (`platform_telephony: true`); duplicates and redials keep that. Running shared-number campaigns split the campaign lines fairly: `max(1, min(5, floor(30 / running)))` each, where "running" means the dispatcher dialled for it in the last ten minutes. Per row:

- **No free line**: the row waits (up to two minutes), then the rest of the batch goes back to the queue.
- **Not an Indian mobile**: the row is skipped with the reason.
- **Phone already on a call**: the row goes back to the queue.
- **Out of phone minutes**: the campaign pauses (`paused_reason: sandbox_daily_limit`) with `resume_after` set to the next midnight India time, and the orchestrator resumes it after that, unless another campaign in the organisation is running.

Starting and resuming a campaign take a short per-organisation Redis lock, so two at the same moment can't both pass the one-campaign rule.
