"use client";

import Link from "next/link";
import { ArrowRight } from "lucide-react";

/** The builder's top-right corner: one "Sign up" button. Hovering it (or
 * tabbing onto it) shows a small tip, "Sign in to sandbox", for people who
 * already have an account. Touch screens can't hover, so they get a plain
 * "Sign in" link beside the button instead (on the landing page only, where
 * returning visitors arrive and the header has room for it). */
export function SignUpMenu({ showSignIn = true }: { showSignIn?: boolean }) {
  return (
    <div className="group relative flex items-center gap-1">
      {showSignIn ? (
        <Link
          href="/signin"
          className="hidden whitespace-nowrap rounded-v-md px-2.5 py-2 text-[14px] font-semibold text-v-fg transition-colors hover:text-v-accent pointer-coarse:inline-flex"
        >
          Sign in
        </Link>
      ) : null}
      <Link
        href="/signup"
        className="inline-flex items-center whitespace-nowrap rounded-v-md bg-v-fg px-4 py-2 text-[14px] font-semibold text-white transition-colors hover:bg-v-accent focus-visible:bg-v-accent"
      >
        Sign up
      </Link>
      <div className="invisible absolute right-0 top-full z-30 pt-2 pointer-coarse:hidden opacity-0 transition-[opacity,visibility] duration-150 group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100">
        <span aria-hidden="true" className="absolute right-6 top-[3px] size-2.5 rotate-45 border-l border-t border-v-line bg-white" />
        <Link
          href="/signin"
          className="relative inline-flex items-center gap-1.5 whitespace-nowrap rounded-v-md border border-v-line bg-white px-3.5 py-2 text-[13.5px] font-semibold text-v-fg shadow-[0_12px_32px_rgba(11,11,12,.10)] transition-colors hover:text-v-accent"
        >
          Sign in to sandbox
          <ArrowRight className="size-3.5" strokeWidth={2.2} />
        </Link>
      </div>
    </div>
  );
}
