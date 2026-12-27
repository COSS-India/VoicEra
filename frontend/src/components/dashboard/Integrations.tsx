"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Brain,
  Check,
  Eye,
  EyeOff,
  Mic,
  Phone,
  Plug,
  Plus,
  Save,
  Search,
  Settings2,
  Trash2,
  Volume2,
  type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { ProviderTypeBadge } from "@/components/ui/ProviderTypeBadge";
import { Spinner } from "@/components/ui/Spinner";
import { Dialog, DialogHeader } from "@/components/ui/Dialog";
import {
  deleteProviderAuth,
  getAuthCatalog,
  getProviderAuth,
  getProviderAvailability,
  listConfiguredProviders,
  upsertProviderAuth,
} from "@/lib/api-client";
import type {
  AuthCatalog,
  AuthProviderCatalog,
  CatalogPairField,
  ProviderAvailability,
} from "@/lib/catalog-types";
import { AUTH_KIND_ORDER, formatProviderTypeLabel, humanizeFieldKey, secretFieldNames } from "@/lib/catalog-utils";

const KIND_META: Record<
  string,
  { label: string; fullLabel: string; icon: LucideIcon; badgeClass: string }
> = {
  llm: {
    label: "LLM",
    fullLabel: "Language Models",
    icon: Brain,
    badgeClass: "bg-purple-500/10 text-purple-700 border-purple-500/20",
  },
  stt: {
    label: "STT",
    fullLabel: "Speech-to-Text",
    icon: Mic,
    badgeClass: "bg-sky-500/10 text-sky-700 border-sky-500/20",
  },
  tts: {
    label: "TTS",
    fullLabel: "Text-to-Speech",
    icon: Volume2,
    badgeClass: "bg-emerald-500/10 text-emerald-700 border-emerald-500/20",
  },
  telephony: {
    label: "Telephony",
    fullLabel: "Telephony",
    icon: Phone,
    badgeClass: "bg-amber-500/10 text-amber-700 border-amber-500/20",
  },
};

function kindMeta(kind: string) {
  return (
    KIND_META[kind] ?? {
      label: kind.slice(0, 3).toUpperCase(),
      fullLabel: kind.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
      icon: Plug,
      badgeClass: "bg-v-soft text-v-muted-2 border-v-line",
    }
  );
}

type ProviderEntry = { providerId: string; catalog: AuthProviderCatalog };

/**
 * Stored secrets come back masked (e.g. `****1234`) — the API never returns a
 * key in plaintext. These are display hints only; they must never be submitted
 * back as values.
 */
function authValuesToHints(secrets: string[], auth: Record<string, unknown>): Record<string, string> {
  return Object.fromEntries(
    secrets.map((k) => {
      const v = auth[k];
      return [k, v != null && v !== "" ? String(v) : ""];
    }),
  );
}

function emptyPairRow(pairFields: CatalogPairField[]): Record<string, string> {
  return Object.fromEntries(pairFields.map((f) => [f.key, ""]));
}

function normalizePairValue(field: CatalogPairField, raw: string): string {
  const value = raw.trim();
  if (field.normalize === "digits") {
    return value.replace(/\D+/g, "");
  }
  if (field.normalize === "e164") {
    const wantsPlus = value.startsWith("+") || raw.trimStart().startsWith("+");
    const digits = value.replace(/\D+/g, "");
    if (!digits) {
      return wantsPlus ? "+" : "";
    }
    return `+${digits}`;
  }
  return value;
}

function parsePairRows(raw: string, pairFields: CatalogPairField[]): Record<string, string>[] {
  const fallback = [emptyPairRow(pairFields)];
  const trimmed = raw.trim();
  if (!trimmed || trimmed.includes("*")) return fallback;
  try {
    const parsed = JSON.parse(trimmed) as unknown;
    if (!Array.isArray(parsed) || parsed.length === 0) return fallback;
    return parsed.map((item) => {
      const row = emptyPairRow(pairFields);
      if (item && typeof item === "object") {
        for (const field of pairFields) {
          const value = (item as Record<string, unknown>)[field.key];
          row[field.key] = normalizePairValue(field, value != null ? String(value) : "");
        }
      }
      return row;
    });
  } catch {
    return fallback;
  }
}

