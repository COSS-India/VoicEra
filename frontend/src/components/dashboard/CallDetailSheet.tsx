"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { Activity, ArrowLeft, Download, FlaskConical, Languages, Pause, Play, RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { CallOutcomeBadge } from "@/components/ui/CallOutcomeBadge";
import { CallTypeBadge } from "@/components/ui/CallTypeBadge";
import { Spinner } from "@/components/ui/Spinner";
import { Sheet } from "@/components/ui/Sheet";
import { Tooltip } from "@/components/ui/Tooltip";
import { useAuth } from "@/components/AuthProvider";
import { usePermissions } from "@/components/PermissionsProvider";
import { useUseCaseCatalogue } from "@/hooks/useUseCaseCatalogue";
import { analyzeCall, fetchCallRecordingBlob, fetchCallTranscriptText, getCallMetrics } from "@/lib/api/calls";
import { listAuditEvents, listAuditEventTypes } from "@/lib/api/events";
import {
  availableCallRecordings,
  type CallRecordingSource,
} from "@/lib/call-recordings";
import { formatClockLabel, parseTranscript, translationTargetLang, type TranscriptLine } from "@/lib/transcript";
import { callStatus, callStatusLabel, displayFromNumber, displayToNumber, formatDateTime, formatDuration } from "@/lib/format";
import { downloadCallRecording, downloadCallTranscript } from "@/lib/campaign-exports";
import type { AuditEvent, CallAnalysis, CallLogItem, SchemeIntent } from "@/lib/api-types";
import { isOrgAdmin } from "@/lib/auth-storage";
import { useTranscriptTranslation } from "@/hooks/useTranscriptTranslation";

function fmtClock(t: number): string {
  if (!Number.isFinite(t)) return "0:00";
  const m = Math.floor(t / 60);
  const s = Math.floor(t % 60)
    .toString()
    .padStart(2, "0");
  return `${m}:${s}`;
}

function statusTone(call: CallLogItem) {
  if (call.status === "failed" || call.call_response === "failed") return "danger" as const;
  if (callStatus(call) === "completed") return "live" as const;
  if (call.status === "in_progress" || call.status === "ringing") return "accent" as const;
  return "neutral" as const;
}

function TelemetryButtonIcon() {
  return (
    <span className="flex items-center">
      {/* Lucide ArrowUpRight icon */}
      <svg
        xmlns="http://www.w3.org/2000/svg"
        className="inline-block size-5 align-middle"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <line x1="7" y1="17" x2="17" y2="7" />
        <polyline points="7 7 17 7 17 17" />
      </svg>
    </span>
  );
}

const SENTIMENT_LABEL: Record<NonNullable<CallAnalysis["sentiment"]>, string> = {
  positive: "Positive",
  neutral: "Neutral",
  negative: "Negative",
};

function SyntheticTranscriptLabel() {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-v-sm border border-v-warn-tint bg-v-warn-tint px-2 py-[3px] text-[11px] font-medium text-v-warn-ink">
      <FlaskConical className="size-3" strokeWidth={2} />
      Synthetic test transcript (mock provider)
    </span>
  );
}

type SurveyAnswers = NonNullable<CallAnalysis["survey"]>;

const INTENT_LABEL: Record<SchemeIntent, string> = {
  awareness: "Awareness",
  discovery: "Discovery",
  enrolment: "Enrolment",
  utilisation: "Utilisation",
  support: "Support",
  feedback: "Feedback",
};

function formatSurveyAnswer(value: number | boolean | string): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return `${value} / 5`;
  return value;
}

/** Survey answers (city survey or scheme feedback), in the survey's own
 * question order. Question text comes from the catalogue; an id it doesn't
 * know is shown as-is. */
function SurveyAnswersList({ survey }: { survey: SurveyAnswers }) {
  const { catalogue } = useUseCaseCatalogue();
  const def = [...(catalogue?.surveys ?? []), ...(catalogue?.feedback_surveys ?? [])].find(
    (s) => s.id === survey.survey_id,
  );
  const order = def?.questions.map((q) => q.id) ?? [];
  const rank = (id: string) => (order.includes(id) ? order.indexOf(id) : order.length);
  const entries = Object.entries(survey.answers).sort(([a], [b]) => rank(a) - rank(b));

  return (
    <div className="flex flex-col gap-1.5">
      <span className="font-mono text-[10px] uppercase tracking-[.12em] text-v-muted">
        Survey answers · {survey.answered} of {survey.questions}
      </span>
      {entries.length === 0 ? (
        <span className="text-[13px] text-v-muted">No questions answered.</span>
      ) : (
        <ul className="m-0 flex flex-col divide-y divide-v-hairline p-0">
          {entries.map(([id, value]) => (
            <li key={id} className="flex items-start justify-between gap-3 py-1.5 text-[13px] leading-snug">
              <span className="min-w-0 flex-1 text-v-body">{def?.questions.find((q) => q.id === id)?.text ?? id}</span>
              <span className="max-w-[45%] shrink-0 text-right font-medium text-v-fg">{formatSurveyAnswer(value)}</span>
            </li>
          ))}
        </ul>
      )}
      {survey.themes.length > 0 ? (
        <span className="text-xs text-v-muted">Complaints: {survey.themes.join(", ")}</span>
      ) : null}
    </div>
  );
}

