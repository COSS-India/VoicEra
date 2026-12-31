/** Text helpers for voice previews. The preview box shows the greeting as
 * written, `{{placeholders}}` included; only the server strips them before
 * synthesis so they're never spoken. `stripPlaceholders` mirrors the server's
 * `strip_placeholders` (apps/api/app/services/tts_preview_service.py) so
 * the length checked here is the length the API measures against its limit. */

// [\p{L}\p{N}_] is Python's Unicode `\w`; JS `\w` is ASCII-only.
const PLACEHOLDER_RE = /\{\{\s*[\p{L}\p{N}_]+\s*\}\}/gu;
const SPACE_BEFORE_PUNCT_RE = /\s+([,.!?;:])/g;
const WHITESPACE_RE = /\s+/g;

export function stripPlaceholders(text: string): string {
  return text
    .replace(PLACEHOLDER_RE, "")
    .replace(SPACE_BEFORE_PUNCT_RE, "$1")
    .replace(WHITESPACE_RE, " ")
    .trim();
}

const SENTENCE_END_RE = /[.!?।॥۔]\s/g;

/** The part of the greeting a preview speaks: all of it when it fits, else up to
 * the last sentence (or word) within `maxChars`. */
export function previewText(greeting: string, maxChars: number): string {
  const spoken = stripPlaceholders(greeting);
  if (spoken.length <= maxChars) return spoken;
  const head = spoken.slice(0, maxChars);
  const sentenceEnd = [...head.matchAll(SENTENCE_END_RE)].at(-1);
  if (sentenceEnd) return head.slice(0, sentenceEnd.index + 1);
  const space = head.lastIndexOf(" ");
  return space > 0 ? head.slice(0, space) : head;
}
