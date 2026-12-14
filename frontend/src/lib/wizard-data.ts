import { EMPTY_LANGUAGE_STACK, type LanguageStack } from "@/lib/language-stacks";
import type { AgentUseCase } from "@/lib/api-types";

export type { LanguageStack };

export const AGENT_NAME_MAX_LENGTH = 65;

export const LANGS = [
  "Hindi",
  "Kannada",
  "Tamil",
  "Telugu",
  "Marathi",
  "Bengali",
  "Malayalam",
  "Odia",
  "Punjabi",
  "Gujarati",
  "Assamese",
  "English (India)",
];

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export const LLM_PROVIDERS: { id: string; label: string; note: string; models: SelectOption[] }[] = [
  {
    id: "openai",
    label: "OpenAI",
    note: "Strong general reasoning, widest tool support.",
    models: [
      { value: "gpt-4o", label: "gpt-4o" },
      { value: "gpt-4o-mini", label: "gpt-4o-mini" },
      { value: "gpt-4-turbo", label: "gpt-4-turbo" },
      { value: "gpt-3.5-turbo", label: "gpt-3.5-turbo" },
    ],
  },
  {
    id: "qwen",
    label: "Qwen",
    note: "Competitive cost-to-quality, good multilingual base.",
    models: [
      { value: "qwen2.5-72b", label: "qwen2.5-72b" },
      { value: "qwen2.5-14b", label: "qwen2.5-14b" },
    ],
  },
  {
    id: "kenpath",
    label: "Kenpath",
    note: "Tuned specifically on Indic call-center transcripts.",
    models: [{ value: "kenpath-indic-1", label: "kenpath-indic-1" }],
  },
  {
    id: "custom",
    label: "Custom LLM",
    note: "Bring your own hosted endpoint.",
    models: [{ value: "gemma-4-26b-it", label: "google/gemma-4-26B-it" }],
  },
  {
    id: "azure",
    label: "Azure OpenAI",
    note: "Not integrated yet.",
    models: [{ value: "azure-na", label: "Not available", disabled: true }],
  },
  {
    id: "anthropic",
    label: "Anthropic",
    note: "Not integrated yet.",
    models: [{ value: "anthropic-na", label: "Not available", disabled: true }],
  },
];

export const STT_PROVIDERS: {
  id: string;
  label: string;
  indicOnly?: boolean;
  note: string;
  models: SelectOption[];
}[] = [
  {
    id: "ai4bharat",
    label: "AI4Bharat",
    indicOnly: true,
    note: "Open models from IIT Madras — self-hostable, strong on Indic accents.",
    models: [{ value: "indic-conformer-stt", label: "indic-conformer-stt" }],
  },
  {
    id: "bhashini",
    label: "Bhashini",
    indicOnly: true,
    note: "Government of India's public language stack.",
    models: [{ value: "bhashini-asr-v2", label: "bhashini-asr-v2" }],
  },
  {
    id: "sarvam",
    label: "Sarvam",
    note: "Balanced latency and accuracy across Indic + English.",
    models: [{ value: "saarika-v2", label: "saarika-v2" }],
  },
  {
    id: "deepgram",
    label: "Deepgram",
    note: "Fastest transcription here, but weaker on Indic accents.",
    models: [{ value: "nova-2", label: "nova-2" }],
  },
  {
    id: "elevenlabs",
    label: "ElevenLabs",
    note: "High accuracy, English-first.",
    models: [{ value: "scribe-v1", label: "scribe-v1" }],
  },
];

export interface VoiceOption {
  id: string;
  name: string;
  note: string;
}

