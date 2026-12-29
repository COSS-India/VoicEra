"use client";

import { Suspense, useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

function SlaAnalyticsRedirect() {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    const params = new URLSearchParams(searchParams.toString());
    params.set("view", "sla");
    router.replace(`/telemetry?${params.toString()}`);
  }, [router, searchParams]);

  return null;
}

export default function SlaAnalyticsPage() {
  return (
    <Suspense fallback={null}>
      <SlaAnalyticsRedirect />
    </Suspense>
  );
}
