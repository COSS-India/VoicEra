import { PipecatClient } from "@pipecat-ai/client-js";
import {
  DailyMediaManager,
  ProtobufFrameSerializer,
  WebSocketTransport,
} from "@pipecat-ai/websocket-transport";
import { createWebCall } from "@/lib/api/calls";
import { getAccessToken } from "@/lib/auth-storage";

/** Matches runtime `WEBSOCKET_SAMPLE_RATE` (default 16000). */
export const BROWSER_SAMPLE_RATE = 16000;

/**
 * Caller audio is sent in pieces of this many ms. The transport's default is
 * 512 bytes (16 ms at 16 kHz). The runtime's cost per call is mostly per frame
 * (Pipecat pushes every frame through every pipeline stage), so 80 ms pieces cut
 * its CPU per call by about 40% at the cost of up to 80 ms more delay before
 * the runtime hears speech. Telephony is unaffected.
 */
export const BROWSER_AUDIO_CHUNK_MS = 80;
const RECORDER_CHUNK_BYTES = (BROWSER_SAMPLE_RATE * BROWSER_AUDIO_CHUNK_MS) / 1000 * 2;

/**
 * Same-origin WebSocket — Next rewrites `/agent/*` → runtime via `RUNTIME_PROXY_TARGET`.
 *
 * The runtime now requires a `token` query param on websocket-category agents
 * (browsers can't set a custom header on a WS handshake, so it travels as a
 * query param the same way `call_id` already does). The logged-in user's own
 * access token satisfies it.
 */
export function getBrowserWsUrl(orgId: string, agentId: string, callId?: string): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const path = `${protocol}//${window.location.host}/agent/${orgId}/${agentId}`;
  const params = new URLSearchParams();
  if (callId) params.set("call_id", callId);
  const token = getAccessToken();
  if (token) params.set("token", token);
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}

/** Pipecat client for browser test calls (protobuf WebSocket, no Daily/WebRTC transport). */
export function createBrowserPipecatClient(): PipecatClient {
  return new PipecatClient({
    transport: new WebSocketTransport({
      serializer: new ProtobufFrameSerializer(),
      recorderSampleRate: BROWSER_SAMPLE_RATE,
      playerSampleRate: BROWSER_SAMPLE_RATE,
      // The transport's own default, except for the recorder chunk size.
      mediaManager: new DailyMediaManager(
        true,
        true,
        undefined,
        undefined,
        RECORDER_CHUNK_BYTES,
        BROWSER_SAMPLE_RATE,
        BROWSER_SAMPLE_RATE,
      ),
    }),
    enableMic: true,
    enableCam: false,
  });
}

/**
 * Register a CallLog, then connect the client to the agent socket.
 * Registration failures (for example 422 when the agent is not websocket)
 * are thrown so the UI can show the API reason instead of connecting anyway.
 */
export async function connectBrowserCall(
  client: PipecatClient,
  orgId: string,
  agentId: string,
): Promise<void> {
  if (!orgId || !agentId) {
    throw new Error("Missing org or agent id");
  }

  const call = await createWebCall({ agent_id: agentId });

  await client.connect({
    wsUrl: getBrowserWsUrl(orgId, agentId, call.call_id),
  });
}
