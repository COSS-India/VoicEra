"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Play, Square } from "lucide-react";
import { Input, Select } from "@/components/ui/Field";
import { Spinner } from "@/components/ui/Spinner";
import type { LanguageStack } from "@/lib/language-stacks";
import type { WizardCatalogs } from "@/lib/use-wizard-catalogs";
import { buildModelConfigsFromCatalogs, languageLabel, voiceFieldFromSettings } from "@/lib/use-wizard-catalogs";
import { modelIds } from "@/lib/catalog-utils";
import { useVoicePreview } from "@/lib/use-voice-preview";
import { getPreviewLimits } from "@/lib/api-client";
import { previewText } from "@/lib/voice-preview-text";

/** One language's TTS settings, plus that language as `langs[0]`. */
type StackFieldsValue = Pick<LanguageStack, "ttsProvider" | "ttsModel" | "ttsExtra" | "voice"> & { langs: string[] };

interface VoiceFieldProps {
  value: StackFieldsValue;
  catalogs: WizardCatalogs;
  onChange: (voice: string) => void;
  /** The agent's greeting, spoken by each play button without its
   * {{placeholders}}. Omitted → a plain field with no play buttons. */
  welcome?: string;
}

interface VoiceSelectProps extends VoiceFieldProps {
  voices: { id: string; name: string }[];
}

type PlayState = "idle" | "loading" | "playing";

/** The primary language, when the chosen model declares languages and it isn't one of them. */
function unsupportedLanguage(value: StackFieldsValue, catalogs: WizardCatalogs): string | null {
  const lang = value.langs[0];
  const declared = catalogs.ttsSettings?.capabilities?.[value.ttsModel]?.languages;
  if (!lang || !declared) return null;
  return lang in declared ? null : lang;
}

/** Why the play buttons are disabled, or null when they can run. Uses the
 * primary language — the one the agent opens the call in. */
function blockedReason(value: StackFieldsValue, catalogs: WizardCatalogs, text: string): string | null {
  const lang = unsupportedLanguage(value, catalogs);
  if (lang) return `This model doesn't support ${languageLabel(catalogs.languages, lang)}.`;
  return text ? null : "Add a greeting on the Agent step to preview voices.";
}

/** The server's preview character limit; Infinity until loaded or if the fetch fails. */
function usePreviewMaxChars() {
  const [maxChars, setMaxChars] = useState(Number.POSITIVE_INFINITY);
  useEffect(() => {
    getPreviewLimits()
      .then((limits) => setMaxChars(limits.max_chars))
      .catch(() => {
        /* the server still enforces the limit with a 413 */
      });
  }, []);
  return maxChars;
}

/** Plays each new clip URL as it arrives; stops it when replaced or on unmount. */
function useClipPlayback(url: string | null) {
  const [playing, setPlaying] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    if (!url) return;
    const audio = new Audio(url);
    audioRef.current = audio;
    audio.onplay = () => setPlaying(true);
    audio.onended = () => setPlaying(false);
    audio.onpause = () => setPlaying(false);
    void audio.play().catch(() => setPlaying(false));
    return () => {
      audio.pause();
      audioRef.current = null;
    };
  }, [url]);

  const stop = useCallback(() => audioRef.current?.pause(), []);
  return { playing, stop };
}

const PLAY_VERBS: Record<PlayState, string> = { idle: "Play", loading: "Stop", playing: "Stop" };

const PLAY_ICONS: Record<Exclude<PlayState, "loading">, ReactNode> = {
  playing: <Square className="size-3" fill="currentColor" strokeWidth={0} />,
  idle: <Play className="ml-0.5 size-3.5" fill="currentColor" strokeWidth={0} />,
};

/** The selected voice's button is solid accent; the others are a pale tint that
 * fills on hover, so the current choice stands out in the list. */
const PLAY_TONES = [
  {
    className: "bg-v-pale text-v-accent hover:bg-v-accent hover:text-white",
    spinner: <Spinner light={false} />,
  },
  { className: "bg-v-accent text-white hover:bg-v-accent-deep", spinner: <Spinner /> },
]; // [unselected, selected], indexed by Number(selected)

function PlayButton({
  voice,
  state,
  selected,
  disabled,
  onToggle,
}: {
  voice: string;
  state: PlayState;
  selected: boolean;
  disabled: boolean;
  onToggle: (voice: string) => void;
}) {
  const label = `${PLAY_VERBS[state]} ${voice}`.trim();
  const tone = PLAY_TONES[Number(selected)];
  const icons = { ...PLAY_ICONS, loading: tone.spinner };
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={() => onToggle(voice)}
      className={`flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${tone.className}`}
    >
      {icons[state]}
    </button>
  );
}

/** The preview request for `voice` in the primary language, or null when the
 * TTS config can't be built yet (no provider/model settings loaded). */
function previewRequest(value: StackFieldsValue, catalogs: WizardCatalogs, voice: string, text: string) {
  const language = value.langs[0] ?? "";
  const tts = buildModelConfigsFromCatalogs(catalogs, {
    ttsModel: value.ttsModel,
    voice,
    primaryLang: language,
    ttsExtra: value.ttsExtra,
  }).tts;
  return tts ? { tts_config: tts, language, text } : null;
}

