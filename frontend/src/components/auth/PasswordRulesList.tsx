import { Check } from "lucide-react";
import { PASSWORD_RULES } from "@/lib/password-rules";

/** The password rules, each ticked once the typed password meets it. */
export function PasswordRulesList({ password }: { password: string }) {
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1.5" aria-live="polite">
      {PASSWORD_RULES.map((rule) => {
        const met = rule.test(password);
        return (
          <li
            key={rule.id}
            className={`flex items-center gap-1 text-[12px] font-medium transition-colors ${
              met ? "text-v-accent" : "text-v-muted"
            }`}
          >
            {met ? (
              <Check className="size-3.5 shrink-0" strokeWidth={2.5} aria-hidden />
            ) : (
              <span className="inline-block size-3.5 shrink-0 rounded-full border border-v-line-strong" aria-hidden />
            )}
            {rule.label}
            <span className="sr-only">{met ? " (met)" : " (not met yet)"}</span>
          </li>
        );
      })}
    </ul>
  );
}