/** Outcome for everyone; sentiment, summary and agent feedback only reach
 * roles with recordings:read (the API leaves them out for Viewers). */
function AnalysisPanel({
  analysis,
  synthetic,
  canAnalyse,
  analysing,
  analyseError,
  onAnalyse,
}: {
  analysis: CallAnalysis | null | undefined;
  synthetic: boolean;
  canAnalyse: boolean;
  analysing: boolean;
  analyseError: string;
  onAnalyse: () => void;
}) {
  return (
    <div className="flex flex-col gap-3 rounded-v-md border border-v-line bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-[10px] uppercase tracking-[.12em] text-v-muted">Outcome</span>
          {analysis ? (
            <CallOutcomeBadge analysis={analysis} />
          ) : (
            <span className="text-[13px] text-v-muted">Not analysed yet</span>
          )}
          {analysis?.sentiment ? (
            <span className="text-xs text-v-muted">· Sentiment: {SENTIMENT_LABEL[analysis.sentiment]}</span>
          ) : null}
          {analysis?.switched_to ? (
            <span className="text-xs text-v-muted">· Switched to the {INTENT_LABEL[analysis.switched_to]} path</span>
          ) : null}
        </span>
        {canAnalyse ? (
          <Button variant="ghost" size="sm" onClick={onAnalyse} disabled={analysing}>
            {analysing ? <Spinner light={false} /> : <RefreshCw className="size-3.5" strokeWidth={1.9} />}
            {analysis ? "Analyse again" : "Analyse"}
          </Button>
        ) : null}
      </div>

      {analysis?.summary ? <p className="m-0 text-[13px] leading-relaxed text-v-body">{analysis.summary}</p> : null}

      {/* Only roles with recordings:read get `survey` and `issues` from the API. */}
      {analysis?.survey ? <SurveyAnswersList survey={analysis.survey} /> : null}

      {analysis?.issues && analysis.issues.length > 0 ? (
        <div className="flex flex-col gap-1.5">
          <span className="font-mono text-[10px] uppercase tracking-[.12em] text-v-muted">Problems mentioned</span>
          <div className="flex flex-wrap gap-1.5">
            {analysis.issues.map((issue) => (
              <Badge key={issue} tone="warn">
                {issue}
              </Badge>
            ))}
          </div>
        </div>
      ) : null}

      {analysis?.feedback && analysis.feedback.length > 0 ? (
        <div className="flex flex-col gap-1.5">
          <span className="font-mono text-[10px] uppercase tracking-[.12em] text-v-muted">Agent feedback</span>
          <ul className="m-0 flex list-disc flex-col gap-1 pl-4.5 text-[13px] leading-snug text-v-body">
            {analysis.feedback.map((f, i) => (
              <li key={i}>{f}</li>
            ))}
          </ul>
        </div>
      ) : null}

      {analysis?.engine || synthetic ? (
        <div className="flex flex-wrap items-center gap-2 border-t border-v-hairline pt-2.5 text-[11.5px] text-v-muted">
          {analysis?.engine ? (
            <span>{analysis.engine === "llm" ? "AI analysis" : "Basic analysis (built-in rules)"}</span>
          ) : null}
          {synthetic ? <SyntheticTranscriptLabel /> : null}
        </div>
      ) : null}

      {analyseError ? <span className="text-[12.5px] text-v-danger">{analyseError}</span> : null}
    </div>
  );
}

const WAVEFORM_BARS = 72;

/** Downmixes to mono peak buckets for the waveform bars — cheap enough for a
 * call-length clip and only run once per opened call. */