function playStateOf(
  voice: string,
  activeVoice: string | null,
  loading: boolean,
  playing: boolean,
): PlayState {
  if (voice !== activeVoice) return "idle";
  if (loading) return "loading";
  return playing ? "playing" : "idle";
}

/** Why play is disabled, else the last error; announced to screen readers. */
function VoiceStatus({ blocked, error }: { blocked: string | null; error: string | null }) {
  const isError = !blocked && Boolean(error);
  return (
    <span aria-live="polite" className={`text-xs font-light ${isError ? "text-v-danger" : "text-v-muted"}`}>
      {blocked ?? error}
    </span>
  );
}

/** Play buttons for the voices of one stack. Play speaks the greeting in that
 * voice and never changes the selection. One clip at a time: a new play stops
 * the previous one. */
function useVoicePlayer({ value, catalogs, welcome }: Omit<VoiceFieldProps, "onChange">) {
  const preview = useVoicePreview();
  const [activeVoice, setActiveVoice] = useState<string | null>(null);
  const { playing, stop: pause } = useClipPlayback(preview.audioUrl);
  const text = previewText(welcome ?? "", usePreviewMaxChars());
  const blocked = welcome === undefined ? null : blockedReason(value, catalogs, text);
  const { reset } = preview;
  const loading = preview.status === "loading";

  const stop = useCallback(() => {
    pause();
    reset();
  }, [pause, reset]);

  // A clip belongs to the model, extras and language it was made with; changing
  // any of them stops it and drops a request still in flight.
  const configKey = JSON.stringify([value.ttsModel, value.ttsExtra, value.langs[0]]);
  useEffect(() => stop(), [configKey, stop]);

  function toggle(voice: string) {
    // Second click on the active voice stops it — playing or still generating.
    if (playStateOf(voice, activeVoice, loading, playing) !== "idle") {
      stop();
      return;
    }
    const request = previewRequest(value, catalogs, voice, text);
    if (!request) return;
    pause();
    setActiveVoice(voice);
    void preview.generate(request);
  }

  const playButton = (voice: string) => (
    <PlayButton
      voice={voice}
      state={playStateOf(voice, activeVoice, loading, playing)}
      selected={voice === value.voice}
      disabled={Boolean(blocked) || !voice}
      onToggle={toggle}
    />
  );
  const status = <VoiceStatus blocked={blocked} error={preview.status === "error" ? preview.error : null} />;
  return { playButton, status, stop };
}

/** Voice dropdown with a play button before the selected voice and before every
 * option. */
export function VoiceSelect({ value, catalogs, voices, onChange, welcome }: VoiceSelectProps) {
  const { playButton, status } = useVoicePlayer({ value, catalogs, welcome });

  // Fill an empty voice with the catalog default for this (model, language), else
  // the first voice. Only ever fills: a saved custom voice is never replaced.
  // Waits until the selected provider's catalog lists the selected model, so it
  // doesn't pick a voice for a model that's about to change.
  const defaultVoice = voiceFieldFromSettings(catalogs.ttsSettings, value.ttsModel, value.langs[0])?.default;
  const modelReady =
    catalogs.ttsSettings?.provider === value.ttsProvider && modelIds(catalogs.ttsSettings).includes(value.ttsModel);
  useEffect(() => {
    if (!modelReady || value.voice || voices.length === 0) return;
    const fallback = voices.find((v) => v.id === String(defaultVoice)) ?? voices[0]!;
    onChange(fallback.id);
  }, [modelReady, voices, value.voice, defaultVoice, onChange]);

  return (
    <>
      <Select
        value={value.voice}
        onChange={(e) => onChange(e.target.value)}
        renderLeading={welcome === undefined ? undefined : (voice) => (voice ? playButton(voice) : null)}
      >
        <option value="">Select voice…</option>
        {voices.map((v) => (
          <option key={v.id} value={v.id}>
            {v.name}
          </option>
        ))}
        {/* A saved voice outside the list (e.g. a custom/cloned voice) still shows as selected. */}
        {value.voice && !voices.some((v) => v.id === value.voice) ? (
          <option value={value.voice}>{value.voice} (custom)</option>
        ) : null}
      </Select>
      {status}
    </>
  );
}

/** Voice id typed by hand (providers with no fixed voice list), with a play
 * button for the id entered. */
export function VoiceIdInput({ value, catalogs, onChange, welcome, placeholder }: VoiceFieldProps & { placeholder: string }) {
  const { playButton, status, stop } = useVoicePlayer({ value, catalogs, welcome });
  return (
    <>
      <span className="flex items-center gap-2">
        <Input
          aria-label="Voice ID"
          value={value.voice}
          onChange={(e) => {
            stop();
            onChange(e.target.value);
          }}
          placeholder={placeholder}
        />
        {/* After the input: a label passes its clicks to the first control inside it. */}
        {welcome === undefined ? null : playButton(value.voice.trim())}
      </span>
      {status}
    </>
  );
}
