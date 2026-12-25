import { useState } from "react";
import { useTranslation } from "react-i18next";

/** The part of an identifier that a person can read and compare. */
export function shortId(id: string): string {
  return id.slice(0, 8);
}

/** Show a short identifier and copy the full one, or reveal it if copying fails. */
export function ShortId({ id }: { id: string }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"idle" | "copied" | "shown">("idle");
  return (
    <button
      type="button"
      title={id}
      aria-label={t("shortId.copy", { id: shortId(id) })}
      className="rounded font-mono underline decoration-dotted underline-offset-4 [overflow-wrap:anywhere]"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(id);
          setState("copied");
          setTimeout(() => setState("idle"), 2000);
        } catch {
          setState("shown");
        }
      }}
    >
      {state === "shown" ? id : shortId(id)}
      {state === "copied" && <span role="status"> · {t("copied")}</span>}
    </button>
  );
}