async function computePeaks(blob: Blob, buckets: number): Promise<number[]> {
  const AudioCtxCtor = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
  const ctx = new AudioCtxCtor();
  try {
    const arrayBuffer = await blob.arrayBuffer();
    const audioBuffer = await ctx.decodeAudioData(arrayBuffer);
    const channel = audioBuffer.getChannelData(0);
    const perBucket = Math.max(1, Math.floor(channel.length / buckets));
    const peaks: number[] = [];
    for (let i = 0; i < buckets; i++) {
      const start = i * perBucket;
      let sum = 0;
      for (let j = 0; j < perBucket; j++) sum += Math.abs(channel[start + j] ?? 0);
      peaks.push(sum / perBucket);
    }
    const max = Math.max(...peaks, 0.0001);
    return peaks.map((p) => Math.max(0.08, Math.min(1, p / max)));
  } finally {
    ctx.close();
  }
}

interface AudioState {
  url: string | null;
  peaks: number[] | null;
  error: string;
  playing: boolean;
  current: number;
  duration: number;
}

/** Waveform + transport controls. Fitts's Law: the whole bar is one large click
 * target for seeking, not a thin scrubber. Play state is always visible
 * (Nielsen's visibility of system status) via the moving playhead and the
 * played/unplayed bar contrast. */
function WaveformPlayer({
  state,
  loading,
  onTogglePlay,
  onSeek,
  onDownload,
  downloading,
}: {
  state: AudioState;
  loading: boolean;
  onTogglePlay: () => void;
  onSeek: (t: number) => void;
  onDownload: () => void;
  downloading: boolean;
}) {
  const trackRef = useRef<HTMLDivElement>(null);
  const progress = state.duration > 0 ? state.current / state.duration : 0;

  function handleSeekClick(e: React.MouseEvent<HTMLDivElement>) {
    const el = trackRef.current;
    if (!el || !state.duration) return;
    const rect = el.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
    onSeek(ratio * state.duration);
  }

  if (state.error) {
    return <div className="rounded-v-md bg-v-fg px-4 py-3 text-[12.5px] text-white/70">{state.error}</div>;
  }

  return (
    <div className="flex items-center gap-3 rounded-v-md bg-v-fg px-4 py-3.5">
      <button
        type="button"
        onClick={onTogglePlay}
        disabled={loading}
        aria-label={loading ? "Loading recording" : state.playing ? "Pause" : "Play"}
        className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white transition-transform hover:bg-white/25 active:scale-90 disabled:cursor-wait"
      >
        {loading ? <Spinner /> : state.playing ? <Pause className="size-4" /> : <Play className="size-4" />}
      </button>

      <div
        ref={trackRef}
        onClick={handleSeekClick}
        role="slider"
        aria-label="Seek"
        aria-valuemin={0}
        aria-valuemax={state.duration}
        aria-valuenow={state.current}
        className={`relative flex h-9 flex-1 items-center gap-[2px] ${state.url ? "cursor-pointer" : "cursor-default"}`}
      >
        {state.peaks ? (
          state.peaks.map((p, i) => {
            const played = i / state.peaks!.length <= progress;
            return (
              <span
                key={i}
                className={`w-full rounded-full transition-colors duration-150 ${played ? "bg-white" : "bg-white/25"}`}
                style={{ height: `${Math.round(p * 100)}%` }}
              />
            );
          })
        ) : (
          <div className="flex h-full w-full items-center gap-0.5">
            {Array.from({ length: WAVEFORM_BARS }).map((_, i) => (
              <span key={i} className={`h-2/5 w-full rounded-full bg-white/15 ${loading ? "animate-pulse" : ""}`} />
            ))}
          </div>
        )}
      </div>

      <span className="shrink-0 font-mono text-[11px] text-white/70">
        {fmtClock(state.current)} / {fmtClock(state.duration)}
      </span>
      <button
        type="button"
        onClick={onDownload}
        disabled={downloading}
        aria-label="Download recording"
        className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/25 disabled:cursor-wait"
      >
        {downloading ? <Spinner /> : <Download className="size-4" strokeWidth={1.75} />}
      </button>
    </div>
  );
}

/** One system or provider recording player. Fetches the recording on the first
 * Play rather than on open, since each fetch is recorded as an audit view. */
