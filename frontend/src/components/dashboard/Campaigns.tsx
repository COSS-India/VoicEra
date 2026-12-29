"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { csvParse } from "d3";
import {
  AlertCircle,
  BarChart3,
  Download,
  LayoutGrid,
  List,
  Trash2,
  Upload,
} from "lucide-react";
import { CampaignAnalyticsDialog } from "@/components/dashboard/CampaignAnalyticsDialog";
import { ObdReportDialog, ObdStatusDialog } from "@/components/dashboard/ObdCampaignDialogs";
import { Button, IconButton } from "@/components/ui/Button";
import { StatCard } from "@/components/ui/Card";
import { Badge } from "@/components/ui/Badge";
import { ProgressBar } from "@/components/ui/ProgressBar";
import { Dialog, DialogHeader } from "@/components/ui/Dialog";
import { Select } from "@/components/ui/Select";
import { Input } from "@/components/ui/Field";
import { Switch } from "@/components/ui/Switch";
import { Spinner } from "@/components/ui/Spinner";
import { Tooltip } from "@/components/ui/Tooltip";
import { useCampaigns } from "@/hooks/useCampaigns";
import { listAgents } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import type {
  AgentApiResponse,
  CampaignApiResponse,
  CampaignRetryConfig,
  CampaignScheduleConfig,
  CampaignScheduleSlot,
  CampaignState,
  CreateCampaignPayload,
  ObdCampaignConfig,
} from "@/lib/api-types";

const CAMPAIGN_CSV_MAX_BYTES = 25 * 1024 * 1024; // matches backend settings.CAMPAIGN_MAX_CSV_BYTES
const STATES: CampaignState[] = ["created", "syncing", "running", "paused", "completed", "failed"];
const FILTERS = ["All", ...STATES] as const;
type Filter = (typeof FILTERS)[number];

function stateTone(state: CampaignState) {
  if (state === "running") return "live" as const;
  if (state === "completed" || state === "syncing") return "accent" as const;
  if (state === "failed") return "danger" as const;
  return "neutral" as const;
}

function stateLabel(state: CampaignState) {
  return state.charAt(0).toUpperCase() + state.slice(1);
}

function campaignStateLabel(c: CampaignApiResponse, obd: boolean) {
  if (obd && c.state === "syncing") return "Submitting";
  if (obd && c.state === "running") return "Dialing";
  return stateLabel(c.state);
}

function obdSubmitted(c: CampaignApiResponse): boolean {
  const meta = c.orchestrator_metadata ?? {};
  const ids = meta.bulk_obd_campaign_ids;
  if (Array.isArray(ids) && ids.some((id) => String(id ?? "").trim())) return true;
  const handles = meta.bulk_provider_handles;
  if (handles && typeof handles === "object" && String((handles as { campain_key?: unknown }).campain_key ?? "").trim()) {
    return true;
  }
  return false;
}

function obdIngestSent(c: CampaignApiResponse): number {
  const sent = c.orchestrator_metadata?.ingest_sent_count;
  return typeof sent === "number" ? sent : Number(sent) || 0;
}

function progressPct(c: CampaignApiResponse): number {
  if (!c.total_rows) return 0;
  return (c.processed_rows / c.total_rows) * 100;
}

function obdProgressPct(c: CampaignApiResponse): number {
  if (!c.total_rows) return 0;
  if (c.state === "syncing" || c.orchestrator_metadata?.bulk_ingest_status !== "completed") {
    return (obdIngestSent(c) / c.total_rows) * 100;
  }
  return (c.processed_rows / c.total_rows) * 100;
}

const TIMEZONE_OPTIONS = [
  { value: "Asia/Kolkata", label: "IST (Asia/Kolkata)" },
  { value: "UTC", label: "UTC" },
  { value: "America/New_York", label: "America/New_York" },
  { value: "America/Los_Angeles", label: "America/Los_Angeles" },
  { value: "Europe/London", label: "Europe/London" },
] as const;

const DEFAULT_RETRY_CONFIG: CampaignRetryConfig = {
  enabled: true,
  max_retries: 2,
  retry_delay_seconds: 120,
  retry_on_busy: true,
  retry_on_no_answer: true,
  retry_on_voicemail: false,
};

/** API slots are per weekday (0=Mon … 6=Sun); expand one daily window to every day. */
function slotsForEveryday(start_time: string, end_time: string): CampaignScheduleSlot[] {
  return Array.from({ length: 7 }, (_, day_of_week) => ({
    day_of_week,
    start_time,
    end_time,
  }));
}

const DEFAULT_SCHEDULE_CONFIG: CampaignScheduleConfig = {
  enabled: false,
  timezone: "Asia/Kolkata",
  slots: slotsForEveryday("09:00", "17:00"),
};

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/** Default OBD window: now → +1 hour in local calendar (IST for India users). */
function defaultObdConfig(): ObdCampaignConfig {
  const start = new Date();
  const end = new Date(start.getTime() + 60 * 60 * 1000);
  const dateOf = (d: Date) =>
    `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  const timeOf = (d: Date) =>
    `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
  return {
    description: "VoicERA VI campaign",
    fromdate: dateOf(start),
    todate: dateOf(end),
    fromtime: timeOf(start),
    totime: timeOf(end),
    dialtimeout: 30,
    retrycount: 1,
    retryintervalvalue: 5,
    retryintervaltype: 0,
  };
}

