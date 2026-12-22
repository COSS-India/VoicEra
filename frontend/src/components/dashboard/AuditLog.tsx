"use client";

import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronRight, Download } from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { listAgents } from "@/lib/api-client";
import { HistoryDateFilter } from "@/components/dashboard/HistoryDateFilter";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { CopyButton } from "@/components/ui/CopyButton";
import { Select } from "@/components/ui/Select";
import { Spinner } from "@/components/ui/Spinner";
import {
  exportAuditEventsCsv,
  listAuditEvents,
  listAuditEventTypes,
  type AuditEventQuery,
} from "@/lib/api/events";
import type { AgentApiResponse, AuditEvent, AuditEventType, AuditResource } from "@/lib/api-types";
import { isOrgAdmin } from "@/lib/auth-storage";
import { formatDateTime, formatUserRole } from "@/lib/format";
import { downloadBlob } from "@/lib/report";
import { auditDateRangeError, auditRangeBounds, earliestAuditFrom, latestAuditTo } from "@/lib/audit-filters";
import { getDatePresetValue, type DatePreset } from "@/lib/history-filters";

const PAGE_SIZE = 50;

/** "All time" is not offered: the API accepts at most 366 days. */
const DATE_PRESETS: DatePreset[] = ["today", "7d", "30d", "custom"];

/** `from`/`to` are local YYYY-MM-DD days, used only with the custom preset. */
type Filters = {
  type: string;
  actor: string;
  target: string;
  agent: string;
  preset: DatePreset;
  from: string;
  to: string;
};

const DEFAULT_FILTERS: Filters = { type: "", actor: "", target: "", agent: "", preset: "30d", from: "", to: "" };

const sameFilters = (a: Filters, b: Filters) =>
  (Object.keys(a) as (keyof Filters)[]).every((key) => a[key] === b[key]);

const inputClass =
  "h-9 min-w-0 rounded-v-sm border border-v-line bg-white px-2.5 text-[13px] placeholder:text-v-muted focus:border-v-accent focus:outline-none";

/** Label for the filter controls, as on the History page. */
const filterLabelClass = "shrink-0 text-[13px] font-medium text-v-body";

/** Inclusive ISO bounds for the applied date preset or custom local days. */
function toQuery(filters: Filters): AuditEventQuery {
  const bounds =
    filters.preset === "custom"
      ? auditRangeBounds(filters.from, filters.to)
      : filters.preset === "all"
        ? {}
        : getDatePresetValue(filters.preset);
  return {
    types: filters.type ? [filters.type] : undefined,
    actor_id: filters.actor,
    target_id: filters.target,
    resource: filters.agent ? `agent:${filters.agent}` : undefined,
    from: bounds.from?.toISOString(),
    to: bounds.to?.toISOString(),
  };
}

/** Short name of the browser's time zone, e.g. "GMT+5:30", for the Time column. */
function timeZoneLabel(): string {
  const part = new Intl.DateTimeFormat("en-GB", { timeZoneName: "short" })
    .formatToParts(new Date())
    .find((p) => p.type === "timeZoneName");
  return part?.value ?? "local time";
}

/** Related resources shown in the table row; the rest are in the row details. */
const MAX_RELATED_IN_ROW = 2;

/** Raw `data` keys (`object_key`) read as labels (`object key`). */
const fieldLabel = (key: string) => key.replace(/_/g, " ");

/** Current agent names by id, used when an event recorded no name. */
type CurrentNames = Map<string, string>;