export const TTS_PROVIDERS: {
  id: string;
  label: string;
  indicOnly?: boolean;
  note: string;
  model: string;
  voices: VoiceOption[];
}[] = [
  {
    id: "ai4bharat",
    label: "AI4Bharat",
    indicOnly: true,
    note: "Open, self-hostable Indic voices.",
    model: "indic-parler-tts",
    voices: [
      { id: "rohit", name: "Rohit", note: "Warm, unhurried. Advisory calls." },
      { id: "divya", name: "Divya", note: "Clear and brisk. Status lookups." },
      { id: "aman", name: "Aman", note: "Neutral, formal register." },
      { id: "rani", name: "Rani", note: "Gentle, patient with elderly callers." },
    ],
  },
  {
    id: "bhashini",
    label: "Bhashini",
    indicOnly: true,
    note: "Public-sector Indic voice stack.",
    model: "bhashini-tts-v2",
    voices: [
      { id: "meera", name: "Meera", note: "Standard government-line tone." },
      { id: "arjun", name: "Arjun", note: "Slightly more energetic delivery." },
    ],
  },
  {
    id: "sarvam",
    label: "Sarvam",
    note: "Natural code-switching between Indic and English.",
    model: "bulbul-v2",
    voices: [
      { id: "anushka", name: "Anushka", note: "Friendly, everyday register." },
      { id: "karun", name: "Karun", note: "Deeper, reassuring tone." },
    ],
  },
  {
    id: "cartesia",
    label: "Cartesia",
    note: "Lowest latency TTS in this list.",
    model: "sonic-2",
    voices: [
      { id: "asha", name: "Asha", note: "Fast, crisp — good for short broadcasts." },
      { id: "vikram", name: "Vikram", note: "Confident, brand-forward tone." },
    ],
  },
  {
    id: "elevenlabs",
    label: "ElevenLabs",
    note: "Highest expressiveness, English-first.",
    model: "eleven-turbo-v2-5",
    voices: [
      { id: "priya", name: "Priya", note: "Expressive, best for English-heavy lines." },
      { id: "dev", name: "Dev", note: "Grounded, calm narrator tone." },
    ],
  },
];

export const TIPS: Record<string, string> = {
  name: "Shown internally and in call logs — callers never hear it.",
  welcome: "The very first line the caller hears. Keep it under two commas or the voice tends to stutter on the pauses.",
  prompt: "This is read before every reply. Keep instructions concrete — \"never guess\" beats \"be careful.\"",
  llmProvider: "Changing this resets the model choice below to that provider's default.",
  tokens: "Roughly how long a single reply can run. Lower this for tighter, faster answers.",
  temp: "Higher values make the agent's phrasing less predictable call to call.",
  kb: "When on, the agent quotes from the documents you attach instead of guessing. Use text-based PDFs only — PDFs with images are not supported.",
  langs: "The first language opens the call. Callers who switch mid-call are followed automatically.",
  voice: "Preview a voice before committing — it's easy to change later, but callers notice a swap.",
  sttProvider: "Indic-only providers won't appear as options once you pick English as a language.",
  ttsProvider: "This also determines which voices are available.",
  buffer: "Lower buffers feel snappier but risk clipping the caller's first word on a slow line.",
  interrupt: "How many words the caller needs to say before the agent stops talking. Set to 0 to interrupt on Silero VAD alone (no word count).",
  online: "Every 90 seconds of silence, the agent gently checks the line is still connected.",
  silence: "If the caller goes quiet this long, the agent politely ends the call.",
  timeout: "A hard ceiling so no single call runs away with cost or a support agent's afternoon.",
  holds: "Said while the agent is thinking on a slow lookup, so the line doesn't feel dead.",
  holdTimeout: "How long the agent waits after starting to think before playing a hold message.",
  onlineMessage: "What the agent says when checking whether the caller is still on the line.",
  onlineSeconds: "Seconds of silence after the agent speaks before it checks the caller is still there.",
  onlineRepeats: "How many times the agent repeats the check before giving up and ending the call.",
  onlineClosing: "Said right before hanging up, after the last unanswered check.",
  autoEnding: "Lets the agent end the call itself once it detects the conversation is done.",
  autoEndingGraceful: "Says a closing line and waits a beat before hanging up, instead of ending abruptly.",
  vadConfidence: "How sure Silero must be that the caller is speaking before a turn starts. Lower is more sensitive.",
  vadStartSecs: "How long continuous speech must last before the agent treats it as the start of a turn.",
  vadStopSecs: "How long silence must last after speech before the agent ends the caller's turn.",
  vadMinVolume: "Minimum audio level treated as speech. Raise this to ignore quiet noise on the line.",
  vadIdleConfidence:
    "Idle-profile confidence while the agent is silent. Lower picks up quiet caller replies faster.",
  vadIdleStartSecs:
    "Idle-profile speech-start duration. Shorter values start listening to brief replies sooner.",
  vadIdleStopSecs:
    "Idle-profile speech-stop duration. Shorter values end the caller's turn sooner after they pause.",
  vadIdleMinVolume:
    "Idle-profile minimum volume. Lower values treat quieter audio as speech while waiting for the caller.",
};