function isViAgent(agent: AgentApiResponse | undefined): boolean {
  return (agent?.telephony?.provider || "").toLowerCase() === "vi";
}

/** OBD / bulk-provider campaigns (e.g. VI). */
function isObdCampaign(
  campaign: CampaignApiResponse,
  agentById: Record<string, AgentApiResponse>,
): boolean {
  const meta = campaign.orchestrator_metadata;
  if (meta && typeof meta === "object" && meta.obd_config) return true;
  if ((campaign.telephony_provider || "").toLowerCase() === "vi") return true;
  return isViAgent(agentById[campaign.agent_id]);
}

// --- Upload → preview → details dialog -------------------------------------

type UploadStep = "select" | "preview" | "details";

function UploadCampaignDialog({
  open,
  agents,
  uploading,
  creating,
  onUploadCsv,
  onCreate,
  onClose,
}: {
  open: boolean;
  agents: AgentApiResponse[];
  uploading: boolean;
  creating: boolean;
  onUploadCsv: (file: File) => Promise<{ source_id: string; filename: string; contact_rows: number } | null>;
  onCreate: (payload: CreateCampaignPayload) => Promise<boolean>;
  onClose: () => void;
}) {
  const [step, setStep] = useState<UploadStep>("select");
  const [dragOver, setDragOver] = useState(false);
  const [parseError, setParseError] = useState("");
  const [pendingFile, setPendingFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [previewRows, setPreviewRows] = useState<string[][]>([]);
  const [totalRows, setTotalRows] = useState(0);
  const [uploadResult, setUploadResult] = useState<{ source_id: string; filename: string; contact_rows: number } | null>(
    null,
  );
  const [name, setName] = useState("");
  const [agentId, setAgentId] = useState("");
  const [rateLimit, setRateLimit] = useState(1);
  const [maxConcurrency, setMaxConcurrency] = useState(5);
  const [retryConfig, setRetryConfig] = useState<CampaignRetryConfig>(DEFAULT_RETRY_CONFIG);
  const [scheduleConfig, setScheduleConfig] = useState<CampaignScheduleConfig>(DEFAULT_SCHEDULE_CONFIG);
  const [obdConfig, setObdConfig] = useState<ObdCampaignConfig>(defaultObdConfig);
  const inputRef = useRef<HTMLInputElement>(null);

  const eligibleAgents = useMemo(
    () => agents.filter((a) => a.agent_category === "telephony" && a.linked_phone_number),
    [agents],
  );
  const selectedAgent = useMemo(
    () => eligibleAgents.find((a) => a.agent_id === agentId),
    [eligibleAgents, agentId],
  );
  const viSelected = isViAgent(selectedAgent);
  const hasPhoneColumn = headers.includes("phone_number");
  const scheduleWindow = scheduleConfig.slots[0] ?? { start_time: "09:00", end_time: "17:00" };

  function reset() {
    setStep("select");
    setDragOver(false);
    setParseError("");
    setPendingFile(null);
    setHeaders([]);
    setPreviewRows([]);
    setTotalRows(0);
    setUploadResult(null);
    setName("");
    setAgentId("");
    setRateLimit(1);
    setMaxConcurrency(5);
    setRetryConfig(DEFAULT_RETRY_CONFIG);
    setScheduleConfig(DEFAULT_SCHEDULE_CONFIG);
    setObdConfig(defaultObdConfig());
  }

  function patchObd<K extends keyof ObdCampaignConfig>(key: K, value: ObdCampaignConfig[K]) {
    setObdConfig((prev) => ({ ...prev, [key]: value }));
  }

  function patchRetry<K extends keyof CampaignRetryConfig>(key: K, value: CampaignRetryConfig[K]) {
    setRetryConfig((prev) => ({ ...prev, [key]: value }));
  }

  function patchScheduleWindow(patch: { start_time?: string; end_time?: string }) {
    setScheduleConfig((prev) => {
      const start = patch.start_time ?? prev.slots[0]?.start_time ?? "09:00";
      const end = patch.end_time ?? prev.slots[0]?.end_time ?? "17:00";
      return { ...prev, slots: slotsForEveryday(start, end) };
    });
  }

  function handleClose() {
    reset();
    onClose();
  }

  async function handleFile(file: File) {
    if (!file.name.toLowerCase().endsWith(".csv")) {
      setParseError("Only CSV files are supported.");
      setPendingFile(null);
      return;
    }
    if (file.size > CAMPAIGN_CSV_MAX_BYTES) {
      setParseError(`File is too large (max ${CAMPAIGN_CSV_MAX_BYTES / (1024 * 1024)} MB).`);
      setPendingFile(null);
      return;
    }
    setParseError("");
    setPendingFile(file);
    try {
      const text = await file.text();
      const parsed = csvParse(text);
      const cols = parsed.columns ?? [];
      setHeaders(cols);
      setPreviewRows(
        parsed.slice(0, 10).map((row: Record<string, string>) => cols.map((h: string) => String(row[h] ?? ""))),
      );
      setTotalRows(parsed.length);
      setStep("preview");
    } catch {
      setParseError("Couldn't read this CSV — check the file and try again.");
      setPendingFile(null);
    }
  }

  async function confirmUpload() {
    if (!pendingFile) return;
    const result = await onUploadCsv(pendingFile);
    if (result) {
      setUploadResult(result);
      setStep("details");
    }
  }

  async function confirmCreate() {
    if (!uploadResult || !name.trim() || !agentId) return;
    const payload: CreateCampaignPayload = {
      name: name.trim(),
      agent_id: agentId,
      source_type: "csv",
      source_id: uploadResult.source_id,
    };
    if (viSelected) {
      payload.obd_config = {
        ...obdConfig,
        description: obdConfig.description.trim() || "VoicERA VI campaign",
        retryintervaltype: 0,
      };
    } else {
      payload.rate_limit_per_second = rateLimit;
      payload.max_concurrency = maxConcurrency;
      payload.retry_config = retryConfig;
      if (scheduleConfig.enabled) {
        payload.schedule_config = scheduleConfig;
      }
    }
    const ok = await onCreate(payload);
    if (ok) handleClose();
  }

  return (
    <Dialog open={open} onClose={handleClose} widthClassName="max-w-2xl">
      <DialogHeader
        title="New campaign"
        subtitle={
          step === "select"
            ? "Upload a CSV of contacts to call."
            : step === "preview"
              ? "Check the contacts before uploading."
              : "Name it and pick which agent calls."
        }
        onClose={handleClose}
      />
      <div className="flex flex-col gap-4 p-5">
        {step === "select" ? (
          <>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragOver(false);
                const file = e.dataTransfer.files[0];
                if (file) handleFile(file);
              }}
              onClick={() => inputRef.current?.click()}
              className={`flex cursor-pointer flex-col items-center gap-2 rounded-v-md border border-dashed p-10 text-center transition-colors ${
                dragOver ? "border-v-accent bg-v-pale" : "border-v-line bg-v-soft hover:border-v-accent"
              }`}
            >
              <Upload className="size-5 text-v-muted" strokeWidth={1.75} />
              <span className="text-sm font-semibold">
                {pendingFile ? pendingFile.name : "Drop a CSV here"}
              </span>
              <span className="text-xs text-v-muted">
                Needs a &quot;phone_number&quot; column · up to 25 MB
              </span>
              <input
                ref={inputRef}
                type="file"
                accept=".csv,text/csv"
                className="hidden"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  if (file) handleFile(file);
                  e.target.value = "";
                }}
              />
            </div>
            <p className="text-center text-xs text-v-muted">
              Need a template?{" "}
              <a
                href="/samples/sample_phone_numbers.csv"
                download="sample_phone_numbers.csv"
                onClick={(e) => e.stopPropagation()}
                className="inline-flex items-center gap-1 font-medium text-v-accent hover:underline"
              >
                <Download className="size-3" strokeWidth={1.75} />
                Download sample CSV
              </a>
            </p>
            {parseError ? <p className="text-sm text-v-danger">{parseError}</p> : null}
          </>
        ) : null}

        {step === "preview" ? (
          <>
            <div className="flex items-center justify-between gap-3">
              <span className="flex flex-col gap-0.5">
                <span className="text-sm font-semibold">{pendingFile?.name}</span>
                <span className="text-xs text-v-muted">{totalRows.toLocaleString()} rows parsed</span>
              </span>
              <Button variant="ghost" size="sm" onClick={() => setStep("select")}>
                Choose a different file
              </Button>
            </div>

            {!hasPhoneColumn ? (
              <p className="flex items-start gap-1.5 rounded-v-md border border-v-danger-line bg-v-danger-pale px-3.5 py-2.5 text-sm text-v-danger">
                <AlertCircle className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} />
                This CSV needs a column named &quot;phone_number&quot; — choose a different file.
              </p>
            ) : null}

            <div className="overflow-x-auto rounded-v-md border border-v-line">
              <table className="w-full min-w-[480px] border-collapse text-xs">
                <thead>
                  <tr className="border-b border-v-line bg-v-soft text-left font-mono uppercase tracking-[.08em] text-v-muted">
                    {headers.map((h) => (
                      <th key={h} className="whitespace-nowrap px-3 py-2 font-medium">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {previewRows.map((row, i) => (
                    <tr key={i} className="border-b border-v-line last:border-b-0">
                      {row.map((cell, j) => (
                        <td key={j} className="whitespace-nowrap px-3 py-2">
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex justify-end gap-2 border-t border-v-line pt-4">
              <Button variant="ghost" size="sm" onClick={handleClose}>
                Cancel
              </Button>
              <Button size="sm" disabled={!hasPhoneColumn || uploading} onClick={confirmUpload}>
                {uploading ? <Spinner /> : <Upload className="size-3.5" strokeWidth={1.75} />}
                Confirm upload
              </Button>
            </div>
          </>
        ) : null}

        {step === "details" ? (
          <>
            <p className="text-sm text-v-muted">
              <strong className="font-semibold text-v-fg">{uploadResult?.contact_rows.toLocaleString()}</strong>{" "}
              contacts ready to call.
            </p>

            <label className="flex flex-col gap-1.5 text-[13px] font-medium">
              Campaign name
              <Input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Kharif advisory — Belagavi"
              />
            </label>

            <label className="flex flex-col gap-1.5 text-[13px] font-medium">
              Agent
              <Select value={agentId} onChange={(e) => setAgentId(e.target.value)} disabled={eligibleAgents.length === 0}>
                <option value="">Select an agent…</option>
                {eligibleAgents.map((a) => (
                  <option key={a.agent_id} value={a.agent_id}>
                    {a.name}
                  </option>
                ))}
              </Select>
              {eligibleAgents.length === 0 ? (
                <span className="text-xs font-light text-v-muted">
                  No telephony agent has a linked phone number yet — attach one under Agents first.
                </span>
              ) : null}
            </label>

            {viSelected ? (
              <div className="flex flex-col gap-4 rounded-v-md border border-v-line bg-v-soft p-3.5">
                <span className="text-xs font-semibold uppercase tracking-[.08em] text-v-muted">
                  OBD campaign settings
                </span>

                <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                  Description
                  <Input
                    value={obdConfig.description}
                    onChange={(e) => patchObd("description", e.target.value)}
                    placeholder="VoicERA VI campaign"
                  />
                </label>

                <div className="grid grid-cols-2 gap-3">
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    From date
                    <Input
                      type="date"
                      value={obdConfig.fromdate}
                      onChange={(e) => patchObd("fromdate", e.target.value)}
                    />
                  </label>
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    To date
                    <Input
                      type="date"
                      value={obdConfig.todate}
                      onChange={(e) => patchObd("todate", e.target.value)}
                    />
                  </label>
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    From time
                    <Input
                      type="time"
                      step={1}
                      value={obdConfig.fromtime.slice(0, 8)}
                      onChange={(e) => {
                        const v = e.target.value;
                        patchObd("fromtime", v.length === 5 ? `${v}:00` : v);
                      }}
                    />
                  </label>
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    To time
                    <Input
                      type="time"
                      step={1}
                      value={obdConfig.totime.slice(0, 8)}
                      onChange={(e) => {
                        const v = e.target.value;
                        patchObd("totime", v.length === 5 ? `${v}:00` : v);
                      }}
                    />
                  </label>
                </div>

                <div className="grid grid-cols-3 gap-3">
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    Dial timeout (sec)
                    <Input
                      type="number"
                      min={1}
                      max={300}
                      value={obdConfig.dialtimeout}
                      onChange={(e) =>
                        patchObd("dialtimeout", Math.min(300, Math.max(1, Number(e.target.value) || 1)))
                      }
                    />
                  </label>
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    Retry count
                    <Input
                      type="number"
                      min={0}
                      max={10}
                      value={obdConfig.retrycount}
                      onChange={(e) =>
                        patchObd("retrycount", Math.min(10, Math.max(0, Number(e.target.value) || 0)))
                      }
                    />
                  </label>
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    Retry interval (min)
                    <Input
                      type="number"
                      min={1}
                      max={1440}
                      value={obdConfig.retryintervalvalue}
                      onChange={(e) =>
                        patchObd(
                          "retryintervalvalue",
                          Math.min(1440, Math.max(1, Number(e.target.value) || 1)),
                        )
                      }
                    />
                  </label>
                </div>
              </div>
            ) : (
              <div className="flex flex-col gap-4 rounded-v-md border border-v-line bg-v-soft p-3.5">
                <span className="text-xs font-semibold uppercase tracking-[.08em] text-v-muted">Advanced settings</span>

                <div className="grid grid-cols-2 gap-3">
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    Calls per second
                    <Input
                      type="number"
                      min={1}
                      max={20}
                      value={rateLimit}
                      onChange={(e) => setRateLimit(Number(e.target.value) || 1)}
                    />
                  </label>
                  <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                    Max concurrent calls
                    <Input
                      type="number"
                      min={1}
                      max={20}
                      value={maxConcurrency}
                      onChange={(e) => setMaxConcurrency(Number(e.target.value) || 1)}
                    />
                  </label>
                </div>

                <div className="flex flex-col gap-3 border-t border-v-line pt-3.5">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex flex-col gap-0.5">
                      <span className="text-[13px] font-semibold">Retry failed calls</span>
                      <span className="text-xs font-light text-v-muted">Re-queue contacts that don't connect.</span>
                    </div>
                    <Switch
                      checked={retryConfig.enabled}
                      label="Retry failed calls"
                      onChange={(checked) => patchRetry("enabled", checked)}
                    />
                  </div>

                  {retryConfig.enabled ? (
                    <>
                      <div className="grid grid-cols-2 gap-3">
                        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                          Max retries
                          <Input
                            type="number"
                            min={0}
                            max={10}
                            value={retryConfig.max_retries}
                            onChange={(e) =>
                              patchRetry("max_retries", Math.min(10, Math.max(0, Number(e.target.value) || 0)))
                            }
                          />
                        </label>
                        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                          Retry delay (seconds)
                          <Input
                            type="number"
                            min={30}
                            max={3600}
                            value={retryConfig.retry_delay_seconds}
                            onChange={(e) =>
                              patchRetry(
                                "retry_delay_seconds",
                                Math.min(3600, Math.max(30, Number(e.target.value) || 30)),
                              )
                            }
                          />
                        </label>
                      </div>
                      <div className="flex flex-col gap-2.5">
                        {(
                          [
                            ["retry_on_busy", "Retry on busy"],
                            ["retry_on_no_answer", "Retry on no answer"],
                            ["retry_on_voicemail", "Retry on voicemail"],
                          ] as const
                        ).map(([key, label]) => (
                          <div key={key} className="flex items-center justify-between gap-3">
                            <span className="text-[13px] font-medium">{label}</span>
                            <Switch
                              checked={retryConfig[key]}
                              label={label}
                              onChange={(checked) => patchRetry(key, checked)}
                            />
                          </div>
                        ))}
                      </div>
                    </>
                  ) : null}
                </div>

                <div className="flex flex-col gap-3 border-t border-v-line pt-3.5">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex flex-col gap-0.5">
                      <span className="text-[13px] font-semibold">Calling schedule</span>
                      <span className="text-xs font-light text-v-muted">Limit dialling to a daily time window.</span>
                    </div>
                    <Switch
                      checked={scheduleConfig.enabled}
                      label="Calling schedule"
                      onChange={(checked) => setScheduleConfig((prev) => ({ ...prev, enabled: checked }))}
                    />
                  </div>

                  {scheduleConfig.enabled ? (
                    <>
                      <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                        Timezone
                        <Select
                          value={scheduleConfig.timezone}
                          onChange={(e) => setScheduleConfig((prev) => ({ ...prev, timezone: e.target.value }))}
                        >
                          {TIMEZONE_OPTIONS.map((tz) => (
                            <option key={tz.value} value={tz.value}>
                              {tz.label}
                            </option>
                          ))}
                        </Select>
                      </label>
                      <div className="grid grid-cols-2 gap-3">
                        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                          Start
                          <Input
                            type="time"
                            value={scheduleWindow.start_time}
                            onChange={(e) => patchScheduleWindow({ start_time: e.target.value })}
                          />
                        </label>
                        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
                          End
                          <Input
                            type="time"
                            value={scheduleWindow.end_time}
                            onChange={(e) => patchScheduleWindow({ end_time: e.target.value })}
                          />
                        </label>
                      </div>
                    </>
                  ) : null}
                </div>
              </div>
            )}

            <div className="flex justify-between gap-2 border-t border-v-line pt-4">
              <Button variant="ghost" size="sm" onClick={() => setStep("preview")}>
                Back
              </Button>
              <Button size="sm" disabled={!name.trim() || !agentId || creating} onClick={confirmCreate}>
                {creating ? <Spinner /> : null}
                Create campaign
              </Button>
            </div>
          </>
        ) : null}
      </div>
    </Dialog>
  );
}

// --- Redial dialog -----------------------------------------------------------

function RedialDialog({
  campaign,
  busy,
  onConfirm,
  onClose,
}: {
  campaign: CampaignApiResponse | null;
  busy: boolean;
  onConfirm: (name: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState("");

  useEffect(() => {
    if (campaign) setName(`${campaign.name} — redial`);
  }, [campaign]);

  return (
    <Dialog open={Boolean(campaign)} onClose={onClose} widthClassName="max-w-sm">
      <DialogHeader title="Redial failed contacts" onClose={onClose} />
      <div className="flex flex-col gap-4 p-5">
        <p className="text-sm font-light leading-relaxed text-v-fg">
          Creates a new campaign that redials everyone from{" "}
          <strong className="font-semibold">{campaign?.name}</strong> who didn&apos;t answer.
        </p>
        <label className="flex flex-col gap-1.5 text-[13px] font-medium">
          New campaign name
          <Input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button size="sm" disabled={!name.trim() || busy} onClick={() => onConfirm(name.trim())}>
            {busy ? <Spinner /> : null}
            Create redial campaign
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

// --- Delete confirmation dialog ----------------------------------------------

function DeleteCampaignDialog({
  campaign,
  busy,
  onConfirm,
  onClose,
}: {
  campaign: CampaignApiResponse | null;
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog open={Boolean(campaign)} onClose={onClose} widthClassName="max-w-sm">
      <DialogHeader title="Delete campaign?" onClose={onClose} />
      <div className="flex flex-col gap-4 p-5">
        <p className="text-sm font-light leading-relaxed text-v-fg">
          Are you sure you want to delete <strong className="font-semibold">{campaign?.name}</strong>? This
          can&apos;t be undone.
        </p>
        <div className="flex justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger-outline" size="sm" disabled={busy} onClick={onConfirm}>
            {busy ? <Spinner light={false} /> : null}
            Delete
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

// --- Main page ---------------------------------------------------------------

export function Campaigns({ onNotify }: { onNotify: (title: string, note: string) => void }) {
  const searchParams = useSearchParams();
  const campaignFromUrl = searchParams.get("campaign") ?? "";
  const {
    campaigns,
    loading,
    loadError,
    uploading,
    creating,
    busyId,
    uploadCsv,
    create,
    start,
    pause,
    resume,
    redial,
    remove,
  } = useCampaigns(onNotify);
  const [agents, setAgents] = useState<AgentApiResponse[]>([]);
  const [filter, setFilter] = useState<Filter>("All");
  const [layout, setLayout] = useState<"cards" | "list">("cards");
  const [uploadOpen, setUploadOpen] = useState(false);
  const [redialTarget, setRedialTarget] = useState<CampaignApiResponse | null>(null);
  const [analyticsOpen, setAnalyticsOpen] = useState(false);
  const [analyticsCampaignId, setAnalyticsCampaignId] = useState<string | null>(null);
  const [obdReportId, setObdReportId] = useState<string | null>(null);
  const [obdStatusId, setObdStatusId] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<CampaignApiResponse | null>(null);

  function openAnalytics(campaignId?: string | null) {
    setAnalyticsCampaignId(campaignId ?? null);
    setAnalyticsOpen(true);
  }

  useEffect(() => {
    let cancelled = false;
    listAgents()
      .then((res) => {
        if (!cancelled) setAgents(res);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const openedFromUrl = useRef<string | null>(null);

  const agentNameById = useMemo(() => {
    const map: Record<string, string> = {};
    for (const a of agents) map[a.agent_id] = a.name;
    return map;
  }, [agents]);

  const agentById = useMemo(() => {
    const map: Record<string, AgentApiResponse> = {};
    for (const a of agents) map[a.agent_id] = a;
    return map;
  }, [agents]);

  function openCampaignReport(campaign: CampaignApiResponse) {
    if (isObdCampaign(campaign, agentById)) {
      setObdReportId(campaign.campaign_id);
      return;
    }
    openAnalytics(campaign.campaign_id);
  }

  useEffect(() => {
    if (!campaignFromUrl) return;
    if (openedFromUrl.current === campaignFromUrl) return;
    const match = campaigns.find((c) => c.campaign_id === campaignFromUrl);
    if (!match) return;
    openedFromUrl.current = campaignFromUrl;
    openCampaignReport(match);
  }, [campaignFromUrl, campaigns, agentById]);

  const counts = useMemo(() => {
    const c: Record<string, number> = { All: campaigns.length };
    for (const camp of campaigns) c[camp.state] = (c[camp.state] ?? 0) + 1;
    return c;
  }, [campaigns]);

  const rows = filter === "All" ? campaigns : campaigns.filter((c) => c.state === filter);

  const stats = useMemo(() => {
    const totalContacts = campaigns.reduce((sum, c) => sum + c.total_rows, 0);
    const running = campaigns.filter((c) => c.state === "running").length;
    const completed = campaigns.filter((c) => c.state === "completed").length;
    return { total: campaigns.length, running, totalContacts, completed };
  }, [campaigns]);

  function actionFor(c: CampaignApiResponse) {
    const busy = busyId === c.campaign_id;
    if (c.state === "created") {
      return (
        <Button variant="ghost" size="sm" disabled={busy} onClick={() => start(c.campaign_id)}>
          {busy ? <Spinner light={false} /> : null}
          Start
        </Button>
      );
    }
    if (c.state === "running" || (c.state === "syncing" && isObdCampaign(c, agentById))) {
      return (
        <Button variant="ghost" size="sm" disabled={busy} onClick={() => pause(c.campaign_id)}>
          {busy ? <Spinner light={false} /> : null}
          Pause
        </Button>
      );
    }
    if (c.state === "paused") {
      return (
        <Button variant="ghost" size="sm" disabled={busy} onClick={() => resume(c.campaign_id)}>
          {busy ? <Spinner light={false} /> : null}
          Resume
        </Button>
      );
    }
    if (c.state === "completed" || c.state === "failed") {
      return (
        <Button variant="ghost" size="sm" disabled={busy} onClick={() => setRedialTarget(c)}>
          Redial
        </Button>
      );
    }
    return (
      <Button variant="ghost" size="sm" disabled>
        {isObdCampaign(c, agentById) ? "Submitting…" : "Syncing…"}
      </Button>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-v-line pb-6">
        <div className="flex flex-col gap-1.5">
          <h1 className="text-3xl font-semibold tracking-tight">Campaigns</h1>
          <p className="max-w-[64ch] text-sm font-light leading-relaxed text-v-muted">
            Calls you make, not calls you take — a campaign is a telephony agent plus a list of
            people.
          </p>
        </div>
        <span className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => openAnalytics(null)}>
            <BarChart3 className="size-3.5" strokeWidth={1.75} />
            Campaign analytics
          </Button>
          <Button variant="primary" onClick={() => setUploadOpen(true)}>
            + New campaign
          </Button>
        </span>
      </div>

      {loadError ? (
        <div className="rounded-v-md border border-v-danger-line bg-v-danger-pale px-4 py-3 text-sm text-v-danger">
          {loadError}
        </div>
      ) : null}

      {!loading && campaigns.length > 0 ? (
        <div className="grid grid-cols-2 gap-3.5 sm:grid-cols-4">
          <StatCard label="Campaigns" value={String(stats.total)} />
          <StatCard label="Running now" value={String(stats.running)} />
          <StatCard label="Contacts queued" value={stats.totalContacts.toLocaleString()} />
          <StatCard label="Completed" value={String(stats.completed)} />
        </div>
      ) : null}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1.5">
          {FILTERS.map((f) => (
            <button
              key={f}
              onClick={() => setFilter(f)}
              className={`cursor-pointer rounded-full border px-3 py-1.5 text-xs font-medium capitalize ${
                filter === f ? "border-v-fg bg-v-fg text-white" : "border-v-line bg-white text-v-muted-2 hover:border-v-accent"
              }`}
            >
              {f} {counts[f] ? <span className="ml-1 opacity-70">{counts[f]}</span> : null}
            </button>
          ))}
        </div>
        <div className="flex overflow-hidden rounded-full border border-v-line bg-white">
          <button
            type="button"
            onClick={() => setLayout("cards")}
            aria-label="Grid view"
            className={`cursor-pointer px-3 py-2 transition-colors ${
              layout === "cards" ? "bg-v-fg text-white" : "text-v-muted-2 hover:bg-v-soft"
            }`}
          >
            <LayoutGrid className="h-4 w-4" strokeWidth={1.75} />
          </button>
          <button
            type="button"
            onClick={() => setLayout("list")}
            aria-label="List view"
            className={`cursor-pointer px-3 py-2 transition-colors ${
              layout === "list" ? "bg-v-fg text-white" : "text-v-muted-2 hover:bg-v-soft"
            }`}
          >
            <List className="h-4 w-4" strokeWidth={1.75} />
          </button>
        </div>
      </div>

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-v-muted">
          <Spinner light={false} /> Loading campaigns…
        </div>
      ) : rows.length === 0 ? (
        <div className="flex flex-col items-center gap-1 rounded-v-md border border-dashed border-v-line bg-white p-12 text-center">
          <span className="text-sm font-semibold">
            {filter === "All" ? "No campaigns yet" : "Nothing matches"}
          </span>
          <span className="text-xs font-light text-v-muted">
            {filter === "All" ? "Upload a CSV to start your first campaign." : "Try another filter."}
          </span>
        </div>
      ) : layout === "cards" ? (
        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
          {rows.map((c) => {
            const obd = isObdCampaign(c, agentById);
            return (
            <div key={c.campaign_id} className="flex flex-col gap-3.5 rounded-v-md border border-v-line bg-white p-4.5">
              <Badge tone={stateTone(c.state)}>{campaignStateLabel(c, obd)}</Badge>
              <span className="flex flex-col gap-1 min-w-0">
                <span className="truncate text-[15px] font-semibold">{c.name}</span>
                <span className="text-xs font-light text-v-muted">
                  {agentNameById[c.agent_id] ?? c.agent_id}
                </span>
              </span>
              {obd ? (
                <div className="flex flex-col gap-1.5">
                  <ProgressBar pct={obdProgressPct(c)} thick />
                  <span className="flex items-center justify-between text-[10.5px] font-mono text-v-muted">
                    <span>
                      {c.state === "syncing" || c.orchestrator_metadata?.bulk_ingest_status !== "completed"
                        ? `${obdIngestSent(c).toLocaleString()} of ${c.total_rows ? c.total_rows.toLocaleString() : "–"} submitted`
                        : `${c.processed_rows.toLocaleString()} of ${c.total_rows ? c.total_rows.toLocaleString() : "–"} initiated`}
                    </span>
                    <span>{c.failed_rows.toLocaleString()} not connected</span>
                  </span>
                </div>
              ) : (
                <div className="flex flex-col gap-1.5">
                  <ProgressBar pct={progressPct(c)} thick />
                  <span className="flex items-center justify-between text-[10.5px] font-mono text-v-muted">
                    <span>
                      {c.processed_rows.toLocaleString()} of {c.total_rows ? c.total_rows.toLocaleString() : "–"} placed
                    </span>
                    <span>{c.failed_rows.toLocaleString()} failed</span>
                  </span>
                </div>
              )}
              <div className="flex items-center justify-between gap-2 border-t border-v-line pt-3">
                <span className="font-mono text-[10.5px] text-v-muted">
                  {formatDateTime(c.started_at ?? c.created_at)}
                </span>
                <span className="flex items-center gap-1.5">
                  {obd ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={!obdSubmitted(c)}
                      onClick={() => setObdStatusId(c.campaign_id)}
                    >
                      Status
                    </Button>
                  ) : null}
                  <Tooltip text="Campaign analytics">
                    <IconButton
                      aria-label="Campaign analytics"
                      onClick={() => openCampaignReport(c)}
                      className="bg-v-soft hover:border-v-accent hover:bg-v-pale hover:text-v-accent"
                    >
                      <BarChart3 className="size-4" strokeWidth={1.75} />
                    </IconButton>
                  </Tooltip>
                  <Tooltip text="Delete campaign">
                    <IconButton
                      aria-label="Delete campaign"
                      onClick={() => setDeleteTarget(c)}
                      className="bg-v-soft hover:border-v-danger-line hover:bg-v-danger-pale hover:text-v-danger"
                    >
                      <Trash2 className="size-4" strokeWidth={1.75} />
                    </IconButton>
                  </Tooltip>
                  {actionFor(c)}
                </span>
              </div>
            </div>
            );
          })}
        </div>
      ) : (
        <div className="flex flex-col rounded-v-md border border-v-line bg-white">
          {rows.map((c) => {
            const obd = isObdCampaign(c, agentById);
            return (
            <div
              key={c.campaign_id}
              role="button"
              tabIndex={0}
              onClick={() => openCampaignReport(c)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  event.preventDefault();
                  openCampaignReport(c);
                }
              }}
              className="flex cursor-pointer flex-wrap items-center justify-between gap-3 border-b border-v-line px-4.5 py-3 text-left last:border-0 hover:bg-v-soft/60"
            >
              <span className="flex min-w-0 flex-col">
                <span className="truncate text-[13.5px] font-medium">{c.name}</span>
                <span className="text-xs font-light text-v-muted">
                  {agentNameById[c.agent_id] ?? c.agent_id} · {formatDateTime(c.started_at ?? c.created_at)}
                </span>
              </span>
              <span className="flex items-center gap-3">
                {obd ? (
                  <>
                    <span className="w-24">
                      <ProgressBar pct={obdProgressPct(c)} />
                    </span>
                    <Badge tone={stateTone(c.state)}>{campaignStateLabel(c, obd)}</Badge>
                    <Button
                      variant="ghost"
                      size="sm"
                      disabled={!obdSubmitted(c)}
                      onClick={(event) => {
                        event.stopPropagation();
                        setObdStatusId(c.campaign_id);
                      }}
                      onKeyDown={(event) => event.stopPropagation()}
                    >
                      Status
                    </Button>
                  </>
                ) : (
                  <>
                    <span className="w-24">
                      <ProgressBar pct={progressPct(c)} />
                    </span>
                    <span className="font-mono text-[10.5px] w-16 text-right text-v-muted">
                      {Math.round(progressPct(c))}%
                    </span>
                    <Badge tone={stateTone(c.state)}>{stateLabel(c.state)}</Badge>
                  </>
                )}
              </span>
            </div>
            );
          })}
        </div>
      )}

      <UploadCampaignDialog
        open={uploadOpen}
        agents={agents}
        uploading={uploading}
        creating={creating}
        onUploadCsv={uploadCsv}
        onCreate={create}
        onClose={() => setUploadOpen(false)}
      />

      <RedialDialog
        campaign={redialTarget}
        busy={busyId === redialTarget?.campaign_id}
        onConfirm={async (name) => {
          if (!redialTarget) return;
          const ok = await redial(redialTarget.campaign_id, name);
          if (ok) setRedialTarget(null);
        }}
        onClose={() => setRedialTarget(null)}
      />

      <ObdReportDialog
        campaignId={obdReportId}
        campaignName={campaigns.find((c) => c.campaign_id === obdReportId)?.name}
        onClose={() => setObdReportId(null)}
      />
      <ObdStatusDialog
        campaignId={obdStatusId}
        campaignName={campaigns.find((c) => c.campaign_id === obdStatusId)?.name}
        onClose={() => setObdStatusId(null)}
      />

      <CampaignAnalyticsDialog
        open={analyticsOpen}
        initialCampaignId={analyticsCampaignId}
        campaignOptions={campaigns.filter((c) => !isObdCampaign(c, agentById))}
        onClose={() => {
          setAnalyticsOpen(false);
          setAnalyticsCampaignId(null);
        }}
        onNotify={onNotify}
      />

      <DeleteCampaignDialog
        campaign={deleteTarget}
        busy={busyId === deleteTarget?.campaign_id}
        onConfirm={async () => {
          if (!deleteTarget) return;
          const ok = await remove(deleteTarget.campaign_id);
          if (ok) setDeleteTarget(null);
        }}
        onClose={() => setDeleteTarget(null)}
      />
    </div>
  );
}