/** Resource types (`phone_number`) read as labels (`Phone number`). */
function resourceTypeLabel(type: string): string {
  const label = fieldLabel(type);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function currentName(resource: AuditResource, names: CurrentNames): string | undefined {
  return resource.type === "agent" ? names.get(resource.id) : undefined;
}

/** Name recorded on the event, else the current name, else the id. */
function resourceName(resource: AuditResource, names: CurrentNames): string {
  return resource.name ?? currentName(resource, names) ?? resource.id;
}

function resourceRows(resource: AuditResource, names: CurrentNames): [string, string][] {
  const label = resourceTypeLabel(resource.type);
  const rows: [string, string][] = [];
  const name = resourceName(resource, names);
  // Without any name, the id is shown once, as "<Type> ID".
  if (name !== resource.id) rows.push([label, name]);
  const current = currentName(resource, names);
  if (resource.name && current && current !== resource.name) rows.push([`${label} (current name)`, current]);
  rows.push([`${label} ID`, resource.id]);
  return rows;
}

function EventDetails({ event, currentNames }: { event: AuditEvent; currentNames: CurrentNames }) {
  const rows: [string, string][] = [
    ["Timestamp (UTC)", event.ts],
    ["Event ID", event.id],
    ["Event type", event.type],
    ...(event.target ? resourceRows(event.target, currentNames) : []),
    ...event.related.flatMap((resource) => resourceRows(resource, currentNames)),
    ["Actor type", event.actor.type],
    ["Actor role", event.actor.role ? formatUserRole(event.actor.role) : "–"],
    ...Object.entries(event.data).map(([k, v]): [string, string] => [
      fieldLabel(k),
      typeof v === "string" ? v : JSON.stringify(v),
    ]),
  ];
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1.5">
      {rows.map(([label, value], i) => (
        <Fragment key={`${i}-${label}`}>
          <dt className="self-center font-mono text-[10px] uppercase tracking-[.1em] text-v-muted">{label}</dt>
          {label.endsWith(" ID") ? (
            <dd className="group/copy flex min-w-0 items-center gap-1.5 text-[12.5px] text-v-fg">
              <span className="break-all">{value}</span>
              <CopyButton value={value} label={`Copy ${label}`} variant="subtle" />
            </dd>
          ) : (
            <dd className="min-w-0 break-all text-[12.5px] text-v-fg">{value}</dd>
          )}
        </Fragment>
      ))}
    </dl>
  );
}

