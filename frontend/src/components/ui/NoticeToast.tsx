"use client";

import { useEffect } from "react";
import { Check, Info, TriangleAlert } from "lucide-react";

const ICONS = {
  success: { Icon: Check, className: "text-emerald-400" },
  info: { Icon: Info, className: "text-sky-300" },
  error: { Icon: TriangleAlert, className: "text-amber-300" },
};

/** A one-line message at the bottom right that closes itself after 5 seconds. */
export function NoticeToast({
  tone,
  message,
  onClose,
}: {
  tone: keyof typeof ICONS;
  message: string;
  onClose: () => void;
}) {
  useEffect(() => {
    const timer = setTimeout(onClose, 5000);
    return () => clearTimeout(timer);
  }, [message, onClose]);

  const { Icon, className } = ICONS[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className="animate-v-pop fixed bottom-6 right-6 z-[200] flex max-w-[min(340px,calc(100vw-48px))] items-start gap-3 rounded-v-sm bg-v-fg px-4 py-3.5 text-[13.5px] leading-relaxed text-white shadow-[0_18px_50px_rgba(11,11,12,.24)]"
    >
      <Icon className={`mt-0.5 size-4 shrink-0 ${className}`} strokeWidth={2.25} aria-hidden />
      <span>{message}</span>
    </div>
  );
}