function CallRecordingPlayer({
  callId,
  source,
  onPlayback,
  onDownloadError,
}: {
  callId: string;
  source: CallRecordingSource;
  onPlayback?: (state: { playing: boolean; current: number }) => void;
  onDownloadError: (message: string) => void;
}) {
  const [downloading, setDownloading] = useState(false);
  const [loading, setLoading] = useState(false);
  const [audio, setAudio] = useState<AudioState>({
    url: null,
    peaks: null,
    error: "",
    playing: false,
    current: 0,
    duration: 0,
  });
  const audioElRef = useRef<HTMLAudioElement>(null);
  const mountedRef = useRef(false);
  const objectUrlRef = useRef<string | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (objectUrlRef.current) URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    };
  }, []);

  function load() {
    setLoading(true);
    fetchCallRecordingBlob(callId, source.kind)
      .then(async (blob) => {
        if (!mountedRef.current) return;
        const url = URL.createObjectURL(blob);
        objectUrlRef.current = url;
        setAudio((s) => ({ ...s, url, error: "" }));
        try {
          const peaks = await computePeaks(blob, WAVEFORM_BARS);
          if (mountedRef.current) setAudio((s) => ({ ...s, peaks }));
        } catch {
          /* waveform is a bonus */
        }
      })
      .catch((err) => {
        if (mountedRef.current) {
          setAudio((s) => ({
            ...s,
            error: err instanceof Error ? err.message : "Recording unavailable.",
          }));
        }
      })
      .finally(() => {
        if (mountedRef.current) setLoading(false);
      });
  }

  function togglePlay() {
    if (!audio.url) {
      if (!loading) load();
      return;
    }
    const el = audioElRef.current;
    if (!el) return;
    if (audio.playing) {
      el.pause();
      return;
    }
    el.play().catch(() => {
      /* blocked or interrupted; the Play button stays available */
    });
  }

  function seekTo(t: number) {
    const el = audioElRef.current;
    if (!el || !audio.duration) return;
    el.currentTime = Math.min(audio.duration, Math.max(0, t));
    if (!audio.playing) el.play();
  }

  function download() {
    onDownloadError("");
    setDownloading(true);
    downloadCallRecording(callId, source.kind)
      .catch((err) => onDownloadError(err instanceof Error ? err.message : "Download failed."))
      .finally(() => setDownloading(false));
  }

  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-[11px] font-medium uppercase tracking-[.06em] text-v-muted">
        {source.label} recording
      </span>
      <WaveformPlayer
        state={audio}
        loading={loading}
        onTogglePlay={togglePlay}
        onSeek={seekTo}
        onDownload={download}
        downloading={downloading}
      />
      {audio.url ? (
        <audio
          ref={audioElRef}
          src={audio.url}
          // Mounted only after the user presses Play.
          autoPlay
          onPlay={() => {
            setAudio((s) => ({ ...s, playing: true }));
            onPlayback?.({ playing: true, current: audio.current });
          }}
          onPause={() => {
            setAudio((s) => ({ ...s, playing: false }));
            onPlayback?.({ playing: false, current: audio.current });
          }}
          onTimeUpdate={(e) => {
            const current = e.currentTarget.currentTime;
            setAudio((s) => ({ ...s, current }));
            if (audio.playing) onPlayback?.({ playing: true, current });
          }}
          onLoadedMetadata={(e) => {
            const duration = e.currentTarget.duration || 0;
            setAudio((s) => ({ ...s, duration }));
          }}
          onEnded={() => {
            setAudio((s) => ({ ...s, playing: false }));
            onPlayback?.({ playing: false, current: audio.current });
          }}
          className="hidden"
        />
      ) : null}
    </div>
  );
}

function TranscriptBubble({
  line,
  active,
  onSeek,
}: {
  line: TranscriptLine;
  active: boolean;
  onSeek: (t: number) => void;
}) {
  const isUser = line.role === "user";
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (active) ref.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [active]);

  return (
    <div
      ref={ref}
      className={`flex items-start gap-2.5 ${isUser ? "flex-row-reverse" : ""}`}
    >
      <span
        className={`flex size-7 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold ${
          isUser ? "bg-v-accent text-white" : "bg-v-soft text-v-muted-2"
        }`}
      >
        {isUser ? "U" : "A"}
      </span>
      <div className={`flex max-w-[75%] flex-col gap-1 ${isUser ? "items-end" : "items-start"}`}>
        <span className="font-mono text-[10px] text-v-muted">{formatClockLabel(line.timestamp)}</span>
        <button
          type="button"
          onClick={() => onSeek(line.offsetSeconds)}
          title="Play from here"
          className={`cursor-pointer rounded-v-sm px-3.5 py-2.5 text-left text-[13px] leading-relaxed transition-all ${
            isUser
              ? `bg-v-accent text-white hover:bg-v-accent-deep ${active ? "ring-2 ring-v-accent-deep ring-offset-1" : ""}`
              : `border bg-white text-v-fg hover:border-v-accent ${active ? "border-v-accent ring-2 ring-v-accent/30" : "border-v-line"}`
          }`}
        >
          {line.content}
        </button>
      </div>
    </div>
  );
}

