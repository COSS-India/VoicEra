import type { Metadata } from "next";

// An invitation link carries its token in the URL; never send it on as a referrer.
export const metadata: Metadata = { referrer: "no-referrer" };

export default function SignupLayout({ children }: { children: React.ReactNode }) {
  return children;
}
