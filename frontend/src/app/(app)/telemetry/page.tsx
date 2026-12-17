"use client";

import { Suspense } from "react";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";
import { Telemetry } from "@/components/dashboard/Telemetry";
import { TelemetryViewSwitch } from "@/components/dashboard/TelemetryViewSwitch";
import { Spinner } from "@/components/ui/Spinner";
import { useToast } from "@/components/ui/useToast";
import { RequirePermission } from "@/components/PermissionsProvider";

const SlaAnalytics = dynamic(
  () => import("@/components/dashboard/SlaAnalytics").then((mod) => mod.SlaAnalytics),
  {
    loading: () => (
      <div className="flex items-center justify-center gap-2 py-16 text-sm text-v-muted">
        <Spinner />
        Loading SLA analytics…
      </div>
    ),
  },
);

function TelemetryPageInner() {
  const { notify, toastNode } = useToast();
  const searchParams = useSearchParams();
  const callId = searchParams.get("call");
  const campaignId = searchParams.get("campaign");
  const view = searchParams.get("view") === "sla" ? "sla" : "calls";

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-4 border-b border-v-line pb-6">
        <div className="flex flex-col gap-1">
          <h1 className="text-3xl font-semibold tracking-tight">Telemetry</h1>
          <p className="max-w-2xl text-sm font-light leading-relaxed text-v-muted">
            {view === "sla"
              ? "Campaign health and agreed targets versus actuals."
              : "Per-turn STT, LLM, and TTS latency for completed calls."}
          </p>
        </div>
        <TelemetryViewSwitch view={view} />
      </div>

      {view === "sla" ? (
        <SlaAnalytics onNotify={notify} initialCampaignId={campaignId} />
      ) : (
        <Telemetry onNotify={notify} initialCallId={callId} />
      )}
      {toastNode}
    </>
  );
}

export default function TelemetryPage() {
  return (
    <main className="flex w-full flex-col gap-6">
      <RequirePermission permission="telemetry:read" what="view call telemetry">
        <Suspense fallback={null}>
          <TelemetryPageInner />
        </Suspense>
      </RequirePermission>
    </main>
  );
}
