---
title: xlogix
description: Cloud PBX tenants, inbound numbers and extensions, with 16 kHz audio streaming.
---

xlogix (`xlogix`) is a telephony provider under `apps/telephony/providers/xlogix`. It is a cloud PBX: a tenant has phone numbers and extensions, and a number can be routed to a VoicEra agent. A VoicEra deployment can be an xlogix **distributor**, which creates a tenant for each organisation that needs one.

Inbound calls are supported. Outbound calls and campaigns are not.

## Settings

| Variable | Used by | Meaning |
| --- | --- | --- |
| `XLOGIX_BASE_URL` | API | xlogix partner API base URL. Required to use the provider. |
| `XLOGIX_DISTRIBUTOR_ID`, `XLOGIX_DISTRIBUTOR_TOKEN` | API | The deployment's distributor account. Leave empty to turn the tenant and number routes off. |

xlogix supplies all three. An organisation's own credentials are in Integrations, like those of any other provider:

| Field | Meaning |
| --- | --- |
| `auth_id` | xlogix account ID, starts with `XA`. |
| `auth_token` | xlogix account token. It also verifies incoming calls. |

They are stored for you when the tenant is created through VoicEra. An organisation that got an account from xlogix directly enters them by hand and needs no distributor.

## Set up an organisation

Tenants and numbers belong to the deployment's distributor account, so these routes take the internal API key, not a user token. Signup is open and makes the new user an admin of their own organisation; a user token would let anyone claim numbers.

1. Create the tenant.

   ```bash
   curl -X POST "$API/api/v1/xlogix/tenants" -H "X-API-Key: $INTERNAL_API_KEY" \
     -H "Content-Type: application/json" \
     -d '{"org_id": "a1b2c3", "name": "City Clinic", "email": "admin@clinic.example", "timezone": "Asia/Kolkata"}'
   ```

2. Add a number. It also appears in the organisation's phone-number inventory.

   ```bash
   curl -X POST "$API/api/v1/xlogix/tenants/a1b2c3/numbers" -H "X-API-Key: $INTERNAL_API_KEY" \
     -H "Content-Type: application/json" -d '{"number": "+918012345678"}'
   ```

3. Wait until `GET /api/v1/xlogix/tenants/{org_id}/numbers` shows `"calls_ready": true` for the number. xlogix sets up a voice extension for each number; until then it cannot be attached to an agent.
4. The organisation creates a telephony agent with provider `xlogix` and attaches the number to it on the Phone numbers page, as with any provider.

## Routes

| Method | Path under `/api/v1/xlogix` | Auth | Purpose |
| --- | --- | --- | --- |
| `GET` | `/tenants` | `X-API-Key` | Every tenant of this deployment. |
| `POST` | `/tenants` | `X-API-Key` | Create an organisation's tenant and store its credentials. |
| `GET` | `/tenants/{org_id}` | `X-API-Key` | One tenant. |
| `PATCH` | `/tenants/{org_id}` | `X-API-Key` | Change `timezone`, or stop and start it with `active`. |
| `DELETE` | `/tenants/{org_id}` | `X-API-Key` | Delete the tenant and its extensions for good. Refused while it has numbers. |
| `POST` | `/tenants/{org_id}/token` | `X-API-Key` | Replace the tenant's token here and at xlogix. |
| `GET`, `POST` | `/tenants/{org_id}/numbers` | `X-API-Key` | List numbers with `calls_ready` and `answer_url`, or add one. |
| `DELETE` | `/tenants/{org_id}/numbers/{number}` | `X-API-Key` | Detach the number from its agent and remove it. |
| `GET`, `POST` | `/extensions` | Bearer (admin) | List or add phones of the caller's organisation. |
| `PATCH`, `DELETE` | `/extensions/{extension}` | Bearer (admin) | Rename or delete a phone. |

`POST /extensions` returns `sip_domain` and `sip_password` once, to set up the phone. VoicEra does not store them. A tenant's name cannot be changed.

Deleting a VoicEra organisation does not delete its xlogix tenant. Delete the tenant first.

## Number routing

A tenant can have any number of numbers, each routed to its own agent. There is no carrier application, so the application methods are stubs: the number is routed to the agent's normal answer URL.

| Action in VoicEra | Call to xlogix |
| --- | --- |
| Attach a number | `PUT /accounts/{auth_id}/numbers/{number}/route` with `{"answer_url": "https://…"}` |
| Detach a number | `DELETE /accounts/{auth_id}/numbers/{number}/route` |
| List numbers | `GET /accounts/{auth_id}/numbers` |

Requests use HTTP Basic with `auth_id` and `auth_token`. xlogix only accepts `https://` URLs on a public address, so `VOICE_SERVER_BASE_URL` must be one.

## Answer webhook

When a call is answered, xlogix posts `Event=StartApp`, `CallUUID`, `From`, `To` and `Direction` to the agent's `/answer` URL. VoicEra registers the inbound call and replies with the media WebSocket:

```xml
<Response>
    <Stream bidirectional="true" contentType="audio/x-l16;rate=16000">wss://{VOICE_SERVER_HOST}/xlogix/stream/{org_id}/{agent_id}</Stream>
</Response>
```

After the call it posts `Event=Hangup` to the same URL, which closes the `CallLog` even if the WebSocket never opened. `/answer` itself is not authenticated, as for every provider; the media WebSocket is.

## Media WebSocket

xlogix opens one connection per call and signs it:

| Header | Value |
| --- | --- |
| `X-Xlogix-Call-Id` | Call id |
| `X-Xlogix-Timestamp` | Unix seconds; refused when more than 5 minutes off |
| `X-Xlogix-Signature` | Hex HMAC-SHA256 of `<timestamp>.<call id>`; the key is the SHA-256 of `auth_token`, in hex |

The runtime checks the signature with the organisation's stored token before it accepts the socket. Any other connection gets `403`.

| Direction | Message | Meaning |
| --- | --- | --- |
| In | `{"type": "start", "call_id", "caller", "destination", …}` | First message, with the same call id as `CallUUID`. |
| In | Binary | Caller audio: PCM16 mono, 16 kHz. |
| In | `{"type": "stop", "reason"}` | The caller hung up. |
| In | `{"type": "error", "code", "message"}` | xlogix refused a message. Logged. |
| Out | `{"type": "playAudio", "data": {"audioContentType": "raw", "sampleRate", "audioContent"}}` | Agent audio, PCM16 mono in base64. |
| Out | `{"type": "killAudio"}` | The caller interrupted: drop the audio that is still waiting. |

The pipeline runs at 16 kHz, whatever `SAMPLE_RATE` is. Recordings are made by the runtime, not the carrier.

When the agent ends a call, the runtime closes the socket. xlogix has no hang-up command yet, so the line stays open until the caller hangs up.

## Related

* [Telephony model](../../guides/concepts/telephony-model.md)
* [Telephony package](./telephony.md)
* [Adding a telephony provider](../guides/adding-a-telephony-provider.md)
* [Phone numbers API](../../api-reference/phone-numbers.md)
