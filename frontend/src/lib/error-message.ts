import { ApiError } from "@/lib/api-client";

/** The API's own message for a refusal, or `fallback` when the request never got
 * a usable answer (offline, or a bare 5xx from a proxy). */
export function errorMessage(err: unknown, fallback: string): string {
  if (!(err instanceof ApiError)) return fallback;
  return err.status < 500 || err.code ? err.message : fallback;
}
