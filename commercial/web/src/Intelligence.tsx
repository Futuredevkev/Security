import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Loading } from "./Common";
import { type Desk, scopeOf, useMoney, useSaleRead } from "./salesApi";

type Totals = {
  start: string;
  end: string;
  observed: number;
  gross: number;
  refunds: number;
  net: number;
  average: number | null;
  tickets: number;
  remaining: number;
  valid: number;
};
type Snapshot = {
  current: Totals;
  previous: Totals;
  currency: string;
  timezone: string;
  organization_id: string;
  branch_id: string;
  version: string;
  digest: string;
  delta: number | null;
  advice: string;
  cohort: null | { buyers: number; previous_buyers: number; retained: number };
};
export default function Intelligence({
  desk,
  period,
}: {
  desk: Desk;
  period: { days: number; currency: string; end?: string };
}) {
  const { t, i18n } = useTranslation();
  const [question, ask] = useState("trend");
  const [draft, show] = useState(false);
  const money = useMoney(desk.session);
  const q = useSaleRead<Snapshot>(scopeOf(desk), {
    action: "brief",
    ...period,
  });
  if (!q.data) return <Loading {...q} />;
  const d = q.data;
  const c = d.cohort;
  const format = (n: number | null) =>
    n === null ? t("unknown") : money(n, d.currency);
  const lost = c ? c.previous_buyers - c.retained : 0;
  return (
    <section className="panel space-y-4">
      <h2 className="text-xl font-semibold">{t("brief.title")}</h2>
      <p>{t("brief.limit")}</p>
      <div className="grid gap-3 md:grid-cols-2">
        {[d.current, d.previous].map((p) => (
          <div key={p.start} className="rounded border p-3">
            <h3 className="font-semibold">
              {p.start} / {p.end}
            </h3>
            <p>
              {t("brief.observed")} · {p.observed} / {period.days}
            </p>
            <dl>
              {(
                [
                  "gross",
                  "refunds",
                  "net",
                  "tickets",
                  "average",
                  "remaining",
                  "valid",
                ] as const
              ).map((k) => (
                <div
                  key={k}
                  className="flex flex-wrap justify-between gap-2 tabular-nums"
                >
                  <dt>
                    {t(
                      (k === "valid" || k === "remaining" ? "brief." : "pos.") +
                        k,
                    )}
                  </dt>
                  <dd>
                    {k === "tickets" || k === "valid" ? p[k] : format(p[k])}
                  </dd>
                </div>
              ))}
            </dl>
          </div>
        ))}
      </div>
      <label>
        {t("brief.ask")}
        <select value={question} onChange={(e) => ask(e.target.value)}>
          {["trend", "ticket", ...(c ? ["returning"] : [])].map((k) => (
            <option value={k} key={k}>
              {t("brief." + k)}
            </option>
          ))}
        </select>
      </label>
      <div role="status" className="space-y-2">
        {question === "trend" ? (
          <>
            <strong>
              {t("brief.change")} · {format(d.delta)}
            </strong>
            <p>{t("brief." + d.advice)}</p>
          </>
        ) : question === "ticket" ? (
          <p>
            {t("brief.formula")} · {format(d.current.remaining)} /{" "}
            {d.current.valid} = {format(d.current.average)}
          </p>
        ) : (
          c && (
            <>
              <p>
                {d.delta === null && t("brief.coverage")} {t("brief.eligible")}{" "}
                · {c.buyers}
              </p>
              <strong>
                {t("pos.retention")} · {c.retained} / {c.previous_buyers} ·{" "}
                {c.previous_buyers && d.delta !== null
                  ? Intl.NumberFormat(i18n.language, {
                      style: "percent",
                      maximumFractionDigits: 1,
                    }).format(c.retained / c.previous_buyers)
                  : t("unknown")}
              </strong>
              <p>
                {t("brief.missing")} · {lost}
              </p>
            </>
          )
        )}
      </div>
      <p className="break-all text-sm">
        {t("brief.source")} · {d.organization_id} / {d.branch_id} · {d.timezone}{" "}
        · {d.currency} · {d.version} · {d.digest}
      </p>
      <div className="flex flex-wrap gap-2 print:hidden">
        <Button
          onClick={() => {
            show(false);
            q.refresh();
          }}
        >
          {t("refresh")}
        </Button>
        {["admin", "owner"].includes(desk.session.role) && c && (
          <Button aria-expanded={draft} onClick={() => show(!draft)}>
            {t("brief.draft")}
          </Button>
        )}
      </div>
      {draft && c && (
        <div className="space-y-2 print:hidden">
          <p>{t("brief.review")}</p>
          <p>
            {t("brief." + (lost && d.delta !== null ? "recover" : "thanks"))}
          </p>
          <label>
            {t("brief.copy")}
            <textarea
              className="w-full"
              maxLength={500}
              key={d.digest}
              spellCheck={false}
              autoComplete="off"
              defaultValue={t(
                "brief." + (lost && d.delta !== null ? "welcome" : "feedback"),
              )}
            />
          </label>
        </div>
      )}
    </section>
  );
}
