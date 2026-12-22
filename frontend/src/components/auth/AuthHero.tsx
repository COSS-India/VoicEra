import Link from "next/link";
import { Ai4iInitiative, LogoMark } from "@/components/ui/VoicEraMark";
import { AUTH_LINKS } from "@/components/auth/AuthFooter";

/** The three figures worth knowing before signing up (they mirror the
 * server's sandbox defaults, see lib/sandbox-features.ts). */
const FIGURES = [
  { value: "180", unit: "min", label: "of browser calls a day" },
  { value: "60", unit: "min", label: "of phone calls a day" },
  { value: "11", unit: "", label: "Indian languages" },
];

const BARS = [0.35, 0.6, 0.9, 0.55, 1, 0.7, 0.4, 0.8, 0.5, 0.95, 0.6, 0.3, 0.7, 0.45];

/** Left half of sign-in and sign-up, in the sandbox.voicera.world brand blue
 * (ink into VoicEra blue, slowly shifting, with two soft drifting glows).
 * Kept sparse: one line of promise, a sample call, three figures. On narrow
 * screens, where it sits above the form, it shrinks to the logo and heading,
 * and its links move below the form (AuthFooter). */
export function AuthHero() {
  return (
    <div className="relative flex flex-col justify-between gap-6 overflow-hidden bg-[linear-gradient(152deg,#14121a_0%,#1e40af_58%,#3b82f6_100%)] bg-[length:220%_220%] px-6 py-6 text-white animate-v-grad motion-reduce:animate-none sm:px-12 sm:py-11 lg:min-h-[340px] lg:gap-10">
      <span
        aria-hidden="true"
        className="pointer-events-none absolute -right-[160px] -top-[180px] size-[520px] rounded-full bg-[radial-gradient(circle,rgba(96,165,250,.38)_0%,rgba(96,165,250,0)_68%)] animate-v-drift motion-reduce:animate-none"
      />
      <span
        aria-hidden="true"
        className="pointer-events-none absolute -bottom-[240px] -left-[200px] size-[560px] rounded-full bg-[radial-gradient(circle,rgba(20,18,26,.62)_0%,rgba(20,18,26,0)_70%)] animate-v-drift-rev motion-reduce:animate-none"
      />

      <Link href="/" className="relative inline-flex w-fit items-center gap-3 text-white" aria-label="VoicEra home">
        <LogoMark size={36} white />
        <span className="text-[21px] font-semibold tracking-tight">VoicEra</span>
        <span className="rounded-full px-2.5 py-0.5 text-[11.5px] font-medium text-white/80 ring-1 ring-white/30">Sandbox</span>
      </Link>

      <section aria-label="What the free sandbox gives you" className="relative flex max-w-[520px] flex-col gap-10">
        <div className="v-rise-in flex flex-col gap-2 lg:gap-4">
          <h1 className="m-0 text-[26px] font-bold leading-[1.08] tracking-[-.035em] text-balance sm:text-[clamp(32px,3.6vw,54px)] sm:leading-[1.04]">
            Talk to your agent in under a minute.
          </h1>
          <p className="m-0 max-w-[40ch] text-[15px] leading-relaxed text-white/70 sm:text-[16.5px]">
            Describe it in a sentence. Test it in your browser, or let it call your phone.
          </p>
        </div>

        {/* A sample call: what a test looks like, at a glance. */}
        <figure
          className="v-rise-in m-0 hidden max-w-[420px] flex-col gap-4 rounded-[18px] bg-white/[.07] p-5 ring-1 ring-white/15 backdrop-blur-md lg:flex"
          style={{ animationDelay: "0.12s" }}
        >
          <figcaption className="flex items-center justify-between text-[12px] text-white/60">
            <span className="flex items-center gap-2">
              <span className="relative flex size-2">
                <span className="absolute inset-0 rounded-full bg-[#4ade80] animate-v-pulse motion-reduce:animate-none" />
                <span className="relative size-2 rounded-full bg-[#4ade80]" />
              </span>
              Sample test call
            </span>
            <span className="font-mono tabular-nums">00:42</span>
          </figcaption>
          <p className="m-0 self-end rounded-[14px] rounded-br-[4px] bg-white px-3.5 py-2.5 text-[13.5px] leading-snug text-[#14161a]">
            Which hospitals near me accept the Ayushman card?
          </p>
          <div className="flex items-end gap-3">
            <span className="flex h-7 items-center gap-[3px]" aria-hidden="true">
              {BARS.map((h, i) => (
                <span
                  key={i}
                  className="block w-[3px] origin-center rounded-full bg-[#93c5fd] animate-v-bar motion-reduce:animate-none"
                  style={{ height: 28 * h, animationDelay: `${(i % 5) * 0.13}s` }}
                />
              ))}
            </span>
            <p className="m-0 rounded-[14px] rounded-bl-[4px] bg-white/[.12] px-3.5 py-2.5 text-[13.5px] leading-snug">
              I can help with that. Which district are you in?
            </p>
          </div>
        </figure>

        <dl className="v-rise-in m-0 hidden grid-cols-3 gap-6 lg:grid" style={{ animationDelay: "0.24s" }}>
          {FIGURES.map((f) => (
            <div key={f.label} className="flex flex-col gap-1 border-l border-white/20 pl-4">
              <dt className="sr-only">{f.label}</dt>
              <dd className="m-0 flex items-baseline gap-1">
                <span className="text-[30px] font-bold leading-none tracking-[-.03em] tabular-nums">{f.value}</span>
                {f.unit ? <span className="text-[14px] font-medium text-white/70">{f.unit}</span> : null}
              </dd>
              <span aria-hidden="true" className="text-[12.5px] leading-snug text-white/60">
                {f.label}
              </span>
            </div>
          ))}
        </dl>
      </section>

      <div className="relative hidden flex-wrap items-end justify-between gap-5 lg:flex">
        <Ai4iInitiative />
        <nav aria-label="VoicEra links" className="flex flex-wrap items-center gap-5 text-xs font-light">
          {AUTH_LINKS.map((l) => (
            <a key={l.label} href={l.href} target="_blank" rel="noreferrer" className="text-white/75 hover:text-white">
              {l.label}
            </a>
          ))}
        </nav>
      </div>
    </div>
  );
}
