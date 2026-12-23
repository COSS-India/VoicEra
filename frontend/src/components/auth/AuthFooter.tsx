import { SITE_LINKS } from "@/lib/site-links";

/** Links shown with the sign-in and sign-up hero (and under the form on narrow screens). */
export const AUTH_LINKS = [SITE_LINKS.docs, SITE_LINKS.github, SITE_LINKS.privacy, SITE_LINKS.terms];

/** The hero's initiative mark and links, shown at the end of the page on
 * narrow screens, where the hero sits above the form. */
export function AuthFooter() {
  return (
    <footer className="flex flex-col gap-4 border-t border-v-line px-6 py-6 sm:px-12 lg:hidden">
      <a
        href="https://ai4inclusion.org/"
        target="_blank"
        rel="noreferrer"
        className="inline-flex w-fit items-center gap-2.5 text-[12px] text-v-muted"
      >
        An initiative of
        {/* eslint-disable-next-line @next/next/no-img-element -- static brand asset */}
        <img src="/ai4i-logo-white.png" alt="AI4Inclusion" className="h-7 w-auto brightness-0 opacity-60" draggable={false} />
      </a>
      <nav aria-label="VoicEra links" className="flex flex-wrap items-center gap-x-5 gap-y-2 text-[13px] text-v-muted">
        {AUTH_LINKS.map((l) => (
          <a key={l.label} href={l.href} target="_blank" rel="noreferrer" className="py-1 hover:text-v-fg">
            {l.label}
          </a>
        ))}
      </nav>
    </footer>
  );
}