export interface AgentForm {
  name: string;
  purpose: string;
  welcome: string;
  ignoreGreetingSpeech: boolean;
  prompt: string;
  /** Default values for `{{var}}` tokens referenced in `prompt` — sent as the
   * agent's `custom_variables`, overridable per call. */
  customVariables: Record<string, string>;
  /** Scheme discovery (with schemes) or a city survey; null for a free-form agent. */
  useCase: AgentUseCase | null;
  kbEnabled: boolean;
  kbDocs: string[];
  langs: string[];
  /** Default language for prompts and multilingual settings — independent of `langs` order. */
  primaryLang: string;
  /** Full STT/TTS/LLM stack per configured language — mirrors `config.models[lang]`. */
  languageStacks: Record<string, LanguageStack>;
  /** Which language badge is selected in the stack editor. */
  activeLang: string;
  bufferMs: number;
  delivery: string;
  interruptThreshold: number;
  checkStillThere: boolean;
  silenceTimeout: number;
  callLimit: number;
  holdPhrases: string[];
  holdMessageTimeoutSeconds: number;
  onlineDetectionMessage: string;
  onlineDetectionSeconds: number;
  onlineDetectionRepeats: number;
  onlineDetectionClosingMessage: string;
  autoCallEndingEnabled: boolean;
  autoCallEndingGraceful: boolean;
  vadConfidence: number;
  vadStartSecs: number;
  vadStopSecs: number;
  vadMinVolume: number;
  vadIdleConfidence: number;
  vadIdleStartSecs: number;
  vadIdleStopSecs: number;
  vadIdleMinVolume: number;
}

export const DEFAULT_FORM: AgentForm = {
  name: "",
  purpose: "",
  welcome: "Namaste, VoicEra se bol rahi hoon",
  ignoreGreetingSpeech: true,
  prompt:
    "You are a helpful agent. You help the caller with their questions. Never speak more than two sentences. Keep your answers concise.",
  customVariables: {},
  useCase: null,
  kbEnabled: false,
  kbDocs: [],
  langs: ["hi"],
  primaryLang: "hi",
  languageStacks: { hi: { ...EMPTY_LANGUAGE_STACK } },
  activeLang: "hi",
  bufferMs: 50,
  delivery: "",
  // A word (not a noise) interrupts the agent; 3 words felt sluggish.
  interruptThreshold: 1,
  checkStillThere: true,
  silenceTimeout: 30,
  callLimit: 600,
  holdPhrases: ["Ek minute dekh rahi hoon"],
  // The filler only helps if it comes before the silence feels long.
  holdMessageTimeoutSeconds: 2,
  onlineDetectionMessage: "Are you still there?",
  onlineDetectionSeconds: 12,
  onlineDetectionRepeats: 1,
  onlineDetectionClosingMessage: "I'll end the call now. Goodbye.",
  autoCallEndingEnabled: false,
  autoCallEndingGraceful: false,
  // Phone-line defaults (Pipecat's tested confidence, start and volume): the
  // older 0.3 / 0.1s / 0.5 took ordinary room noise for speech.
  vadConfidence: 0.7,
  vadStartSecs: 0.2,
  vadStopSecs: 0.4,
  vadMinVolume: 0.6,
  vadIdleConfidence: 0.7,
  vadIdleStartSecs: 0.2,
  vadIdleStopSecs: 0.4,
  vadIdleMinVolume: 0.6,
};

export interface TestTurn {
  speaker: "agent" | "caller";
  text: string;
  gloss?: string;
}

export const TEST_SCRIPT: TestTurn[] = [
  { speaker: "agent", text: "Namaste, VoicEra se bol rahi hoon. Main aapki kaise madad kar sakti hoon?", gloss: "Hello, this is VoicEra. How can I help you?" },
  { speaker: "caller", text: "आज का मंडी भाव क्या है?", gloss: "What is today's mandi rate?" },
  { speaker: "agent", text: "Answers from your instructions, and any attached documents.", gloss: "" },
  { speaker: "caller", text: "ठीक है, धन्यवाद।", gloss: "Okay, thank you." },
  { speaker: "agent", text: "Aapka din shubh ho. Call ends politely.", gloss: "Have a good day." },
];
