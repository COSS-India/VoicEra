"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import { ChevronDown, ChevronRight, Download, Eye, FileText, RefreshCw, Search, SlidersHorizontal, Table, User } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { CallOutcomeBadge } from "@/components/ui/CallOutcomeBadge";
import { CallTypeBadge, CALL_TYPE_META } from "@/components/ui/CallTypeBadge";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import { useAuth } from "@/components/AuthProvider";
import { usePermissions } from "@/components/PermissionsProvider";
import Link from "next/link";
import { listAgents } from "@/lib/api-client";
import {
  getCall,
  listAllOrgCalls,
  listOrgCalls,
  fetchCallTranscriptText,
} from "@/lib/api/calls";
import { listCampaigns } from "@/lib/api/campaigns";
import { parseTranscript } from "@/lib/transcript";
import { callStatus, callStatusLabel, displayFromNumber, displayToNumber, formatDateTime, formatDuration } from "@/lib/format";
import { buildCsvReport, downloadBlob, type ReportMeta } from "@/lib/report";
import { CallDetailSheet } from "@/components/dashboard/CallDetailSheet";
import { HistoryDateFilter } from "@/components/dashboard/HistoryDateFilter";
import type {
  AgentApiResponse,
  CallLogItem,
  CallType,
  CampaignApiResponse,
} from "@/lib/api-types";
import {
  buildHistoryListQuery,
  filterAndSortCalls,
  isCallIdSearchQuery,
  type CampaignScope,
  type DatePreset,
} from "@/lib/history-filters";
import { useDateRangeFilter } from "@/lib/use-date-range-filter";

const PAGE_SIZE = 20;

type TypeFilter = "all" | CallType;
type StatusFilter = "all" | "completed" | "no_answer" | "voicemail" | "busy" | "cancelled" | "failed" | "in_progress" | "ringing" | "initiated";

function relativeTime(from: Date, now: Date): string {
  const seconds = Math.max(0, Math.round((now.getTime() - from.getTime()) / 1000));
  if (seconds < 10) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  return `${hours}h ago`;
}

function statusTone(call: CallLogItem) {
  if (call.status === "failed" || call.call_response === "failed") return "danger" as const;
  if (callStatus(call) === "completed") return "live" as const;
  if (call.status === "in_progress" || call.status === "ringing") return "accent" as const;
  return "neutral" as const;
}

function callsToCsv(rows: CallLogItem[], meta: ReportMeta): string {
  const header = [
    "Call Type",
    "Agent",
    "Campaign",
    "To",
    "From",
    "Status",
    "Outcome",
    "Called On",
    "Duration (s)",
  ];
  const dataRows = rows.map((r) => [
    r.call_type,
    r.agent_name ?? r.agent_id,
    r.campaign_name ?? r.campaign_id ?? "",
    displayToNumber(r),
    displayFromNumber(r),
    callStatusLabel(r),
    r.analysis?.outcome_label ?? "",
    r.start_time_utc ?? r.created_at ?? "",
    r.duration ?? "",
  ]);
  return buildCsvReport(meta, header, dataRows);
}

function campaignScopeSelectValue(scope: CampaignScope): string {
  if (scope.mode === "all") return "all";
  if (scope.mode === "one_off") return "one_off";
  return `campaign:${scope.campaignId}`;
}

function parseCampaignScopeSelect(value: string): CampaignScope {
  if (value === "all") return { mode: "all" };
  if (value === "one_off") return { mode: "one_off" };
  if (value.startsWith("campaign:")) {
    return { mode: "campaign", campaignId: value.slice("campaign:".length) };
  }
  return { mode: "all" };
}

const todayStamp = () => new Date().toISOString().slice(0, 10);

interface ExportMenuProps {
  filteredCalls: CallLogItem[];
  listFilters: ReturnType<typeof buildHistoryListQuery>;
  /** When set (e.g. client-side phone search), bulk exports use this set instead of re-fetching. */
  exportAllRows?: CallLogItem[] | null;
  orgId: string | undefined;
  meta: ReportMeta;
  selectedAgent: AgentApiResponse | null;
  /** Transcript export needs recordings:read. */
  canExportTranscripts: boolean;
  onNotify: (title: string, note: string) => void;
  onPrint: () => void;
}

/** Hick's Law: four related-but-distinct actions grouped behind one disclosure
 * rather than four separate top-level buttons, so the toolbar stays scannable. */