export function AuditLog() {
  const { session } = useAuth();
  const isAdmin = isOrgAdmin(session);

  const [types, setTypes] = useState<AuditEventType[]>([]);
  const [agents, setAgents] = useState<AgentApiResponse[]>([]);
  /** False until the agent list has loaded (or failed); the Agent filter stays disabled until then. */
  const [agentsReady, setAgentsReady] = useState(false);
  /** Incremented on each filter change to discard stale "Load more" responses. */
  const generation = useRef(0);
  const [applied, setApplied] = useState<Filters>(DEFAULT_FILTERS);
  // Inputs that only take effect on Search (text) or Apply (custom range).
  const [preset, setPreset] = useState<DatePreset>(DEFAULT_FILTERS.preset);
  const [draftFrom, setDraftFrom] = useState("");
  const [draftTo, setDraftTo] = useState("");
  const [actorInput, setActorInput] = useState("");
  const [targetInput, setTargetInput] = useState("");
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [exportError, setExportError] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);

  const isCustom = preset === "custom";
  const now = new Date();
  const rangeError = isCustom ? auditDateRangeError(draftFrom, draftTo, now) : "";
  const canApplyRange = Boolean(draftFrom && draftTo) && !rangeError;
  const hasFilters =
    !sameFilters(applied, DEFAULT_FILTERS) || preset !== DEFAULT_FILTERS.preset || actorInput !== "" || targetInput !== "";

  const describe = (name: string) => types.find((t) => t.name === name)?.description ?? name;
  const currentNames = useMemo(() => new Map(agents.map((a) => [a.agent_id, a.name])), [agents]);

  useEffect(() => {
    if (!isAdmin) return;
    listAuditEventTypes()
      .then(setTypes)
      .catch(() => {
        /* Non-fatal: the type filter offers only "All events". */
      });
    listAgents()
      .then(setAgents)
      .catch(() => {
        /* Non-fatal: the agent filter offers only "All agents"; events still show recorded names. */
      })
      .finally(() => setAgentsReady(true));
  }, [isAdmin]);

  useEffect(() => {
    if (!isAdmin) return;
    let cancelled = false;
    listAuditEvents({ ...toQuery(applied), limit: PAGE_SIZE })
      .then((page) => {
        if (cancelled) return;
        setEvents(page.events);
        setCursor(page.next_cursor);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load the audit log.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [applied, isAdmin]);

  /** Always reloads, so Search or Apply with unchanged values refreshes the list. */
  function apply(filters: Filters) {
    generation.current += 1;
    // Clear results and cursor from the previous filters.
    setEvents([]);
    setCursor(null);
    setLoading(true);
    setLoadingMore(false);
    setError("");
    setExportError("");
    setExpanded(null);
    // A new object, so the load effect re-runs even when the values are unchanged.
    setApplied({ ...filters });
  }

  function changePreset(next: DatePreset) {
    setPreset(next);
    if (next === "custom") {
      // Start from the applied custom range, if any; filtering waits for Apply.
      setDraftFrom(applied.preset === "custom" ? applied.from : "");
      setDraftTo(applied.preset === "custom" ? applied.to : "");
      return;
    }
    apply({ ...applied, preset: next, from: "", to: "" });
  }

  function applyCustomRange() {
    if (!canApplyRange) return;
    apply({ ...applied, preset: "custom", from: draftFrom, to: draftTo });
  }

  function applySearch() {
    apply({ ...applied, actor: actorInput.trim(), target: targetInput.trim() });
  }

  function clearFilters() {
    setPreset(DEFAULT_FILTERS.preset);
    setDraftFrom("");
    setDraftTo("");
    setActorInput("");
    setTargetInput("");
    // Unapplied input only needs resetting; reload only if the list was filtered.
    if (!sameFilters(applied, DEFAULT_FILTERS)) apply(DEFAULT_FILTERS);
  }

  function loadMore() {
    if (!cursor) return;
    const requested = generation.current;
    const isCurrent = () => requested === generation.current;
    setLoadingMore(true);
    listAuditEvents({ ...toQuery(applied), limit: PAGE_SIZE, cursor })
      .then((page) => {
        if (!isCurrent()) return;
        setEvents((prev) => [...prev, ...page.events]);
        setCursor(page.next_cursor);
      })
      .catch((err) => {
        if (isCurrent()) setError(err instanceof Error ? err.message : "Could not load more events.");
      })
      .finally(() => {
        if (isCurrent()) setLoadingMore(false);
      });
  }

  function exportCsv() {
    setExporting(true);
    setExportError("");
    exportAuditEventsCsv(toQuery(applied))
      .then((blob) =>
        downloadBlob(blob, "text/csv;charset=utf-8", `audit-log-${new Date().toISOString().slice(0, 10)}.csv`),
      )
      .catch((err) => setExportError(err instanceof Error ? err.message : "Could not export the audit log."))
      .finally(() => setExporting(false));
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1.5 border-b border-v-line pb-6">
        <h1 className="text-3xl font-semibold tracking-tight">Audit log</h1>
        <p className="max-w-[62ch] text-sm font-light leading-relaxed text-v-muted">
          Activity in your organisation, including who did what and when.
        </p>
      </div>

      {!isAdmin ? (
        <p className="text-sm text-v-muted">Only organisation admins can view the audit log.</p>
      ) : (
        <>
          {/* Same filter bar as the History page: dropdowns apply on change, text on Search. */}
          <div className="z-30 flex flex-wrap md:sticky md:top-0 items-center gap-x-6 gap-y-3 rounded-v-md border border-v-line bg-white p-3.5 shadow-[var(--v-shadow-card)]">
            <HistoryDateFilter
              preset={preset}
              presets={DATE_PRESETS}
              draftFrom={draftFrom}
              draftTo={draftTo}
              canApply={canApplyRange}
              // The pickers only offer dates within the maximum range of the other date.
              fromMin={draftTo ? earliestAuditFrom(draftTo, now) : undefined}
              toMax={draftFrom ? latestAuditTo(draftFrom, now) : undefined}
              onPresetChange={changePreset}
              onDraftFromChange={setDraftFrom}
              onDraftToChange={setDraftTo}
              onApply={applyCustomRange}
            />

            <div className="flex shrink-0 items-center gap-2">
              <span className={filterLabelClass}>Event</span>
              <Select
                size="sm"
                aria-label="Event type"
                className="!h-9 !py-0 w-[12.5rem]"
                value={applied.type}
                onChange={(e) => apply({ ...applied, type: e.target.value })}
              >
                <option value="">All events</option>
                {types.map((t) => (
                  <option key={t.name} value={t.name}>
                    {t.description}
                  </option>
                ))}
              </Select>
            </div>

            {/* Always rendered so the bar doesn't jump when the agent list arrives; disabled until then. */}
            <div className="flex shrink-0 items-center gap-2">
              <span className={filterLabelClass}>Agent</span>
              <Select
                size="sm"
                aria-label="Agent"
                className="!h-9 !py-0 w-[11rem]"
                value={applied.agent}
                disabled={!agentsReady || agents.length === 0}
                onChange={(e) => apply({ ...applied, agent: e.target.value })}
              >
                <option value="">All agents</option>
                {agents.map((a) => (
                  <option key={a.agent_id} value={a.agent_id}>
                    {a.name}
                  </option>
                ))}
              </Select>
            </div>

            <form
              className="flex max-w-full flex-wrap items-center gap-2 max-sm:w-full"
              onSubmit={(e) => {
                e.preventDefault();
                applySearch();
              }}
            >
              <span className={filterLabelClass}>Actor</span>
              <input
                type="search"
                placeholder="Email"
                aria-label="Actor email"
                value={actorInput}
                onChange={(e) => setActorInput(e.target.value)}
                className={`${inputClass} w-[14rem] max-sm:w-auto max-sm:min-w-[10rem] max-sm:flex-1`}
              />
              <span className={filterLabelClass}>Target</span>
              <input
                type="search"
                placeholder="ID"
                aria-label="Target ID"
                value={targetInput}
                onChange={(e) => setTargetInput(e.target.value)}
                className={`${inputClass} w-[8rem] max-sm:w-auto max-sm:min-w-[6rem] max-sm:flex-1`}
              />
              <Button type="submit" size="sm" variant="outline">
                Search
              </Button>
              {/* Always rendered so the bar doesn't shift when it appears; hidden (and unfocusable)
                  until needed. "Clear" keeps it short enough for Export to share the row. */}
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={clearFilters}
                aria-label="Clear filters"
                className={hasFilters ? "" : "invisible"}
              >
                Clear
              </Button>
            </form>

            {/* Same button style and position as the History page's Export. */}
            <span className="ml-auto flex shrink-0 items-center">
              <Button
                size="sm"
                // Leading icon: less padding before it, more after the text, so the label looks centred.
                className="!pl-2.5 !pr-4"
                onClick={exportCsv}
                disabled={exporting || loading || events.length === 0}
              >
                {exporting ? <Spinner /> : <Download className="size-3.5" strokeWidth={1.75} />}
                Export
              </Button>
            </span>
          </div>
          {isCustom ? (
            // One line: the range hint, replaced by the validation error while the range is invalid.
            <p aria-live="polite" className={`-mt-3 text-xs ${rangeError ? "text-v-danger" : "text-v-muted"}`}>
              {rangeError || "A range can span at most 366 days."}
            </p>
          ) : null}

          {[error, exportError].filter(Boolean).map((message) => (
            <div
              key={message}
              className="rounded-v-md border border-v-danger-line bg-v-danger-pale px-4 py-3 text-sm text-v-danger"
            >
              {message}
            </div>
          ))}

          {loading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-sm text-v-muted">
              <Spinner light={false} /> Loading audit log…
            </div>
          ) : events.length === 0 ? (
            // A load error or an invalid date range is the only message shown, not the empty state too.
            error || rangeError ? null : <p className="py-12 text-center text-sm text-v-muted">No events match these filters.</p>
          ) : (
            <>
              <div className="relative overflow-x-auto rounded-v-md border border-v-line bg-white">
                {/* Fixed layout: long values truncate instead of widening the table.
                    Narrow screens scroll it sideways rather than squeezing every column. */}
                <table className="w-full min-w-[760px] table-fixed text-left text-[13px] lg:min-w-0">
                  <colgroup>
                    <col className="w-10" />
                    <col className="w-[13rem]" />
                    <col />
                    <col className="w-[15rem]" />
                    <col />
                    <col />
                    <col className="w-[6.5rem]" />
                  </colgroup>
                  <thead className="border-b border-v-line bg-v-soft/60 font-mono text-[10px] uppercase tracking-[.1em] text-v-muted">
                    <tr>
                      <th className="px-3 py-2.5" />
                      <th className="px-3 py-2.5 font-medium">Time ({timeZoneLabel()})</th>
                      <th className="px-3 py-2.5 font-medium">Actor</th>
                      <th className="px-3 py-2.5 font-medium">Event</th>
                      <th className="px-3 py-2.5 font-medium">Target</th>
                      <th className="px-3 py-2.5 font-medium">Related</th>
                      <th className="px-3 py-2.5 font-medium">Outcome</th>
                    </tr>
                  </thead>
                  <tbody>
                    {events.map((event) => {
                      const open = expanded === event.id;
                      const target = event.target
                        ? `${event.target.type} ${resourceName(event.target, currentNames)}`
                        : "–";
                      const hiddenRelated = event.related.length - MAX_RELATED_IN_ROW;
                      return (
                        <Fragment key={event.id}>
                          <tr
                            onClick={() => setExpanded(open ? null : event.id)}
                            aria-expanded={open}
                            className="cursor-pointer border-b border-v-line align-top last:border-b-0 hover:bg-v-soft/50"
                          >
                            <td className="px-3 py-2.5 text-v-muted">
                              {open ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                            </td>
                            <td className="truncate px-3 py-2.5 text-v-muted-2">
                              {formatDateTime(event.ts, { seconds: true })}
                            </td>
                            <td className="truncate px-3 py-2.5" title={event.actor.id}>
                              {event.actor.id}
                            </td>
                            <td className="truncate px-3 py-2.5" title={describe(event.type)}>
                              {describe(event.type)}
                            </td>
                            <td className="truncate px-3 py-2.5 font-mono text-[12px] text-v-muted-2" title={target}>
                              {target}
                            </td>
                            <td className="px-3 py-2.5">
                              {event.related.length === 0
                                ? "–"
                                : event.related.slice(0, MAX_RELATED_IN_ROW).map((resource, i) => {
                                    const label = `${resourceTypeLabel(resource.type)}: ${resourceName(resource, currentNames)}`;
                                    const more = i === MAX_RELATED_IN_ROW - 1 && hiddenRelated > 0 ? ` +${hiddenRelated} more` : "";
                                    return (
                                      <div key={`${resource.type}:${resource.id}`} className="truncate" title={label}>
                                        {label}
                                        {more ? <span className="text-v-muted">{more}</span> : null}
                                      </div>
                                    );
                                  })}
                            </td>
                            <td className="px-3 py-2.5">
                              <Badge tone={event.outcome === "success" ? "live" : "danger"}>{event.outcome}</Badge>
                            </td>
                          </tr>
                          {open ? (
                            <tr className="border-b border-v-line bg-v-soft/30">
                              <td />
                              <td colSpan={6} className="px-3 py-3">
                                <EventDetails event={event} currentNames={currentNames} />
                              </td>
                            </tr>
                          ) : null}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Count bottom-left, Load more bottom-right. */}
              <div className="flex items-center justify-between gap-3">
                {/* The API returns no total, so say what is loaded: all of it, or the most recent page(s). */}
                <span className="text-xs text-v-muted">
                  {cursor
                    ? `Showing the ${events.length} most recent events`
                    : `Showing all ${events.length} ${events.length === 1 ? "event" : "events"}`}
                </span>
                {cursor ? (
                  <Button type="button" variant="ghost" size="sm" onClick={loadMore} disabled={loadingMore}>
                    {loadingMore ? <Spinner light={false} /> : null}
                    Load more
                  </Button>
                ) : null}
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
