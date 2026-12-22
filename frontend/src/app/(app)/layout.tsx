import { Suspense } from "react";
import { AuthProvider } from "@/components/AuthProvider";
import { AppSidebar } from "@/components/AppSidebar";
import { WalkthroughProvider } from "@/components/walkthrough";
import { CopilotProvider } from "@/components/copilot/CopilotProvider";
import { DemoBanner } from "@/components/DemoBanner";
import { AppFooter } from "@/components/AppFooter";
import { AdopterStatusBanner, PermissionsProvider } from "@/components/PermissionsProvider";

/* The shell padding and the height it takes up are CSS variables so full-height
 * pages and edge-to-edge bars (wizard footers, section navs) can follow them:
 * --shell-px / --shell-pt are main's padding, --shell-chrome is the height a
 * page must leave for the top bar and main's padding. */
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <AuthProvider>
      <PermissionsProvider>
        <WalkthroughProvider>
          <CopilotProvider>
            <div className="contents [--shell-chrome:88px] [--shell-pt:16px] [--shell-px:16px] md:[--shell-chrome:60px] md:[--shell-pt:30px] md:[--shell-px:34px]">
              <DemoBanner />
              <AdopterStatusBanner />
              <div className="flex min-h-dvh flex-col bg-v-bg md:flex-row">
                <div className="sticky top-0 z-40 shrink-0 md:h-dvh">
                  <Suspense fallback={<div className="h-14 border-b border-v-line bg-v-panel md:h-full md:w-16 md:border-b-0 md:border-r" />}>
                    <AppSidebar />
                  </Suspense>
                </div>
                <main className="flex min-w-0 flex-1 flex-col px-(--shell-px) pb-6 pt-(--shell-pt)">
                  <div className="min-w-0 flex-1">{children}</div>
                  <AppFooter />
                </main>
              </div>
            </div>
          </CopilotProvider>
        </WalkthroughProvider>
      </PermissionsProvider>
    </AuthProvider>
  );
}
