import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Loading, ErrorNotice } from "./Common";
import { Field } from "./Till";
import { api, code } from "./api";
import { type Desk, useSaleRead, scopeOf, useMoney, cents } from "./salesApi";

import Intelligence from "./Intelligence";

type Period = { days: number; end?: string; currency: string };
const columns = [
  "gross",
  "refunds",
  "net",
  "average",
  "tickets",
  "identified",
  "buyers",
  "repeat",
  "retained",
  "previous_buyers",
  "issued",
  "spent",
  "redeemed",
  "outstanding",
  "entries",
] as const;
type Day = {
  day: string;
  gross: number;
  refunds: number;
  tickets: number;
  identified: number;
};
type Report = Record<(typeof columns)[number], number | null> & { days: Day[] };
type Rank = {
  name: string;
  spend: number;
  tickets: number;
  average: number;
  days_active: number;
  age: number | null;
  balance: number;
  distance: number | null;
};
export default function Reports({
  initial,
  ...desk
}: Desk & { initial?: Period }) {
  const { session } = desk;
  const { t } = useTranslation();
  const [period, update] = useState<Period>({
    days: initial?.days ?? 30,
    end: initial?.end,
    currency: initial?.currency ?? session.organization.currency,
  });
  return (
    <>
      <form
        className="panel grid items-end gap-3 sm:grid-cols-4 print:hidden"
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          update({
            days: Number(f.get("days")),
            currency: String(f.get("currency")),
            end: String(f.get("end") || "") || undefined,
          });
        }}
      >
        <Field
          name="days"
          title="window"
          type="number"
          min={1}
          max={366}
          defaultValue={period.days}
        />
        <Field
          name="end"
          title="until"
          defaultValue={period.end}
          type="date"
          required={false}
        />
        <label>
          {t("currency")}
          <select name="currency" defaultValue={period.currency}>
            {["UYU", "USD", "ARS", "BRL", "EUR"].map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <Button variant="select">{t("pos.filter")}</Button>
      </form>
      <Intelligence desk={desk} period={period} key={JSON.stringify(period)} />
      <Overview
        desk={desk}
        period={period}
        key={"report" + JSON.stringify(period)}
      />
      {session.customers && (
        <Ranking
          desk={desk}
          period={period}
          key={"rank" + JSON.stringify(period)}
        />
      )}
    </>
  );
}
function Overview({ desk, period }: { desk: Desk; period: Period }) {
  const { session, branch_id } = desk;
  const { t, i18n } = useTranslation();
  const money = useMoney(session);
  const q = useSaleRead<Report>(scopeOf(desk), { action: "report", ...period });
  const [error, fail] = useState("");
  const [busy, pending] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function download() {
    const controller = new AbortController();
    active.current = controller;
    pending(true);
    fail("");
    try {
      const data = await api<Report>("sales/read", {
        method: "POST",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf,
        },
        body: JSON.stringify({ action: "export", branch_id, ...period }),
      });
      if (controller.signal.aborted) return;
      const csv = [
        "day,currency,gross_minor,refunds_minor,tickets,identified",
        ...data.days.map((d) =>
          [
            d.day,
            period.currency,
            d.gross,
            d.refunds,
            d.tickets,
            d.identified,
          ].join(","),
        ),
      ].join("\r\n");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
      link.download = "sales.csv";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (e) {
      fail(code(e));
    } finally {
      pending(false);
    }
  }
  if (!q.data) return <Loading {...q} />;
  const d = q.data;
  const ratio = (n: number | null, b: number | null) =>
    n != null && b
      ? Intl.NumberFormat(i18n.language, {
          style: "percent",
          maximumFractionDigits: 1,
        }).format(n / b)
      : t("unknown");
  return (
    <section className="space-y-4">
      <p>
        {t("pos.coverage")} · {period.days} {t("pos.days")} · {period.currency}{" "}
        · {period.end ?? t("pos.today")}
      </p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {columns.map((k) => {
          const n = d[k];
          return (
            <div key={k} className="panel grid gap-2">
              <span>{t("pos." + k)}</span>
              <strong className="break-words text-xl tabular-nums">
                {n == null
                  ? t("unknown")
                  : ["gross", "refunds", "net", "average"].includes(k)
                    ? money(n, period.currency)
                    : n}
              </strong>
            </div>
          );
        })}
      </div>
      <dl className="panel grid grid-cols-2 gap-2">
        {Object.entries({
          recurrence: ratio(d.repeat, d.buyers),
          retention: ratio(d.retained, d.previous_buyers),
          redemption: ratio(d.redeemed, d.issued),
          participation: ratio(d.identified, d.tickets),
          conversion: ratio(d.tickets, d.entries),
        }).map(([key, value]) => (
          <div key={key}>
            <dt>{t("pos." + key)}</dt>
            <dd className="text-xl">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="flex flex-wrap gap-3">
        <Button onClick={q.refresh}>{t("refresh")}</Button>
        <Button onClick={() => window.print()}>{t("pos.print")}</Button>
        {session.role === "owner" && (
          <Button disabled={busy} onClick={download}>
            {t("pos.export")}
          </Button>
        )}
      </div>
      <ErrorNotice error={error} />
      <div
        className="max-h-96 overflow-auto print:max-h-none"
        tabIndex={0}
        aria-label={t("pos.report")}
      >
        <table className="w-full text-left tabular-nums">
          <thead>
            <tr>
              {["day", "gross", "refunds", "tickets", "identified"].map((k) => (
                <th key={k} className="p-2">
                  {t("pos." + k)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {d.days.map((day) => (
              <tr key={day.day} className="border-b">
                <td className="whitespace-nowrap p-2">{day.day}</td>
                <td>{money(day.gross, period.currency)}</td>
                <td>{money(day.refunds, period.currency)}</td>
                <td>{day.tickets}</td>
                <td>{day.identified}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!d.days.length && <p>{t("empty")}</p>}
    </section>
  );
}
function Ranking({ desk, period }: { desk: Desk; period: Period }) {
  const { t } = useTranslation();
  const money = useMoney(desk.session);
  const [filterError, setFilterError] = useState("");
  const [filters, set] = useState({
    sort: "spend",
    min_spend: 0,
    min_visits: 0,
    min_age: 0,
  });
  const [offset, page] = useState(0);
  const q = useSaleRead<{ items: Rank[]; next: number | null }>(scopeOf(desk), {
    action: "ranking",
    ...period,
    ...filters,
    offset,
  });
  return (
    <section className="panel space-y-4 print:hidden">
      <h2 className="text-lg font-semibold">{t("pos.ranking")}</h2>
      <ErrorNotice error={filterError} />
      <form
        className="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4"
        onSubmit={(e) => {
          e.preventDefault();
          setFilterError("");
          const f = new FormData(e.currentTarget);
          let minSpend: number;
          try {
            minSpend = cents(String(f.get("min_spend")));
          } catch {
            setFilterError("invalid_input");
            return;
          }
          page(0);
          set({
            sort: String(f.get("sort")),
            min_spend: minSpend,
            min_visits: Number(f.get("min_visits")),
            min_age: Number(f.get("min_age")),
          });
        }}
      >
        <label>
          {t("pos.sort")}
          <select name="sort">
            {[
              "spend",
              "frequency",
              "average",
              "recent",
              "new",
              "inactive",
              "repeat",
              "near",
              "tickets",
            ].map((k) => (
              <option key={k} value={k}>
                {t("pos." + (k === "frequency" ? "days_active" : k))}
              </option>
            ))}
          </select>
        </label>
        <Field name="min_spend" decimal defaultValue={0} />
        <Field name="min_visits" type="number" min={0} defaultValue={0} />
        <Field name="min_age" type="number" min={0} defaultValue={0} />
        <Button>{t("pos.filter")}</Button>
      </form>
      {!q.data ? (
        <Loading {...q} />
      ) : (
        <>
          {!q.data.items.length && <p>{t("empty")}</p>}
          {q.data.items.map((r, i) => (
            <div className="grid gap-2 border-t pt-3 sm:grid-cols-4" key={i}>
              <strong className="break-all">
                {i + 1 + offset} · {r.name}
              </strong>
              {(
                [
                  "spend",
                  "average",
                  "tickets",
                  "days_active",
                  "age",
                  "balance",
                  "distance",
                ] as const
              ).map((k) => (
                <p key={k}>
                  {t("pos." + k)} ·{" "}
                  {r[k] == null
                    ? t("unknown")
                    : ["spend", "average"].includes(k)
                      ? money(r[k], period.currency)
                      : r[k]}
                </p>
              ))}
            </div>
          ))}
          <Button disabled={!offset} onClick={() => page(0)}>
            {t("first")}
          </Button>
          <Button
            disabled={!q.data.next}
            onClick={() => page(q.data?.next ?? 0)}
          >
            {t("next")}
          </Button>
        </>
      )}
    </section>
  );
}
