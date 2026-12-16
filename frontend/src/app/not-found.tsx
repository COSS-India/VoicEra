import type { Metadata } from "next";
import Link from "next/link";
import { LogoMark } from "@/components/ui/VoicEraMark";

export const metadata: Metadata = { title: "Page not found · VoicEra" };

export default function NotFound() {
  return (
    <main className="flex min-h-screen w-full flex-col px-6 py-8 sm:px-12">
      <Link href="/" aria-label="VoicEra home" className="self-start">
        <LogoMark size={28} />
      </Link>

      <div className="flex flex-1 flex-col items-center justify-center pb-16 text-center">
        <p aria-hidden className="m-0 text-[96px] font-semibold leading-none tracking-tighter text-v-line-strong sm:text-[128px]">
          404
        </p>
        <h1 className="m-0 mt-6 text-2xl font-semibold tracking-tight">Page not found</h1>
        <p className="m-0 mt-2 max-w-[38ch] text-sm leading-relaxed text-v-muted">
          The page you&apos;re looking for doesn&apos;t exist or has moved.
        </p>
        <div className="mt-8 flex items-center gap-6">
          <Link
            href="/"
            className="rounded-v-sm bg-v-fg px-4 py-2 text-[13px] font-medium text-white transition-colors hover:bg-v-accent"
          >
            Go to homepage
          </Link>
          <Link href="/signin" className="text-[13px] font-medium text-v-muted transition-colors hover:text-v-fg">
            Sign in
          </Link>
        </div>
      </div>
    </main>
  );
}