function ExportMenu({
  filteredCalls,
  listFilters,
  exportAllRows,
  orgId,
  meta,
  selectedAgent,
  canExportTranscripts,
  onNotify,
  onPrint,
}: ExportMenuProps) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<"transcripts" | "agent" | "csv" | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    function onDocMouseDown(e: MouseEvent) {
      if (!menuRef.current?.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onDocMouseDown);
    return () => document.removeEventListener("mousedown", onDocMouseDown);
  }, [open]);

  async function exportCsv() {
    if (!orgId) {
      downloadBlob(callsToCsv(filteredCalls, meta), "text/csv", `call-history-${todayStamp()}.csv`);
      setOpen(false);
      return;
    }
    setBusy("csv");
    try {
      const rows =
        exportAllRows ??
        (await (async () => {
          const { limit: _l, offset: _o, ...filters } = listFilters;
          return listAllOrgCalls(orgId, filters);
        })());
      downloadBlob(callsToCsv(rows, meta), "text/csv", `call-history-${todayStamp()}.csv`);
      onNotify("Export complete", `${rows.length} calls exported.`);
    } catch (err) {
      onNotify("Export failed", err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(null);
      setOpen(false);
    }
  }

  function exportPdf() {
    setOpen(false);
    onPrint();
  }

  async function exportAllTranscripts() {
    if (!orgId) return;
    setBusy("transcripts");
    try {
      const allCalls =
        exportAllRows ??
        (await (async () => {
          const { limit: _l, offset: _o, ...filters } = listFilters;
          return listAllOrgCalls(orgId, filters);
        })());
      const withTranscripts = allCalls.filter((c) => c.transcript_url);
      const header = ["Call ID", "Agent", "Campaign", "Call Type", "Called On", "Line Timestamp", "Role", "Content"];
      const rows: unknown[][] = [];
      let lineCount = 0;
      for (const call of withTranscripts) {
        try {
          const text = await fetchCallTranscriptText(call.call_id, { mode: "download" });
          for (const line of parseTranscript(text)) {
            rows.push([
              call.call_id,
              call.agent_name ?? call.agent_id,
              call.campaign_name ?? call.campaign_id ?? "",
              call.call_type,
              call.start_time_utc ?? call.created_at ?? "",
              line.timestamp,
              line.role,
              line.content,
            ]);
            lineCount += 1;
          }
        } catch {
          /* skip calls whose transcript failed to fetch — don't fail the whole export */
        }
      }
      downloadBlob(buildCsvReport(meta, header, rows), "text/csv", `all-transcripts-${todayStamp()}.csv`);
      onNotify("Export complete", `${lineCount} transcript lines from ${withTranscripts.length} calls.`);
    } catch (err) {
      onNotify("Export failed", err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(null);
      setOpen(false);
    }
  }

  async function exportForAgent() {
    if (!orgId || !selectedAgent) return;
    setBusy("agent");
    try {
      const agentCalls = await listAllOrgCalls(orgId, { agent_id: selectedAgent.agent_id });
      downloadBlob(
        callsToCsv(agentCalls, meta),
        "text/csv",
        `calls-${selectedAgent.name.replace(/\s+/g, "-").toLowerCase()}-${todayStamp()}.csv`,
      );
      onNotify("Export complete", `${agentCalls.length} calls for ${selectedAgent.name}.`);
    } catch (err) {
      onNotify("Export failed", err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(null);
      setOpen(false);
    }
  }

  const items = [
    {
      key: "csv",
      label: "Export as CSV",
      hint: "Current filtered view",
      icon: Table,
      onClick: exportCsv,
      disabled: filteredCalls.length === 0 && busy !== "csv",
      loading: busy === "csv",
    },
    {
      key: "pdf",
      label: "Export as PDF",
      hint: "Current filtered view",
      icon: FileText,
      onClick: exportPdf,
      disabled: filteredCalls.length === 0,
      loading: false,
    },
    ...(canExportTranscripts
      ? [
          {
            key: "transcripts",
            label: "Export all transcripts",
            hint: "Matching current filters, CSV",
            icon: Download,
            onClick: exportAllTranscripts,
            disabled: !orgId,
            loading: busy === "transcripts",
          },
        ]
      : []),
    {
      key: "agent",
      label: "Export for selected agent",
      hint: selectedAgent ? `${selectedAgent.name}, CSV` : "Pick an agent in Filter first",
      icon: User,
      onClick: exportForAgent,
      disabled: !orgId || !selectedAgent,
      loading: busy === "agent",
    },
  ];

  return (
    <div ref={menuRef} className="relative">
      <Button size="sm" onClick={() => setOpen((v) => !v)} disabled={busy !== null}>
        {busy ? <Spinner /> : <Download className="size-3.5" strokeWidth={1.75} />}
        Export
        <ChevronDown className="size-3.5" strokeWidth={1.75} />
      </Button>
      {open ? (
        <div
          role="menu"
          className="absolute right-0 top-full z-50 mt-2 w-64 overflow-hidden rounded-v-sm border border-v-line bg-white py-1.5 shadow-[0_8px_24px_rgba(11,11,12,0.12)]"
        >
          {items.map((item) => (
            <button
              key={item.key}
              type="button"
              role="menuitem"
              disabled={item.disabled || busy !== null}
              onClick={item.onClick}
              title={item.hint}
              className="flex w-full cursor-pointer items-start gap-2.5 px-3.5 py-2.5 text-left transition-colors hover:bg-v-soft disabled:cursor-not-allowed disabled:opacity-40"
            >
              {item.loading ? (
                <Spinner light={false} />
              ) : (
                <item.icon className="mt-0.5 size-3.5 shrink-0 text-v-muted" strokeWidth={1.75} />
              )}
              <span className="flex flex-col">
                <span className="text-[13px] font-medium text-v-fg">{item.label}</span>
                <span className="text-[11px] text-v-muted">{item.hint}</span>
              </span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function History({ onNotify }: { onNotify: (title: string, note: string) => void }) {
  const { session } = useAuth();
  const { can } = usePermissions();
  const orgId = session?.orgId;
  const reportMeta: ReportMeta = {
    orgName: session?.orgName ?? session?.orgId ?? "—",
    email: session?.email ?? "—",
  };
  const [calls, setCalls] = useState<CallLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const [now, setNow] = useState(() => new Date());
  const [selectedCall, setSelectedCall] = useState<CallLogItem | null>(null);
  const searchParams = useSearchParams();
  const agentFromUrl = searchParams.get("agent") ?? "";
  const [typeFilter, setTypeFilter] = useState<TypeFilter>("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [campaignScope, setCampaignScope] = useState<CampaignScope>({ mode: "all" });
  const dateFilter = useDateRangeFilter();
  const [agents, setAgents] = useState<AgentApiResponse[]>([]);
  const [campaigns, setCampaigns] = useState<CampaignApiResponse[]>([]);
  const [agentFilterId, setAgentFilterId] = useState(agentFromUrl);
  const [exportCalls, setExportCalls] = useState<CallLogItem[]>([]);
  const [reloadToken, setReloadToken] = useState(0);
  const [searchInput, setSearchInput] = useState("");
  const [callIdSearch, setCallIdSearch] = useState<string | null>(null);
  const [phoneSearch, setPhoneSearch] = useState<string | null>(null);
  const [phoneSearchMatches, setPhoneSearchMatches] = useState<CallLogItem[]>([]);
  // Bumps on every list fetch so a slow response for an older filter cannot
  // overwrite calls/total after the user has already changed filters.
  const fetchGeneration = useRef(0);

  const hasActiveFilters =
    dateFilter.hasDateFilter ||
    typeFilter !== "all" ||
    statusFilter !== "all" ||
    Boolean(agentFilterId) ||
    campaignScope.mode !== "all" ||
    Boolean(callIdSearch) ||
    Boolean(phoneSearch);
  // Below md the filters other than search sit behind a "Filters" button.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const filterGroupClass = filtersOpen ? "" : "max-md:hidden";
  const foldedFiltersActive =
    dateFilter.hasDateFilter || typeFilter !== "all" || statusFilter !== "all" || Boolean(agentFilterId) || campaignScope.mode !== "all";

  function resetPageTotals() {
    setOffset(0);
    setTotal(0);
    setCalls([]);
  }

  function clearSearch() {
    setCallIdSearch(null);
    setPhoneSearch(null);
    setSearchInput("");
    resetPageTotals();
    setReloadToken((n) => n + 1);
  }

  async function searchByCallId(id: string) {
    const generation = ++fetchGeneration.current;
    setLoading(true);
    setLoadError("");
    try {
      const call = await getCall(id);
      if (generation !== fetchGeneration.current) return;
      setCalls([call]);
      setTotal(1);
      setOffset(0);
      setCallIdSearch(id);
      setPhoneSearch(null);
      setLastUpdated(new Date());
    } catch (err) {
      if (generation !== fetchGeneration.current) return;
      setCalls([]);
      setTotal(0);
      setCallIdSearch(null);
      setLoadError(err instanceof Error ? err.message : "No call found with that ID.");
    } finally {
      if (generation === fetchGeneration.current) setLoading(false);
    }
  }

  function applySearch() {
    const query = searchInput.trim();
    if (!query) return;
    setOffset(0);
    setLoadError("");
    if (isCallIdSearchQuery(query)) {
      void searchByCallId(query);
      return;
    }
    setCallIdSearch(null);
    setPhoneSearch(query);
    setReloadToken((n) => n + 1);
  }

  /** API query: omit date bounds while searching by phone so matches can span any date. */
  const apiListFilters = useMemo(
    () =>
      buildHistoryListQuery({
        range: phoneSearch ? null : dateFilter.applied,
        type: typeFilter,
        status: statusFilter,
        agentId: agentFilterId,
        campaignScope,
      }),
    [phoneSearch, dateFilter.applied, typeFilter, statusFilter, agentFilterId, campaignScope],
  );

  function onDatePresetChange(preset: DatePreset) {
    resetPageTotals();
    const result = dateFilter.selectPreset(preset);
    if (result.shouldReload) setReloadToken((n) => n + 1);
  }

  function onApplyCustomRange() {
    const range = dateFilter.applyCustom();
    if (!range) return;
    resetPageTotals();
    // Always reload on Apply (dograh pattern) so re-selecting dates is stable.
    setReloadToken((n) => n + 1);
  }

  useEffect(() => {
    let cancelled = false;
    listAgents()
      .then((res) => {
        if (!cancelled) setAgents(res);
      })
      .catch(() => {
        /* agent filter is a nice-to-have — table still works without it */
      });
    listCampaigns()
      .then((res) => {
        if (!cancelled) setCampaigns(res);
      })
      .catch(() => {
        /* campaign filter is optional */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.agent_id === agentFilterId) ?? null,
    [agents, agentFilterId],
  );

  const loadPage = useCallback(
    async (nextOffset: number) => {
      if (!orgId) return;
      const generation = ++fetchGeneration.current;
      if (phoneSearch) {
        if (generation !== fetchGeneration.current) return;
        setOffset(nextOffset);
        setCalls(phoneSearchMatches.slice(nextOffset, nextOffset + PAGE_SIZE));
        return;
      }
      setLoading(true);
      setLoadError("");
      try {
        const res = await listOrgCalls(orgId, {
          ...apiListFilters,
          limit: PAGE_SIZE,
          offset: nextOffset,
        });
        if (generation !== fetchGeneration.current) return;
        setCalls(res.calls);
        setTotal(res.total);
        setOffset(res.offset);
        setLastUpdated(new Date());
      } catch (err) {
        if (generation !== fetchGeneration.current) return;
        setLoadError(err instanceof Error ? err.message : "Couldn't load call history.");
      } finally {
        if (generation === fetchGeneration.current) setLoading(false);
      }
    },
    [orgId, apiListFilters, phoneSearch, phoneSearchMatches],
  );

  useEffect(() => {
    if (!orgId || callIdSearch) return;
    const id = orgId;
    let cancelled = false;

    const generation = ++fetchGeneration.current;
    setLoading(true);
    setTotal(0);
    setCalls([]);

    async function run() {
      setLoadError("");
      try {
        if (phoneSearch) {
          const { limit: _l, offset: _o, ...filters } = apiListFilters;
          const all = await listAllOrgCalls(id, filters);
          if (cancelled || generation !== fetchGeneration.current) return;
          const filtered = filterAndSortCalls(all, {
            range: dateFilter.applied,
            type: typeFilter,
            status: statusFilter,
            agentId: agentFilterId,
            campaignScope,
            phoneSearch,
          });
          setPhoneSearchMatches(filtered);
          setExportCalls(filtered);
          setTotal(filtered.length);
          setOffset(0);
          setCalls(filtered.slice(0, PAGE_SIZE));
        } else {
          const res = await listOrgCalls(id, {
            ...apiListFilters,
            limit: PAGE_SIZE,
            offset: 0,
          });
          if (cancelled || generation !== fetchGeneration.current) return;
          setPhoneSearchMatches([]);
          setCalls(res.calls);
          setTotal(res.total);
          setOffset(0);
        }
        setLastUpdated(new Date());
      } catch (err) {
        if (cancelled || generation !== fetchGeneration.current) return;
        setLoadError(err instanceof Error ? err.message : "Couldn't load call history.");
      } finally {
        if (!cancelled && generation === fetchGeneration.current) setLoading(false);
      }
    }

    void run();
    return () => {
      cancelled = true;
    };
  }, [
    orgId,
    apiListFilters,
    reloadToken,
    callIdSearch,
    phoneSearch,
    dateFilter.applied,
    typeFilter,
    statusFilter,
    agentFilterId,
    campaignScope,
  ]);

  // Keep a full filtered set for PDF print export (server-paginated mode only).
  useEffect(() => {
    if (!orgId || callIdSearch || phoneSearch) {
      if (!orgId) setExportCalls([]);
      return;
    }
    let cancelled = false;
    const { limit: _l, offset: _o, ...filters } = apiListFilters;
    listAllOrgCalls(orgId, filters)
      .then((rows) => {
        if (!cancelled) setExportCalls(rows);
      })
      .catch(() => {
        if (!cancelled) setExportCalls([]);
      });
    return () => {
      cancelled = true;
    };
  }, [orgId, apiListFilters, reloadToken, callIdSearch, phoneSearch]);

  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const pageCalls = calls;
  const displayTotal = total;
  const rangeEnd = Math.min(offset + pageCalls.length, displayTotal);
  const canPrev = offset > 0 && pageCalls.length > 0;
  const canNext = pageCalls.length > 0 && offset + pageCalls.length < displayTotal;

  function refresh() {
    if (callIdSearch) {
      void searchByCallId(callIdSearch);
      return;
    }
    setReloadToken((n) => n + 1);
  }

  function goPrev() {
    loadPage(Math.max(0, offset - PAGE_SIZE));
  }

  function goNext() {
    loadPage(offset + PAGE_SIZE);
  }

  return (
    <>
    <div className="flex flex-col gap-6 print:hidden">
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-v-line pb-6">
        <h1 className="text-3xl font-semibold tracking-tight">History</h1>
      </div>

      <div className="z-30 flex flex-wrap md:sticky md:top-0 items-center gap-x-6 gap-y-3 rounded-v-md border border-v-line bg-white p-3.5 shadow-[var(--v-shadow-card)]">
        {/* Phones keep search and export in view and fold the other filters behind this. */}
        <button
          type="button"
          aria-expanded={filtersOpen}
          onClick={() => setFiltersOpen((v) => !v)}
          className="flex h-9 cursor-pointer items-center gap-2 rounded-v-sm border border-v-line bg-white px-3 text-[13px] font-medium text-v-body md:hidden"
        >
          <SlidersHorizontal className="size-3.5" strokeWidth={2} />
          {filtersOpen ? "Hide filters" : "Filters"}
          {foldedFiltersActive ? (
            <>
              <span className="size-1.5 rounded-full bg-v-accent" aria-hidden="true" />
              <span className="sr-only">(filters applied)</span>
            </>
          ) : null}
        </button>

        <div className={`contents ${filterGroupClass}`}>
        <HistoryDateFilter
          preset={dateFilter.preset}
          draftFrom={dateFilter.draftFrom}
          draftTo={dateFilter.draftTo}
          canApply={dateFilter.canApply}
          onPresetChange={onDatePresetChange}
          onDraftFromChange={dateFilter.setDraftFrom}
          onDraftToChange={dateFilter.setDraftTo}
          onApply={onApplyCustomRange}
        />
        </div>

        <div className={`flex shrink-0 items-center gap-2 ${filterGroupClass}`}>
          <span className="text-[13px] font-medium text-v-body">Call type</span>
          <Select
            size="sm"
            aria-label="Call type"
            className="!h-9 !py-0"
            value={typeFilter}
            onChange={(e) => {
              resetPageTotals();
              setTypeFilter(e.target.value as TypeFilter);
            }}
          >
            <option value="all">All</option>
            <option value="inbound">Inbound</option>
            <option value="outbound">Outbound</option>
            <option value="web">Web</option>
          </Select>
        </div>

        <div className={`flex shrink-0 items-center gap-2 ${filterGroupClass}`}>
          <span className="text-[13px] font-medium text-v-body">Status</span>
          <Select
            size="sm"
            aria-label="Status"
            className="!h-9 !py-0"
            value={statusFilter}
            onChange={(e) => {
              resetPageTotals();
              setStatusFilter(e.target.value as StatusFilter);
            }}
          >
            <option value="all">All</option>
            <option value="completed">Completed</option>
            <option value="no_answer">No answer</option>
            <option value="voicemail">Voicemail</option>
            <option value="busy">Busy</option>
            <option value="cancelled">Cancelled</option>
            <option value="failed">Failed</option>
            <option value="in_progress">In progress</option>
            <option value="ringing">Ringing</option>
            <option value="initiated">Initiated</option>
          </Select>
        </div>

        {agents.length > 0 ? (
          <div className={`flex shrink-0 items-center gap-2 ${filterGroupClass}`}>
            <span className="text-[13px] font-medium text-v-body">Agent</span>
            <Select
              size="sm"
              aria-label="Filter by agent"
              className="!h-9 !py-0 min-w-[10rem] max-w-[14rem]"
              value={agentFilterId}
              onChange={(e) => {
                resetPageTotals();
                setAgentFilterId(e.target.value);
              }}
            >
              <option value="">All agents</option>
              {agents.map((a) => (
                <option key={a.agent_id} value={a.agent_id}>
                  {a.name}
                </option>
              ))}
            </Select>
          </div>
        ) : null}

        <div className={`flex shrink-0 items-center gap-2 ${filterGroupClass}`}>
          <span className="text-[13px] font-medium text-v-body">Campaign</span>
          <Select
            size="sm"
            aria-label="Filter by campaign"
            className="!h-9 !py-0 min-w-[11rem] max-w-[16rem]"
            value={campaignScopeSelectValue(campaignScope)}
            onChange={(e) => {
              resetPageTotals();
              setCampaignScope(parseCampaignScopeSelect(e.target.value));
            }}
          >
            <option value="all">All calls</option>
            <option value="one_off">One-off only</option>
            {campaigns.map((c) => (
              <option key={c.campaign_id} value={`campaign:${c.campaign_id}`}>
                {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div className="flex min-w-[min(14rem,100%)] flex-1 basis-[18rem] items-center gap-2">
          <span className="shrink-0 text-[13px] font-medium text-v-body max-sm:sr-only">Search</span>
          <div className="relative flex min-w-0 flex-1 items-center">
            <Search
              className="pointer-events-none absolute left-2.5 size-3.5 text-v-muted"
              strokeWidth={2}
              aria-hidden
            />
            <input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") applySearch();
              }}
              placeholder="Phone number or call ID"
              aria-label="Search by phone number or call ID"
              className="h-9 w-full min-w-0 rounded-v-sm border border-v-line bg-white py-0 pl-8 pr-2.5 text-[13px] focus:border-v-accent focus:outline-none"
            />
          </div>
          <Button type="button" size="sm" variant="outline" onClick={applySearch}>
            Search
          </Button>
          {callIdSearch || phoneSearch ? (
            <button
              type="button"
              onClick={clearSearch}
              className="cursor-pointer shrink-0 text-xs font-medium text-v-muted hover:text-v-fg"
            >
              Clear
            </button>
          ) : null}
        </div>

        <span className="ml-auto flex shrink-0 items-center gap-2.5">
          <span className="font-mono text-[10px] uppercase tracking-[.12em] text-v-muted">
            {lastUpdated ? `Updated ${relativeTime(lastUpdated, now)}` : ""}
          </span>
          <button
            type="button"
            aria-label="Refresh"
            onClick={refresh}
            className="flex size-9 cursor-pointer items-center justify-center rounded-full border border-v-line bg-white text-v-muted transition-colors hover:border-v-accent hover:text-v-accent"
          >
            <RefreshCw className="size-3.5" strokeWidth={2} />
          </button>
          <ExportMenu
            filteredCalls={pageCalls}
            listFilters={apiListFilters}
            exportAllRows={phoneSearch ? exportCalls : null}
            orgId={orgId}
            meta={reportMeta}
            selectedAgent={selectedAgent}
            canExportTranscripts={can("recordings:read")}
            onNotify={onNotify}
            onPrint={() => window.print()}
          />
        </span>
      </div>

      {loadError ? (
        <div className="rounded-v-md border border-v-danger-line bg-v-danger-pale px-4 py-3 text-sm text-v-danger">
          {loadError}
        </div>
      ) : null}

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-v-muted">
          <Spinner light={false} /> Loading calls…
        </div>
      ) : pageCalls.length === 0 ? (
        <div className="flex flex-col items-center gap-1 rounded-v-md border border-dashed border-v-line bg-white p-12 text-center">
          <span className="text-sm font-semibold">
            {hasActiveFilters ? "No matching calls" : "No calls yet"}
          </span>
          <span className="text-xs font-light text-v-muted">
            {hasActiveFilters
              ? "Try a different search term, a wider date range, or clear filters to see more calls."
              : "Telephony calls and test calls will show up here once they happen."}
          </span>
        </div>
      ) : (
        <>
        {/* Phones get one tappable card per call instead of the ten-column table. */}
        <ul aria-label="Calls" className="m-0 flex list-none flex-col divide-y divide-v-line overflow-hidden rounded-v-md border border-v-line bg-white p-0 md:hidden">
          {pageCalls.map((c) => (
            <li key={c.call_id}>
              <button
                type="button"
                onClick={() => setSelectedCall(c)}
                className="flex w-full cursor-pointer items-center gap-3 px-4 py-3.5 text-left active:bg-v-soft"
              >
                <span className="flex min-w-0 flex-1 flex-col gap-2">
                <span className="flex flex-wrap items-center gap-1.5">
                  <CallTypeBadge type={c.call_type} />
                  <Badge tone={statusTone(c)}>{callStatusLabel(c)}</Badge>
                  <CallOutcomeBadge analysis={c.analysis} />
                </span>
                <span className="flex items-baseline justify-between gap-3">
                  <span className="min-w-0 truncate font-medium text-v-fg">{c.agent_name ?? c.agent_id}</span>
                  <span className="shrink-0 text-xs text-v-muted">{formatDuration(c.duration)}</span>
                </span>
                <span className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-v-muted">
                  <span className="whitespace-nowrap">{formatDateTime(c.start_time_utc ?? c.created_at)}</span>
                  {c.call_type === "inbound" ? (
                    <span className="whitespace-nowrap">From {displayFromNumber(c)}</span>
                  ) : c.call_type === "web" ? null : (
                    <span className="whitespace-nowrap">To {displayToNumber(c)}</span>
                  )}
                  {c.campaign_id ? <span className="min-w-0 truncate">{c.campaign_name ?? c.campaign_id}</span> : null}
                </span>
                </span>
                <ChevronRight className="size-4 shrink-0 text-v-faint" strokeWidth={1.8} aria-hidden />
              </button>
            </li>
          ))}
        </ul>
        <div className="hidden overflow-x-auto rounded-v-md border border-v-line bg-white md:block">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr className="border-b border-v-line text-left font-mono text-[10px] uppercase tracking-[.1em] text-v-muted">
                <th className="px-2.5 py-3 font-medium">Call Type</th>
                <th className="px-2.5 py-3 font-medium">Agent Name</th>
                <th className="px-2.5 py-3 font-medium">Campaign</th>
                <th className="whitespace-nowrap px-2.5 py-3 font-medium">To / From</th>
                <th className="px-2.5 py-3 font-medium">Call Status</th>
                <th className="px-2.5 py-3 font-medium">Outcome</th>
                <th className="whitespace-nowrap px-2.5 py-3 font-medium">Called On</th>
                <th className="px-2.5 py-3 font-medium">Duration</th>
                <th className="px-2.5 py-3 font-medium">Conversation Data</th>
              </tr>
            </thead>
            <tbody>
              {pageCalls.map((c) => {
                // "21 Dec 2026, 11:30 PM": the date over the time keeps the column narrow.
                const [calledDate, calledTime] = formatDateTime(c.start_time_utc ?? c.created_at).split(", ");
                return (
                  <tr key={c.call_id} className="border-b border-v-line last:border-b-0">
                    <td className="px-2.5 py-3">
                      <CallTypeBadge type={c.call_type} />
                    </td>
                    <td className="px-2.5 py-3 font-medium">{c.agent_name ?? c.agent_id}</td>
                    <td className="px-2.5 py-3 text-v-muted">
                      {c.campaign_id ? (
                        <Link
                          href={`/batches?campaign=${encodeURIComponent(c.campaign_id)}`}
                          className="text-v-accent hover:underline"
                        >
                          {c.campaign_name ?? c.campaign_id}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="whitespace-nowrap px-2.5 py-3 text-v-muted">
                      {c.call_type === "web" ? (
                        "–"
                      ) : (
                        <>
                          <span className="block">{displayToNumber(c)}</span>
                          <span className="block text-xs">{displayFromNumber(c)}</span>
                        </>
                      )}
                    </td>
                    <td className="px-2.5 py-3">
                      <Badge tone={statusTone(c)}>{callStatusLabel(c)}</Badge>
                    </td>
                    <td className="px-2.5 py-3">
                      <CallOutcomeBadge analysis={c.analysis} />
                    </td>
                    <td className="whitespace-nowrap px-2.5 py-3 text-v-muted">
                      <span className="block">{calledDate}</span>
                      {calledTime ? <span className="block text-xs">{calledTime}</span> : null}
                    </td>
                    <td className="px-2.5 py-3 text-v-muted">{formatDuration(c.duration)}</td>
                    <td className="px-2.5 py-3">
                      <Button variant="outline" size="sm" onClick={() => setSelectedCall(c)}>
                        <Eye className="size-3.5" strokeWidth={1.9} />
                        View
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        </>
      )}

      {!loading && pageCalls.length > 0 && displayTotal > PAGE_SIZE ? (
        <div className="flex items-center justify-between gap-3 text-xs text-v-muted">
          <span>
            {offset + 1}–{rangeEnd} of {displayTotal}
          </span>
          <div className="flex gap-2">
            <Button variant="ghost" size="sm" disabled={!canPrev} onClick={goPrev}>
              Previous
            </Button>
            <Button variant="ghost" size="sm" disabled={!canNext} onClick={goNext}>
              Next
            </Button>
          </div>
        </div>
      ) : null}

      {selectedCall ? (
        <CallDetailSheet
          key={selectedCall.call_id}
          call={selectedCall}
          onClose={() => setSelectedCall(null)}
          onCallUpdated={(updated) =>
            setCalls((prev) => prev.map((c) => (c.call_id === updated.call_id ? updated : c)))
          }
        />
      ) : null}
    </div>

    <PrintableReport calls={exportCalls} meta={reportMeta} />
    </>
  );
}

/** Print-only view for "Export as PDF" — window.print() lets the browser's own
 * print dialog save to PDF, so no PDF library is needed. Hidden on screen,
 * shown only in the print media query; the interactive view above is the
 * inverse (print:hidden), so exactly one of the two renders on paper. */
function PrintableReport({ calls, meta }: { calls: CallLogItem[]; meta: ReportMeta }) {
  return (
    <div className="print-area hidden print:block">
      <h1 className="mb-1 text-xl font-semibold">Call History</h1>
      <p className="mb-4 text-xs text-v-muted">
        Generated {new Date().toLocaleString()} · {calls.length} calls
      </p>
      <table className="w-full border-collapse text-xs">
        <thead>
          <tr>
            {["Call Type", "Agent", "Campaign", "To", "From", "Status", "Called On", "Duration"].map((h) => (
              <th key={h} className="border border-v-line px-2 py-1.5 text-left">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {calls.map((c) => (
            <tr key={c.call_id}>
              <td className="border border-v-line px-2 py-1.5">{CALL_TYPE_META[c.call_type].label}</td>
              <td className="border border-v-line px-2 py-1.5">{c.agent_name ?? c.agent_id}</td>
              <td className="border border-v-line px-2 py-1.5">{c.campaign_name ?? c.campaign_id ?? "—"}</td>
              <td className="whitespace-nowrap border border-v-line px-2 py-1.5">{displayToNumber(c)}</td>
              <td className="whitespace-nowrap border border-v-line px-2 py-1.5">{displayFromNumber(c)}</td>
              <td className="border border-v-line px-2 py-1.5">{callStatusLabel(c)}</td>
              <td className="border border-v-line px-2 py-1.5">{formatDateTime(c.start_time_utc ?? c.created_at)}</td>
              <td className="border border-v-line px-2 py-1.5">{formatDuration(c.duration)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mt-4 border-t border-v-line pt-2 text-[10px] text-v-muted">
        {meta.orgName} · Downloaded by {meta.email}
      </p>
    </div>
  );
}