function serializePairRows(rows: Record<string, string>[], pairFields: CatalogPairField[]): string {
  const cleaned = rows
    .map((row) =>
      Object.fromEntries(
        pairFields.map((f) => [f.key, normalizePairValue(f, row[f.key] ?? "")]),
      ),
    )
    .filter((row) => pairFields.every((f) => row[f.key]));
  return JSON.stringify(cleaned);
}

function PairFieldsEditor({
  fieldKey,
  label,
  description,
  pairFields,
  value,
  onChange,
  disabled,
}: {
  fieldKey: string;
  label: string;
  description?: string;
  pairFields: CatalogPairField[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const [rows, setRows] = useState(() => parsePairRows(value, pairFields));

  useEffect(() => {
    setRows(parsePairRows(value, pairFields));
    // Re-hydrate when saved auth loads; pairFields identity is stable per provider.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);

  function commit(next: Record<string, string>[]) {
    setRows(next);
    onChange(serializePairRows(next, pairFields));
  }

  const inputClassName =
    "w-full rounded-v-sm border border-v-line-strong bg-white py-2.5 px-3.5 text-[14px] transition-colors focus:border-v-accent focus:outline-none disabled:cursor-wait disabled:bg-v-soft/60";

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <label className="text-[13px] font-medium text-v-fg">{label}</label>
        <button
          type="button"
          disabled={disabled}
          onClick={() => commit([...rows, emptyPairRow(pairFields)])}
          aria-label={`Add ${label.toLowerCase()} pair`}
          className="inline-flex size-8 cursor-pointer items-center justify-center rounded-v-sm border border-v-line text-v-muted transition-colors hover:border-v-accent hover:bg-v-soft hover:text-v-fg disabled:pointer-events-none disabled:opacity-40"
        >
          <Plus className="size-4" strokeWidth={1.75} />
        </button>
      </div>
      {description ? <span className="text-xs font-light text-v-muted">{description}</span> : null}
      <div className="flex flex-col gap-3">
        {rows.map((row, index) => (
          <div
            key={`${fieldKey}-pair-${index}`}
            className="rounded-v-sm border border-v-line bg-v-soft/30 p-3"
          >
            <div className="mb-2 flex items-center justify-between gap-2">
              <span className="text-[12px] font-medium text-v-muted">Pair {index + 1}</span>
              {rows.length > 1 ? (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => commit(rows.filter((_, i) => i !== index))}
                  aria-label={`Remove pair ${index + 1}`}
                  className="inline-flex size-7 cursor-pointer items-center justify-center rounded-v-sm text-v-muted transition-colors hover:bg-white hover:text-v-danger disabled:pointer-events-none disabled:opacity-40"
                >
                  <Trash2 className="size-3.5" strokeWidth={1.75} />
                </button>
              ) : null}
            </div>
            <div className="flex flex-col gap-2.5">
              {pairFields.map((field) => (
                <div key={field.key} className="flex flex-col gap-1">
                  <label
                    htmlFor={`${fieldKey}-${index}-${field.key}`}
                    className="text-[12.5px] font-medium text-v-fg"
                  >
                    {field.label ?? humanizeFieldKey(field.key)}
                  </label>
                  <input
                    id={`${fieldKey}-${index}-${field.key}`}
                    type="text"
                    inputMode={
                      field.normalize === "digits" || field.normalize === "e164"
                        ? "tel"
                        : undefined
                    }
                    autoComplete="off"
                    spellCheck={false}
                    disabled={disabled}
                    placeholder={disabled ? "Loading…" : field.placeholder ?? `Enter ${(field.label ?? field.key).toLowerCase()}`}
                    value={row[field.key] ?? ""}
                    onChange={(e) => {
                      const nextValue = normalizePairValue(field, e.target.value);
                      const next = rows.map((r, i) =>
                        i === index ? { ...r, [field.key]: nextValue } : r,
                      );
                      commit(next);
                    }}
                    className={inputClassName}
                  />
                  {field.description ? (
                    <span className="text-[11.5px] font-light text-v-muted">{field.description}</span>
                  ) : null}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function SecretField({
  fieldKey,
  label,
  description,
  value,
  visible,
  onToggleVisible,
  onChange,
  disabled,
  savedMask,
  multiline,
}: {
  fieldKey: string;
  label: string;
  description?: string;
  value: string;
  visible: boolean;
  onToggleVisible: () => void;
  onChange: (value: string) => void;
  disabled?: boolean;
  /** Stored value as the API masks it (`*********ab12`), if one exists. */
  savedMask?: string;
  multiline?: boolean;
}) {
  // Only the trailing characters identify the stored value; the asterisks are
  // padded to its length and would read as noise in the UI.
  const savedTail = savedMask ? savedMask.replace(/^\*+/, "") : "";
  const inputClassName =
    "w-full rounded-v-sm border border-v-line-strong bg-white py-2.5 pl-3.5 pr-10 text-[14px] transition-colors focus:border-v-accent focus:outline-none disabled:cursor-wait disabled:bg-v-soft/60";
  const placeholder = disabled ? "Loading…" : savedMask ? "Enter a new value" : `Enter ${label.toLowerCase()}`;
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={fieldKey} className="text-[13px] font-medium text-v-fg">
        {label}
      </label>
      <div className="relative">
        {multiline ? (
          <textarea
            id={fieldKey}
            autoComplete="off"
            spellCheck={false}
            disabled={disabled}
            rows={5}
            placeholder={placeholder}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className={`${inputClassName} font-mono text-[12.5px] leading-relaxed`}
          />
        ) : (
          <input
            id={fieldKey}
            type={visible ? "text" : "password"}
            autoComplete="new-password"
            spellCheck={false}
            disabled={disabled}
            placeholder={placeholder}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            className={inputClassName}
          />
        )}
        {!multiline ? (
          <button
            type="button"
            disabled={disabled}
            onClick={onToggleVisible}
            aria-label={visible ? `Hide ${label}` : `Show ${label}`}
            className="absolute right-2 top-1/2 flex size-8 -translate-y-1/2 cursor-pointer items-center justify-center rounded-v-sm text-v-muted transition-colors hover:bg-v-soft hover:text-v-fg disabled:pointer-events-none disabled:opacity-40"
          >
            {visible ? <EyeOff className="size-4" strokeWidth={1.75} /> : <Eye className="size-4" strokeWidth={1.75} />}
          </button>
        ) : null}
      </div>
      {description ? <span className="text-xs font-light text-v-muted">{description}</span> : null}
      {savedMask ? (
        <span className="text-xs font-light text-v-muted">
          {savedTail ? `Currently set, ending in ${savedTail}.` : "Currently set."} Leave blank to
          keep it.
        </span>
      ) : null}
    </div>
  );
}

function ConnectModal({
  entry,
  configured,
  provided,
  saving,
  onSave,
  onDisconnect,
  onClose,
}: {
  entry: ProviderEntry;
  configured: boolean;
  /** Works without this org's credentials — so removing them falls back. */
  provided: boolean;
  saving: boolean;
  onSave: (values: Record<string, string>) => Promise<void> | void;
  onDisconnect: () => Promise<void> | void;
  onClose: () => void;
}) {
  const { providerId, catalog } = entry;
  const secrets = useMemo(() => secretFieldNames(catalog), [catalog]);
  const displayName = catalog.name ?? providerId;
  const kinds = catalog.kinds ?? [];
  // The provider keeps working on the deployment's credentials if this org
  // removes its own, so "Disconnect" would overstate what the button does.
  const hasProvidedFallback = provided;

  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(secrets.map((k) => [k, ""])),
  );
  const [visible, setVisible] = useState<Record<string, boolean>>({});
  const [hints, setHints] = useState<Record<string, string>>({});
  const [loadingAuth, setLoadingAuth] = useState(configured);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!configured) return;
    let cancelled = false;
    setLoadingAuth(true);
    getProviderAuth(providerId)
      .then((res) => {
        // Hints only. The inputs stay empty: a field left blank keeps its
        // stored value, so a masked value must never become the value.
        if (!cancelled) setHints(authValuesToHints(secrets, res.auth));
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Could not load saved credentials.");
      })
      .finally(() => {
        if (!cancelled) setLoadingAuth(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [configured, providerId]);

  // A required field that already has a stored value may be left blank — the
  // API merges omitted fields over the stored ones rather than clearing them.
  const hasRequiredValues = secrets.every((k) => {
    if (!catalog.required?.includes(k)) return true;
    const field = catalog.fields?.[k];
    const raw = values[k]?.trim() ?? "";
    if (!raw) return Boolean(hints[k]);
    if (field?.pair_fields?.length) {
      try {
        const parsed = JSON.parse(raw) as unknown;
        return Array.isArray(parsed) && parsed.length > 0;
      } catch {
        return false;
      }
    }
    return true;
  });

  async function handleSave() {
    setError("");
    if (!hasRequiredValues) {
      setError("Fill in the required fields.");
      return;
    }
    try {
      await onSave(values);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save credentials.");
    }
  }

  return (
    <Dialog open onClose={onClose} widthClassName="max-w-md">
      <DialogHeader
        title={
          configured
            ? `Manage ${displayName}`
            : hasProvidedFallback
              ? `Use your own ${displayName} credentials`
              : `Connect ${displayName}`
        }
        subtitle={
          configured
            ? hasProvidedFallback
              ? `Update your credentials, or remove them to go back to the ones provided by this deployment.`
              : "Update your credentials or disconnect this integration."
            : hasProvidedFallback
              ? `${displayName} currently runs on credentials provided VoicEra. Yours will replace them for this organisation.`
              : `Enter your ${displayName} credentials to enable ${kinds
                  .map((k) => kindMeta(k).fullLabel)
                  .join(", ")}.`
        }
        onClose={onClose}
      />

      {/* Explicit max-height: flex+max-h alone does not create a scrollport. */}
      <div className="flex max-h-[calc(85vh-10rem)] flex-col gap-4 overflow-y-auto overscroll-contain p-5">
        {kinds.length > 0 ? (
          <div className="flex flex-wrap gap-1.5">
            {kinds.map((k) => {
              const meta = kindMeta(k);
              const Icon = meta.icon;
              return (
                <span
                  key={k}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${meta.badgeClass}`}
                >
                  <Icon className="size-3.5" strokeWidth={1.75} />
                  {meta.fullLabel}
                </span>
              );
            })}
          </div>
        ) : null}

        <div className="flex flex-col gap-3.5">
          {secrets.map((key) => {
            const field = catalog.fields?.[key];
            if (field?.pair_fields?.length) {
              return (
                <PairFieldsEditor
                  key={key}
                  fieldKey={`${providerId}-${key}`}
                  label={field.ui_label ?? humanizeFieldKey(key)}
                  description={field.description}
                  pairFields={field.pair_fields}
                  value={values[key] ?? ""}
                  onChange={(v) => setValues((prev) => ({ ...prev, [key]: v }))}
                  disabled={loadingAuth}
                />
              );
            }
            return (
              <SecretField
                key={key}
                fieldKey={`${providerId}-${key}`}
                label={humanizeFieldKey(key)}
                description={field?.description}
                value={values[key] ?? ""}
                visible={Boolean(visible[key])}
                onToggleVisible={() => setVisible((prev) => ({ ...prev, [key]: !prev[key] }))}
                onChange={(v) => setValues((prev) => ({ ...prev, [key]: v }))}
                disabled={loadingAuth}
                savedMask={hints[key] || undefined}
                multiline={Boolean(field?.multiline)}
              />
            );
          })}
        </div>

        <p className="text-xs font-light text-v-muted">
          Your credentials are encrypted and stored securely.
        </p>

        {error ? <p className="text-[12.5px] text-v-danger">{error}</p> : null}
      </div>

      <div className="flex shrink-0 flex-col-reverse gap-2 border-t border-v-line bg-white px-5 py-4 sm:flex-row sm:items-center">
        {configured ? (
          <Button variant="danger-outline" size="sm" disabled={saving} onClick={onDisconnect} className="sm:mr-auto">
            <Trash2 className="size-3.5" strokeWidth={1.75} />
            {hasProvidedFallback ? "Remove my credentials" : "Disconnect"}
          </Button>
        ) : null}
        <Button size="sm" disabled={saving || loadingAuth} onClick={handleSave} className="sm:ml-auto">
          {saving ? (
            <>
              <Spinner /> Saving…
            </>
          ) : (
            <>
              <Save className="size-3.5" strokeWidth={1.75} />
              {configured ? "Update" : "Connect"}
            </>
          )}
        </Button>
      </div>
    </Dialog>
  );
}

export function Integrations({
  onNotify,
}: {
  onNotify: (title: string, note: string) => void;
}) {
  const [catalog, setCatalog] = useState<AuthCatalog | null>(null);
  const [configured, setConfigured] = useState<string[]>([]);
  const [availability, setAvailability] = useState<Record<string, ProviderAvailability>>({});
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [search, setSearch] = useState("");
  const [activeKind, setActiveKind] = useState<"all" | string>("all");
  const [activeProviderType, setActiveProviderType] = useState<"all" | string>("all");
  const [selected, setSelected] = useState<ProviderEntry | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoadError("");
    try {
      const [cat, cfg, sources] = await Promise.all([
        getAuthCatalog(),
        listConfiguredProviders(),
        getProviderAvailability(),
      ]);
      setCatalog(cat);
      setConfigured(cfg);
      setAvailability(sources);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Could not load integrations.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const allProviders = useMemo<ProviderEntry[]>(() => {
    if (!catalog) return [];
    return Object.entries(catalog)
      .map(([providerId, entry]) => ({ providerId, catalog: entry }))
      .sort((a, b) => (a.catalog.name ?? a.providerId).localeCompare(b.catalog.name ?? b.providerId));
  }, [catalog]);

  const isTelephony = (entry: AuthProviderCatalog) => (entry.kinds ?? []).includes("telephony");

  const telephonyList = useMemo(
    () => allProviders.filter(({ catalog: entry }) => isTelephony(entry)),
    [allProviders],
  );

  const nonTelephonyProviders = useMemo(
    () => allProviders.filter(({ catalog: entry }) => !isTelephony(entry)),
    [allProviders],
  );

  const kindTabs = useMemo(() => {
    const present = new Set<string>();
    nonTelephonyProviders.forEach(({ catalog: entry }) => (entry.kinds ?? []).forEach((k) => present.add(k)));
    return [
      ...AUTH_KIND_ORDER.filter((k) => k !== "telephony" && present.has(k)),
      ...[...present]
        .filter((k) => k !== "telephony" && !(AUTH_KIND_ORDER as readonly string[]).includes(k))
        .sort(),
    ];
  }, [nonTelephonyProviders]);

  const providerTypeTabs = useMemo(() => {
    const present = new Set<string>();
    allProviders.forEach(({ catalog }) => {
      if (catalog.provider_type) present.add(catalog.provider_type);
    });
    return (["cloud", "adapter", "local"] as const).filter((t) => present.has(t));
  }, [allProviders]);

  const matchesProviderType = useCallback(
    (entry: AuthProviderCatalog) =>
      activeProviderType === "all" || entry.provider_type === activeProviderType,
    [activeProviderType],
  );

  /** Usable right now — the org connected it, the platform supplies it, or it
   * runs on the model-server. All three read as "connected" to the user; only
   * the available actions differ. */
  const isConnected = useCallback(
    (providerId: string) => Boolean(availability[providerId]?.source),
    [availability],
  );

  const connectedList = useMemo(
    () =>
      nonTelephonyProviders.filter(
        ({ providerId, catalog: entry }) => isConnected(providerId) && matchesProviderType(entry),
      ),
    [nonTelephonyProviders, isConnected, matchesProviderType],
  );

  const filteredTelephonyList = useMemo(
    () => telephonyList.filter(({ catalog: entry }) => matchesProviderType(entry)),
    [telephonyList, matchesProviderType],
  );

  const availableList = useMemo(() => {
    return nonTelephonyProviders.filter(({ providerId, catalog: entry }) => {
      if (isConnected(providerId)) return false;
      const name = entry.name ?? providerId;
      const matchesSearch =
        search.trim() === "" ||
        name.toLowerCase().includes(search.trim().toLowerCase()) ||
        providerId.toLowerCase().includes(search.trim().toLowerCase());
      const matchesKind = activeKind === "all" || (entry.kinds ?? []).includes(activeKind);
      const matchesType = matchesProviderType(entry);
      return matchesSearch && matchesKind && matchesType;
    });
  }, [nonTelephonyProviders, isConnected, search, activeKind, matchesProviderType]);

  async function handleSave(entry: ProviderEntry, values: Record<string, string>) {
    setSaving(true);
    try {
      const secrets = secretFieldNames(entry.catalog);
      const auth: Record<string, unknown> = {};
      for (const key of secrets) {
        const v = values[key]?.trim();
        if (v) auth[key] = v;
      }
      if (!Object.keys(auth).length) throw new Error("Enter a new value for at least one field.");
      await upsertProviderAuth(entry.providerId, auth);
      onNotify("Saved", `${entry.catalog.name ?? entry.providerId} credentials updated.`);
      setSelected(null);
      await load();
    } finally {
      setSaving(false);
    }
  }

  async function handleDisconnect(entry: ProviderEntry) {
    setSaving(true);
    const name = entry.catalog.name ?? entry.providerId;
    // Deleting org credentials on a provided provider falls back to the
    // deployment's — saying "disconnected" there would be untrue.
    const fallsBack = availability[entry.providerId]?.provided ?? false;
    try {
      await deleteProviderAuth(entry.providerId);
      onNotify(
        fallsBack ? "Reverted" : "Removed",
        fallsBack
          ? `${name} is back on the credentials provided VoicEra.`
          : `${name} credentials deleted.`,
      );
      setSelected(null);
      await load();
    } catch (err) {
      onNotify("Couldn't disconnect", err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setSaving(false);
    }
  }

  const hasActiveFilters =
    search.trim().length > 0 || activeKind !== "all" || activeProviderType !== "all";
  const clearFilters = () => {
    setSearch("");
    setActiveKind("all");
    setActiveProviderType("all");
  };

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1.5 border-b border-v-line pb-6">
        <h1 className="text-3xl font-semibold tracking-tight">Integrations</h1>
        <p className="max-w-2xl text-sm font-light leading-relaxed text-v-muted">
          Connect API providers to enable speech recognition, voice synthesis, and language models.
        </p>
      </div>

      {loadError ? (
        <div className="rounded-v-md border border-v-danger-line bg-v-danger-pale px-4 py-3 text-sm text-v-danger">
          {loadError}
        </div>
      ) : null}

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-v-muted">
          <Spinner light={false} /> Loading integrations…
        </div>
      ) : (
        <>
          {providerTypeTabs.length > 0 ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-mono text-[10px] uppercase tracking-[.16em] text-v-muted">Provider type</span>
              <div className="flex flex-wrap gap-1 rounded-v-sm border border-v-line bg-v-soft/50 p-1">
                <button
                  type="button"
                  onClick={() => setActiveProviderType("all")}
                  aria-pressed={activeProviderType === "all"}
                  className={`cursor-pointer rounded-v-sm px-3 py-1.5 text-[13px] font-medium transition-colors ${
                    activeProviderType === "all"
                      ? "bg-white text-v-fg shadow-[0_1px_0_rgba(11,11,12,0.06)]"
                      : "text-v-muted hover:text-v-fg"
                  }`}
                >
                  All
                </button>
                {providerTypeTabs.map((type) => {
                  const active = activeProviderType === type;
                  const label = formatProviderTypeLabel(type) ?? type;
                  return (
                    <button
                      key={type}
                      type="button"
                      onClick={() => setActiveProviderType(type)}
                      aria-pressed={active}
                      className={`cursor-pointer rounded-v-sm px-3 py-1.5 text-[13px] font-medium transition-colors ${
                        active ? "bg-white text-v-fg shadow-[0_1px_0_rgba(11,11,12,0.06)]" : "text-v-muted hover:text-v-fg"
                      }`}
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
              {activeProviderType !== "all" ? (
                <Button size="sm" variant="ghost" onClick={() => setActiveProviderType("all")}>
                  Clear type
                </Button>
              ) : null}
            </div>
          ) : null}

          {connectedList.length > 0 ? (
            <section className="flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <h2 className="font-mono text-[10px] uppercase tracking-[.16em] text-v-muted">Connected</h2>
                <Badge tone="accent">{connectedList.length}</Badge>
              </div>
              <div className="overflow-hidden rounded-v-md border border-v-line bg-white">
                <div className="divide-y divide-v-line">
                  {connectedList.map((entry) => {
                    const name = entry.catalog.name ?? entry.providerId;
                    const source = availability[entry.providerId]?.source ?? null;
                    // Provided = works without this org connecting anything.
                    // Those can be overridden with your own credentials; local
                    // ones have no credential to manage at all.
                    const isProvided = source !== "org";
                    const canOverride = secretFieldNames(entry.catalog).length > 0;
                    return (
                      <div
                        key={entry.providerId}
                        className="flex items-center justify-between gap-3 px-4 py-3.5 transition-colors hover:bg-v-soft/50"
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-emerald-500/10">
                            <Check className="size-4 text-emerald-600" strokeWidth={2} />
                          </span>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-medium text-v-fg">{name}</span>
                              <div className="flex gap-1">
                                {(entry.catalog.kinds ?? []).map((k) => {
                                  const meta = kindMeta(k);
                                  return (
                                    <span
                                      key={k}
                                      className={`rounded-full border px-1.5 py-0.5 text-[10px] font-medium ${meta.badgeClass}`}
                                    >
                                      {meta.label}
                                    </span>
                                  );
                                })}
                                <ProviderTypeBadge providerType={entry.catalog.provider_type} />
                              </div>
                            </div>
                          </div>
                        </div>
                        {!isProvided || canOverride ? (
                          <Button variant="ghost" size="sm" onClick={() => setSelected(entry)}>
                            <Settings2 className="size-3.5" strokeWidth={1.75} />
                            {isProvided ? "Use own credentials" : "Manage"}
                          </Button>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              </div>
            </section>
          ) : null}

          {telephonyList.length > 0 ? (
            <section className="flex flex-col gap-3">
              <div className="flex items-center gap-2">
                <h2 className="font-mono text-[10px] uppercase tracking-[.16em] text-v-muted">Telephony</h2>
              </div>
              <div className="overflow-hidden rounded-v-md border border-v-line bg-white">
                <div className="divide-y divide-v-line">
                  {filteredTelephonyList.map((entry) => {
                    const name = entry.catalog.name ?? entry.providerId;
                    const connected = configured.includes(entry.providerId);
                    return (
                      <div
                        key={entry.providerId}
                        className="flex items-center justify-between gap-3 px-4 py-3.5 transition-colors hover:bg-v-soft/50"
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-amber-500/10">
                            <Phone className="size-4 text-amber-600" strokeWidth={1.75} />
                          </span>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-medium text-v-fg">{name}</span>
                              <span className="rounded-full border border-v-line bg-v-soft px-1.5 py-0.5 text-[10px] font-medium text-v-muted-2">
                                Telephony
                              </span>
                              <ProviderTypeBadge providerType={entry.catalog.provider_type} />
                              {connected ? (
                                <span className="flex size-5 items-center justify-center rounded-full bg-emerald-500/10">
                                  <Check className="size-3 text-emerald-600" strokeWidth={2} />
                                </span>
                              ) : null}
                            </div>
                          </div>
                        </div>
                        <Button variant="ghost" size="sm" onClick={() => setSelected(entry)}>
                          {connected ? (
                            <>
                              <Settings2 className="size-3.5" strokeWidth={1.75} />
                              Manage
                            </>
                          ) : (
                            <>
                              <Plus className="size-3.5" strokeWidth={1.75} />
                              Connect
                            </>
                          )}
                        </Button>
                      </div>
                    );
                  })}
                </div>
              </div>
            </section>
          ) : null}

          <section className="flex flex-col gap-4">
            <div className="flex items-center gap-2">
              <h2 className="font-mono text-[10px] uppercase tracking-[.16em] text-v-muted">Available</h2>
            </div>

            <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
              <div className="relative min-w-0 flex-1 sm:max-w-sm">
                <Search
                  className="pointer-events-none absolute left-3.5 top-1/2 size-4 -translate-y-1/2 text-v-muted"
                  strokeWidth={1.75}
                />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search providers…"
                  aria-label="Search providers"
                  className="w-full rounded-v-sm border border-v-line bg-v-soft/80 py-2.5 pl-10 pr-3.5 text-[14px] transition-colors placeholder:text-v-muted focus:border-v-accent focus:bg-white focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap gap-1 rounded-v-sm border border-v-line bg-v-soft/50 p-1">
                <button
                  type="button"
                  onClick={() => setActiveKind("all")}
                  aria-pressed={activeKind === "all"}
                  className={`cursor-pointer rounded-v-sm px-3 py-1.5 text-[13px] font-medium transition-colors ${
                    activeKind === "all" ? "bg-white text-v-fg shadow-[0_1px_0_rgba(11,11,12,0.06)]" : "text-v-muted hover:text-v-fg"
                  }`}
                >
                  All kinds
                </button>
                {kindTabs.map((k) => {
                  const meta = kindMeta(k);
                  const Icon = meta.icon;
                  const active = activeKind === k;
                  return (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setActiveKind(k)}
                      aria-pressed={active}
                      className={`inline-flex cursor-pointer items-center gap-1.5 rounded-v-sm px-3 py-1.5 text-[13px] font-medium transition-colors ${
                        active ? "bg-white text-v-fg shadow-[0_1px_0_rgba(11,11,12,0.06)]" : "text-v-muted hover:text-v-fg"
                      }`}
                    >
                      <Icon className="size-3.5" strokeWidth={1.75} />
                      {meta.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {availableList.length > 0 ? (
              <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
                {availableList.map((entry) => {
                  const name = entry.catalog.name ?? entry.providerId;
                  // A provider with no secret fields has nothing to connect —
                  // a local one shows up here only when the model-server is
                  // unreachable, and opening the dialog would be a dead end.
                  const connectable = secretFieldNames(entry.catalog).length > 0;
                  return (
                    <button
                      key={entry.providerId}
                      type="button"
                      disabled={!connectable}
                      onClick={connectable ? () => setSelected(entry) : undefined}
                      className="group flex flex-col gap-2 rounded-v-md border border-v-line bg-white p-4 text-left transition-shadow enabled:cursor-pointer enabled:hover:shadow-[0_4px_16px_rgba(11,11,12,0.08)] disabled:cursor-default"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="font-medium text-v-fg">{name}</span>
                        {connectable ? (
                          <span className="flex items-center gap-1 rounded-full border border-v-line px-2.5 py-1 text-xs font-medium text-v-muted opacity-0 transition-opacity group-hover:opacity-100">
                            <Plus className="size-3.5" strokeWidth={1.75} />
                            Connect
                          </span>
                        ) : null}
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {(entry.catalog.kinds ?? []).map((k) => {
                          const meta = kindMeta(k);
                          return (
                            <span
                              key={k}
                              className={`rounded-full border px-1.5 py-0.5 text-[10px] font-medium ${meta.badgeClass}`}
                            >
                              {meta.label}
                            </span>
                          );
                        })}
                        <ProviderTypeBadge providerType={entry.catalog.provider_type} />
                      </div>
                    </button>
                  );
                })}
              </div>
            ) : (
              <div className="flex flex-col items-center gap-2 rounded-v-md border border-dashed border-v-line bg-white px-6 py-12 text-center">
                <div className="rounded-full bg-v-soft p-3">
                  <Search className="size-5 text-v-muted" strokeWidth={1.75} />
                </div>
                <p className="text-sm text-v-muted">
                  {hasActiveFilters ? "No providers match your filters" : "All providers are connected"}
                </p>
                {hasActiveFilters ? (
                  <Button size="sm" variant="ghost" onClick={clearFilters}>
                    Clear filters
                  </Button>
                ) : null}
              </div>
            )}
          </section>
        </>
      )}

      {selected ? (
        <ConnectModal
          entry={selected}
          configured={configured.includes(selected.providerId)}
          provided={availability[selected.providerId]?.provided ?? false}
          saving={saving}
          onSave={(values) => handleSave(selected, values)}
          onDisconnect={() => handleDisconnect(selected)}
          onClose={() => setSelected(null)}
        />
      ) : null}
    </div>
  );
}
