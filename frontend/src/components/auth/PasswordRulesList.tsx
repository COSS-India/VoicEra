import { Check, X } from "lucide-react";
import { PASSWORD_RULES } from "@/lib/password-rules";

/** The password rules, each ticked once the typed password meets it. With
 * ``showErrors`` (after the field is left or the form is submitted), rules
 * still unmet turn red. */
export function PasswordRulesList({
  password,
  showErrors = false,
  id,
}: {
  password: string;
  showErrors?: boolean;
  id?: string;
}) {
  return (
    <ul id={id} className="flex flex-wrap gap-x-4 gap-y-1.5" aria-live="polite">
      {PASSWORD_RULES.map((rule) => {
        const met = rule.test(password);
        const failed = !met && showErrors;
        return (
          <li
            key={rule.id}
            className={`flex items-center gap-1 text-[12px] font-medium transition-colors ${
              met ? "text-v-accent" : failed ? "text-v-danger" : "text-v-muted"
            }`}
          >
            {met ? (
              <Check className="size-3.5 shrink-0" strokeWidth={2.5} aria-hidden />
            ) : failed ? (
              <X className="size-3.5 shrink-0" strokeWidth={2.5} aria-hidden />
            ) : (
              <span className="inline-block size-3.5 shrink-0 rounded-full border border-v-line-strong" aria-hidden />
            )}
            {rule.label}
            <span className="sr-only">{met ? " (met)" : failed ? " (not met)" : " (not met yet)"}</span>
          </li>
        );
      })}
    </ul>
  );
}