const ACTIVITY_PAGE_SIZE = 200;
const ACTIVITY_DAYS = 365;

/** Audit events for this call over the last 365 days (admins only). */
function CallActivity({ callId }: { callId: string }) {
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [descriptions, setDescriptions] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  // Fixed at mount so every page uses the same time range.
  const [query] = useState(() => {
    const now = Date.now();
    return {
      target_type: "call",
      target_id: callId,
      from: new Date(now - ACTIVITY_DAYS * 24 * 60 * 60 * 1000).toISOString(),
      to: new Date(now).toISOString(),
      limit: ACTIVITY_PAGE_SIZE,
    };
  });

  useEffect(() => {
    let cancelled = false;
    Promise.all([listAuditEvents(query), listAuditEventTypes()])
      .then(([page, types]) => {
        if (cancelled) return;
        setEvents(page.events);
        setCursor(page.next_cursor);
        setDescriptions(Object.fromEntries(types.map((t) => [t.name, t.description])));
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load activity for this call.");
      });
    return () => {
      cancelled = true;
    };
  }, [query]);

  function loadMore() {
    if (!cursor) return;
    setLoadingMore(true);
    listAuditEvents({ ...query, cursor })
      .then((page) => {
        setEvents((prev) => [...(prev ?? []), ...page.events]);
        setCursor(page.next_cursor);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load more activity."))
      .finally(() => setLoadingMore(false));
  }

  if (error) return <p className="py-8 text-center text-sm text-v-muted">{error}</p>;
  if (events === null) {
    return (
      <div className="flex items-center justify-center gap-2 py-8 text-sm text-v-muted">
        <Spinner light={false} /> Loading activity…
      </div>
    );
  }
  if (events.length === 0) {
    return <p className="py-8 text-center text-sm text-v-muted">No activity recorded for this call in the last 365 days.</p>;
  }
  return (
    <div className="flex flex-col gap-3">
      <ul className="flex flex-col gap-2.5">
        {events.map((event) => (
          <li key={event.id} className="flex items-start justify-between gap-4 border-b border-v-line pb-2.5">
            <span className="flex min-w-0 flex-col gap-0.5">
              <span className="truncate text-[13px] font-medium text-v-fg">{event.actor.id}</span>
              <span className="text-xs text-v-muted">{descriptions[event.type] ?? event.type}</span>
            </span>
            <span className="flex shrink-0 flex-col items-end gap-1">
              <span className="text-xs text-v-muted">{formatDateTime(event.ts, { seconds: true })}</span>
              {event.outcome === "failure" ? <Badge tone="danger">{event.outcome}</Badge> : null}
            </span>
          </li>
        ))}
      </ul>
      {cursor ? (
        <Button type="button" variant="ghost" size="sm" className="self-center" onClick={loadMore} disabled={loadingMore}>
          {loadingMore ? <Spinner light={false} /> : null}
          Load more
        </Button>
      ) : null}
    </div>
  );
}

export function CallDetailSheet({
  call: initialCall,
  onClose,
  onCallUpdated,
  showTelemetryLink = true,
}: {
  call: CallLogItem;
  onClose: () => void;
  /** Called with the refreshed call after "Analyse again", so lists can update. */
  onCallUpdated?: (call: CallLogItem) => void;
  /** Hide the "View Call Telemetry" link when the sheet is already opened
   * from the Telemetry page itself — linking back to where you already are. */
  showTelemetryLink?: boolean;
}) {
  const { can } = usePermissions();
  // Recordings, transcripts and the full analysis: Super admin, Admin, Campaign manager.
  const canListen = can("recordings:read");
  const [call, setCall] = useState(initialCall);
  const [analysing, setAnalysing] = useState(false);
  const [analyseError, setAnalyseError] = useState("");
  // The Activity tab (audit events) is for org admins; the API re-checks the role.
  const { session } = useAuth();
  const isAdmin = isOrgAdmin(session);
  type Tab = "transcript" | "details" | "activity";
  const tabs: readonly Tab[] = [
    ...(canListen ? (["transcript"] as const) : []),
    "details",
    ...(isAdmin ? (["activity"] as const) : []),
  ];
  const [tab, setTab] = useState<Tab>(canListen ? "transcript" : "details");
  const [transcript, setTranscript] = useState<TranscriptLine[] | null>(null);
  const [transcriptError, setTranscriptError] = useState("");
  const [downloadingTranscript, setDownloadingTranscript] = useState(false);
  const [downloadError, setDownloadError] = useState<{ callId: string; message: string } | null>(null);
  const reportDownloadError = (message: string) =>
    setDownloadError(message ? { callId: call.call_id, message } : null);
  const visibleDownloadError = downloadError?.callId === call.call_id ? downloadError.message : "";
  const recordingSources = useMemo(() => availableCallRecordings(call), [call]);
  const [syncPlayback, setSyncPlayback] = useState({ playing: false, current: 0 });
  const [hasLatencyData, setHasLatencyData] = useState(false);

  // The backend caches each translation beside the call's transcript in the
  // org's own storage (keyed by language + prompt version), so reopening a
  // call doesn't re-pay the LLM cost. `translation.result.lines` holds
  // already-structured TranscriptLine[], not free text: the LLM path
  // parses + validates its response before ever setting the result, so
  // rendering never needs to re-parse or guess at a possibly-corrupted shape.
  const translation = useTranscriptTranslation<TranscriptLine>();
  // Always the viewer's own browser language — no manual picker. General LLMs
  // don't reliably support low-resource
  // languages like Bhili or Dogri; letting users pick from the full catalog
  // silently produced wrong-language output (e.g. Marathi/Bhojpuri substituted
  // for Bhili) instead of a clear error. Restricting to the browser's own
  // language avoids that gap entirely. Guarded for a future server-rendered
  // variant of this component, though today it only ever mounts client-side.
  const targetLang = translationTargetLang();

  useEffect(() => {
    let cancelled = false;
    setHasLatencyData(false);
    getCallMetrics(call.call_id)
      .then(() => {
        if (!cancelled) setHasLatencyData(true);
      })
      .catch(() => {
        /* 404/no metrics yet — leave the telemetry link hidden for this call. */
      });
    return () => {
      cancelled = true;
    };
  }, [call.call_id]);

  useEffect(() => {
    if (!canListen) return;
    let cancelled = false;
    setTranscript(null);
    setTranscriptError("");
    // Reset translation state on call change too — a stale translation from
    // the previous call must never leak into the newly-opened one. `targetLang`
    // is deliberately NOT reset here: it's derived once from the browser's
    // locale, not a user choice, so there's nothing to re-derive per call.
    translation.reset();
    fetchCallTranscriptText(call.call_id)
      .then((text) => {
        if (cancelled) return;
        setTranscript(parseTranscript(text));
      })
      .catch((err) => {
        if (!cancelled) setTranscriptError(err instanceof Error ? err.message : "No transcript available.");
      });
    return () => {
      cancelled = true;
    };
    // translation.reset is stable (useCallback with no deps inside the hook);
    // depending on the whole translation object would rerun this on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [call.call_id, canListen, translation.reset]);

  async function analyse() {
    setAnalysing(true);
    setAnalyseError("");
    try {
      const updated = await analyzeCall(call.call_id);
      setCall(updated);
      onCallUpdated?.(updated);
    } catch (err) {
      setAnalyseError(err instanceof Error ? err.message : "Couldn't analyse this call.");
    } finally {
      setAnalysing(false);
    }
  }

  // Until access loads every permission reads as granted; fall back cleanly.
  const shownTab: Tab = canListen || tab !== "transcript" ? tab : "details";
  const synthetic = (call.transcript_source ?? call.analysis?.transcript_source) === "synthetic_mock";

  const activeIndex = useMemo(() => {
    if (!transcript || !syncPlayback.playing) return -1;
    let idx = -1;
    for (let i = 0; i < transcript.length; i++) {
      if (transcript[i]!.offsetSeconds <= syncPlayback.current) idx = i;
      else break;
    }
    return idx;
  }, [transcript, syncPlayback]);

  const detailRows = useMemo(
    () => [
      { label: "Call ID", value: call.call_id },
      { label: "Provider call SID", value: call.provider_call_sid ?? "–" },
      { label: "Telephony provider", value: call.telephony_provider ?? "–" },
      { label: "Call response", value: call.call_response ?? "–" },
      ...(call.campaign_id
        ? [
            {
              label: "Campaign",
              value: call.campaign_name ?? call.campaign_id,
            },
          ]
        : []),
      { label: "From", value: displayFromNumber(call) },
      { label: "To", value: displayToNumber(call) },
      { label: "Started", value: formatDateTime(call.start_time_utc ?? call.created_at) },
      { label: "Ended", value: formatDateTime(call.end_time_utc) },
      { label: "Duration", value: formatDuration(call.duration) },
      ...(call.error_message ? [{ label: "Error", value: call.error_message }] : []),
      ...(Object.keys(call.custom_variables ?? {}).length
        ? [{ label: "Custom variables", value: JSON.stringify(call.custom_variables) }]
        : []),
    ],
    [call],
  );

  function downloadTranscript() {
    reportDownloadError("");
    setDownloadingTranscript(true);
    downloadCallTranscript(call.call_id)
      .catch((err) => reportDownloadError(err instanceof Error ? err.message : "Download failed."))
      .finally(() => setDownloadingTranscript(false));
  }

  /** Translates the whole transcript in one LLM request so every line is
   * translated with the full conversation as context. A response that
   * doesn't parse back into the same number of
   * transcript lines surfaces an explicit error rather than silently
   * reverting to the original transcript, since a spinner that stops with
   * nothing visibly different looks exactly like the app doing nothing. */
  async function handleTranslate() {
    if (!transcript || transcript.length === 0) return;

    await translation.translate(targetLang, {
      originalLines: transcript,
      callId: call.call_id,
      fromParsedLine: (line) => line,
    });
  }

  // A cached translation is only valid for the language it was produced in —
  // if targetLang ever changed mid-session (it currently doesn't; there's no
  // picker, it's fixed from navigator.language), this check keys off the
  // language so a stale-language result is never shown as current.
  const hasCachedTranslation = translation.hasCachedTranslation(targetLang);

  function translateButtonLabel(): string {
    if (translation.showing) return "Show original";
    if (hasCachedTranslation) return "Show translation";
    return "Translate";
  }

  function onTranslateButtonClick(): void {
    if (translation.showing) translation.setShowing(false);
    else if (hasCachedTranslation) translation.setShowing(true);
    else handleTranslate();
  }

  return (
    <Sheet open onClose={onClose} widthClassName="max-w-xl">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-v-line px-5 py-4">
        <span className="flex min-w-0 items-center gap-3">
          <button
            type="button"
            aria-label="Close"
            onClick={onClose}
            className="flex size-8 shrink-0 cursor-pointer items-center justify-center rounded-v-sm text-v-muted transition-colors hover:bg-v-soft hover:text-v-fg"
          >
            <ArrowLeft className="size-4" strokeWidth={1.75} />
          </button>
          <span className="flex min-w-0 flex-col gap-0.5">
            <span className="truncate text-[17px] font-semibold tracking-tight">
              {call.agent_name ?? call.agent_id}
            </span>
            <span className="text-xs font-light text-v-muted">
              {formatDateTime(call.start_time_utc ?? call.created_at)}
            </span>
          </span>
        </span>
        {showTelemetryLink && can("telemetry:read") ? (
          hasLatencyData ? (
            <Link
              href={`/telemetry?call=${encodeURIComponent(call.call_id)}`}
              className="flex shrink-0 items-center gap-2 rounded-v-md border border-v-line px-3 py-[7px] text-xs font-medium text-white bg-[#122347] transition-colors duration-[120ms] hover:bg-[#182c5b] hover:text-white"
            >
              <TelemetryButtonIcon />
              <span className="ml-2">
                <span className="max-sm:hidden">View Call </span>Telemetry
              </span>
            </Link>
          ) : (
            <Tooltip text="No latency data recorded for this call yet.">
              <span
                aria-disabled="true"
                className="flex shrink-0 cursor-not-allowed items-center gap-2 rounded-v-md border border-v-line px-3 py-[7px] text-xs font-medium text-v-faint opacity-60"
              >
                <TelemetryButtonIcon />
                <span className="ml-2">
                <span className="max-sm:hidden">View Call </span>Telemetry
              </span>
              </span>
            </Tooltip>
          )
        ) : null}
      </div>

      {/* Phones scroll the whole body as one; the recordings and analysis
          would otherwise leave the transcript only a sliver. */}
      <div className="flex min-h-0 flex-1 flex-col max-sm:overflow-y-auto max-sm:overscroll-contain">
        <div className="flex shrink-0 flex-col gap-4 px-5 pt-5">
          {/* Recordings only reach roles with recordings:read. */}
          {canListen ? (
            recordingSources.length > 0 ? (
              <div className="flex flex-col gap-3">
                {recordingSources.map((src) => (
                  <CallRecordingPlayer
                    key={`${call.call_id}:${src.kind}`}
                    callId={call.call_id}
                    source={src}
                    onPlayback={setSyncPlayback}
                    onDownloadError={reportDownloadError}
                  />
                ))}
              </div>
            ) : (
              <div className="rounded-v-md bg-v-fg px-4 py-3 text-[12.5px] text-white/70">
                No recording available.
              </div>
            )
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-v-muted">
              {formatDateTime(call.start_time_utc ?? call.created_at)}
            </span>
            <CallTypeBadge type={call.call_type} />
            <Badge tone={statusTone(call)}>{callStatusLabel(call)}</Badge>
            {call.campaign_id ? (
              <Link
                href={`/batches?campaign=${encodeURIComponent(call.campaign_id)}`}
                className="rounded-v-sm border border-v-line bg-v-soft px-2 py-0.5 text-[11px] font-medium text-v-accent hover:underline"
              >
                {call.campaign_name ?? "Campaign"}
              </Link>
            ) : null}
          </div>

          <div className="scrollbar-thin max-h-[40vh] overflow-y-auto overscroll-contain max-sm:max-h-none max-sm:overflow-visible">
            <AnalysisPanel
              analysis={call.analysis}
              synthetic={synthetic}
              canAnalyse={canListen}
              analysing={analysing}
              analyseError={analyseError}
              onAnalyse={() => void analyse()}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-x-4 border-b border-v-line">
            <div className="flex gap-4">
              {tabs.map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTab(t)}
                  className={`cursor-pointer border-b-2 px-1 pb-2.5 text-[13.5px] font-medium capitalize transition-colors ${
                    shownTab === t
                      ? "border-v-fg text-v-fg"
                      : "border-transparent text-v-muted hover:text-v-fg"
                  }`}
                >
                  {t}
                </button>
              ))}
            </div>
            {shownTab === "transcript" && transcript && transcript.length > 0 ? (
              <div className="mb-2 flex items-center gap-3">
                <button
                  type="button"
                  onClick={onTranslateButtonClick}
                  disabled={translation.loading}
                  className="flex cursor-pointer items-center gap-1.5 text-xs font-medium text-v-muted hover:text-v-accent disabled:cursor-not-allowed disabled:opacity-60"
                >
                  {translation.loading ? <Spinner light={false} /> : <Languages className="size-3.5" strokeWidth={1.75} />}
                  {translateButtonLabel()}
                </button>
                <button
                  type="button"
                  onClick={downloadTranscript}
                  disabled={downloadingTranscript}
                  className="flex cursor-pointer items-center gap-1.5 text-xs font-medium text-v-muted hover:text-v-accent disabled:cursor-wait disabled:opacity-60"
                >
                  <Download className="size-3.5" strokeWidth={1.75} />
                  Export
                </button>
              </div>
            ) : null}
          </div>
          {visibleDownloadError ? (
            <p role="alert" className="text-xs text-v-danger">
              {visibleDownloadError}
            </p>
          ) : null}
        </div>

        <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-4 max-sm:flex-none max-sm:overflow-visible">
          {shownTab === "transcript" && synthetic && transcript && transcript.length > 0 ? (
            <div className="mb-3">
              <SyntheticTranscriptLabel />
            </div>
          ) : null}

          {shownTab === "transcript" ? (
            transcriptError ? (
              <p className="py-8 text-center text-sm text-v-muted">{transcriptError}</p>
            ) : transcript === null ? (
              <div className="flex items-center justify-center gap-2 py-8 text-sm text-v-muted">
                <Spinner light={false} /> Loading transcript…
              </div>
            ) : transcript.length === 0 ? (
              <p className="py-8 text-center text-sm text-v-muted">No transcript for this call.</p>
            ) : (
              <>
              {translation.error ? (
                <p className="py-2 text-center text-xs text-v-danger">{translation.error}</p>
              ) : null}
              <div className="flex flex-col gap-4 rounded-v-md bg-v-soft/40 p-4">
                {(translation.showing && translation.result ? translation.result.lines : transcript).map((line, i) => (
                  <TranscriptBubble
                    key={i}
                    line={line}
                    active={i === activeIndex}
                    onSeek={() => {
                      /* Dual recording players — seek stays on the player controls. */
                    }}
                  />
                ))}
              </div>
              </>
            )
          ) : shownTab === "activity" ? (
            <CallActivity key={call.call_id} callId={call.call_id} />
          ) : (
            <dl className="flex flex-col gap-3">
              {detailRows.map((row) => (
                <div
                  key={row.label}
                  className="flex items-start justify-between gap-4 border-b border-v-line pb-2.5"
                >
                  <dt className="shrink-0 font-mono text-[10px] uppercase tracking-[.1em] text-v-muted">
                    {row.label}
                  </dt>
                  <dd className="min-w-0 break-words text-right text-[13px] font-medium text-v-fg">
                    {row.value}
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </div>
    </Sheet>
  );
}
