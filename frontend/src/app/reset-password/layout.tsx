import type { Metadata } from "next";

// The reset link carries its token in the URL; never send it on as a referrer.
export const metadata: Metadata = { title: "Choose a new password · VoicEra", referrer: "no-referrer" };

export default function ResetPasswordLayout({ children }: { children: React.ReactNode }) {
  return children;
}
