import { Tools } from "./Tools";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@ui/table";
import { type Session, type Named, type Page, useRead } from "./api";
import { Loading, Pager, useCursor } from "./Common";

const fields = [
  "entries",
  "exits",
  "visits",
  "visit_seconds",
  "samples",
  "dwell_seconds",
  "ambiguous",
  "incomplete",
  "late",
  "gaps",
] as const;
type Metrics = Record<(typeof fields)[number], number | null>;
export interface Access {
  access_id: string;
  name: string;
  camera: string;
  outside: string;
  inside: string;
  version: number;
  enabled: number;
  calibration: number;
  compatible: number;
}
export interface Report {
  device: string;
  start: string;
  end: string;
  previous_start: string;
  timezone: string;
  business_hour: number;
  freshness: number | null;
  occupancy: number | null;
  anchor_version: number;
  anchor: number | null;
  selected_access: string | null;
  accesses: Access[];
  cameras: string[];
  export: boolean;
  degraded: boolean;
  live: boolean;
  more_accesses: boolean;
  state: string;
  evidence_slots: number;
  summary: Metrics | null;
  previous: Metrics | null;
  items: (Metrics & { period: string })[];
  total: number;
  heat: Record<string, number>;
  access_rates: Record<
    string,
    {
      minutes: number;
      entriesPerHour: number;
      dwell: number | null;
      previousRate?: number;
      previousDwell?: number | null;
      rateDelta?: number;
      dwellDelta?: number | null;
      hypothesis?: "checkCongestion" | "checkUse" | null;
    }
  >;
}
export function Insights({ session }: { session: Session }) {
  const { t } = useTranslation();
  const pages = useCursor();
  const list = useRead<Page<Named>>("installations" + pages.query);
  const [id, select] = useState("");
  if (!list.data) return <Loading error={list.error} refresh={list.refresh} />;
  const device = list.data.items.find((d) => d.id === id) ?? list.data.items[0];
  return (
    <section className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3 print:hidden">
        <label className="grow">
          {t("installations")}
          <select
            value={device?.id ?? ""}
            onChange={(e) => select(e.target.value)}
          >
            {list.data.items.map((d) => (
              <option key={d.id} value={d.id}>
                {d.branch_name} · {d.name}
              </option>
            ))}
          </select>
        </label>
        <Pager
          pages={pages}
          next={list.data.next_cursor}
          refresh={list.refresh}
        />
      </div>
      {device ? (
        <Dashboard key={device.id} id={device.id} session={session} />
      ) : (
        <p>{t("flow.noDevice")}</p>
      )}
    </section>
  );
}
function Dashboard({ session, id }: { session: Session; id: string }) {
  const { t, i18n } = useTranslation();
  const [filters, set] = useState({
    end: "",
    days: "7",
    period: "day",
    access_id: "",
    calibration: "false",
    access_offset: "0",
    offset: "0",
  });
  const { end, days, period, access_id, calibration, offset } = filters;
  const query = new URLSearchParams({
    installation_id: id,
    access_offset: filters.access_offset,
    days,
    period,
    calibration,
    offset,
    ...(end ? { end } : {}),
    ...(access_id ? { access_id } : {}),
  }).toString();
  const { data, error, refresh } = useRead<Report>("insights?" + query, 5000);
  const change = (field: string, value: string) =>
    set({ ...filters, offset: "0", [field]: value });
  const format = (v: number | null) =>
    v === null ? t("flow.unknown") : v.toLocaleString(i18n.language);
  const stamp = (v: number | null) =>
    v
      ? new Date(v * 1000).toLocaleString(i18n.language, {
          timeZone: data?.timezone,
        })
      : t("flow.unknown");
  return (
    <>
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5 print:hidden">
        <label>
          {t("flow.end")}
          <Input
            type="date"
            value={end}
            onChange={(e) => change("end", e.target.value)}
          />
        </label>
        <label>
          {t("flow.days")}
          <select value={days} onChange={(e) => change("days", e.target.value)}>
            {[1, 7, 28, 90, 365].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <label>
          {t("flow.period")}
          <select
            value={period}
            onChange={(e) => change("period", e.target.value)}
          >
            {["hour", "day", "week", "month"].map((p) => (
              <option key={p} value={p}>
                {t("flow." + p)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t("flow.access")}
          <select
            value={access_id}
            onChange={(e) => change("access_id", e.target.value)}
          >
            <option value="">{t("flow.all")}</option>
            {access_id &&
              !data?.accesses.some((a) => a.access_id === access_id) && (
                <option value={access_id}>
                  {data?.selected_access ?? t("flow.unknown")}
                </option>
              )}
            {data?.accesses.map((a) => (
              <option key={a.access_id} value={a.access_id}>
                {a.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t("flow.mode")}
          <select
            value={calibration}
            onChange={(e) => change("calibration", e.target.value)}
          >
            <option value="false">{t("flow.normal")}</option>
            <option value="true">{t("flow.calibration")}</option>
          </select>
        </label>
      </div>
      {!data ? (
        <Loading error={error} refresh={refresh} />
      ) : (
        <>
          {(data.more_accesses || Number(filters.access_offset) > 0) && (
            <div className="flex items-center gap-2 print:hidden">
              {t("flow.access")}
              {[-100, 100].map((step) => (
                <Button
                  key={step}
                  disabled={
                    step < 0
                      ? !Number(filters.access_offset)
                      : !data.more_accesses
                  }
                  onClick={() =>
                    set({
                      ...filters,
                      offset: "0",
                      access_id: "",
                      access_offset: String(
                        Number(filters.access_offset) + step,
                      ),
                    })
                  }
                >
                  {t(step < 0 ? "previous" : "next")}
                </Button>
              ))}
            </div>
          )}
          <div className="panel space-y-2">
            <h2 className="text-lg font-semibold">
              {data.device} ·{" "}
              {access_id
                ? (data.selected_access ?? t("flow.unknown"))
                : t("flow.all")}{" "}
              · {t(calibration === "true" ? "flow.calibration" : "flow.normal")}
            </h2>
            <p>
              {data.start} – {data.end} · {data.timezone} · {t("flow.opens")}{" "}
              {data.business_hour}:00
            </p>
            <p role="status" className="font-medium">
              {t(data.degraded ? "flow.degraded" : "flow.partial")} ·{" "}
              {t("flow.slots")} {data.evidence_slots}
            </p>
            <p>
              {t("flow.last")} {stamp(data.freshness)}
            </p>
            {calibration === "false" && (
              <p>
                {t("flow.occupancy")} <strong>{format(data.occupancy)}</strong>{" "}
                · {t("flow.verified")} {stamp(data.anchor)}
              </p>
            )}
          </div>
          <p>{t("flow.spatialMissing")}</p>
          {data.summary ? (
            <>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                {(["entries", "exits", "visits", "dwell_seconds"] as const).map(
                  (k) => (
                    <div className="panel" key={k}>
                      <h3>{t("flow." + k)}</h3>
                      <strong className="block py-2 text-2xl">
                        {format(data.summary![k])}
                      </strong>
                      {data.previous && (
                        <p>
                          {t("flow.previous")} {format(data.previous[k])}
                        </p>
                      )}
                    </div>
                  ),
                )}
              </div>
              <p>
                {data.previous
                  ? t("flow.matched") + " " + data.previous_start
                  : t("flow.unmatched")}
              </p>
              {calibration === "true" && (
                <Calibration key={query} metrics={data.summary} />
              )}
              <Heat heat={data.heat} />
              {access_id && calibration !== "true" && (
                <AccessRates rates={data.access_rates} format={format} />
              )}
              <div className="panel min-w-0">
                <Table>
                  <caption className="mb-3 text-left font-semibold">
                    {t("flow.report")}
                  </caption>
                  <TableHeader>
                    <TableRow>
                      {["period", ...fields].map((k) => (
                        <TableHead scope="col" key={k}>
                          {t("flow." + k)}
                        </TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.items.map((row) => (
                      <TableRow key={row.period}>
                        <th scope="row">{row.period}</th>
                        {fields.map((k) => (
                          <TableCell key={k}>{format(row[k])}</TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
                <div className="mt-3 flex items-center justify-end gap-2">
                  <Button
                    disabled={!Number(offset)}
                    onClick={() =>
                      change("offset", String(Number(offset) - 50))
                    }
                  >
                    {t("previous")}
                  </Button>
                  {Number(offset) + 1}–{Number(offset) + data.items.length} /{" "}
                  {data.total}
                  <Button
                    disabled={Number(offset) + 50 >= data.total}
                    onClick={() =>
                      change("offset", String(Number(offset) + 50))
                    }
                  >
                    {t("next")}
                  </Button>
                </div>
              </div>
            </>
          ) : (
            <p role="status">{t("flow.empty")}</p>
          )}
          <Tools
            session={session}
            id={id}
            data={data}
            query={query}
            refresh={refresh}
          />
        </>
      )}
    </>
  );
}
function Calibration({ metrics }: { metrics: Metrics }) {
  const { t } = useTranslation();
  const [reference, change] = useState({ entries: "", exits: "" });
  return (
    <fieldset className="panel grid gap-4 sm:grid-cols-2">
      <legend>{t("flow.reference")}</legend>
      {(["entries", "exits"] as const).map((k) => {
        const count = metrics[k];
        const observed = reference[k];
        return (
          <label key={k}>
            {t("flow." + k)}
            <Input
              type="number"
              min={0}
              step={1}
              value={observed}
              onChange={(e) => change({ ...reference, [k]: e.target.value })}
            />
            <output>
              {t("flow.difference")}{" "}
              {observed !== "" &&
              Number.isSafeInteger(Number(observed)) &&
              Number(observed) >= 0 &&
              count !== null
                ? count - Number(observed)
                : t("flow.unknown")}
            </output>
          </label>
        );
      })}
    </fieldset>
  );
}
const rateFields = [
  "minutes",
  "rate",
  "priorRate",
  "dwell_seconds",
  "priorDwell",
  "rateDelta",
  "dwellDelta",
  "trial",
] as const;

function AccessRates({
  rates,
  format,
}: {
  rates: Report["access_rates"];
  format: (value: number | null) => string;
}) {
  const { t, i18n } = useTranslation();
  const rows = Object.entries(rates).map(([key, cell]) => {
    const [day, hour] = key.split("-").map(Number);
    const label = new Date(2024, 0, day + 1, hour).toLocaleString(
      i18n.language,
      {
        weekday: "short",
        hour: "numeric",
      },
    );
    const values = {
      minutes: cell.minutes,
      rate: (
        <span className="inline-flex flex-col gap-1 tabular-nums">
          {format(cell.entriesPerHour)}
          <span
            aria-hidden="true"
            className="h-2 w-20 overflow-hidden rounded bg-muted"
          >
            <span
              className="block h-full bg-selected"
              style={{
                width: Math.min(100, (cell.entriesPerHour * 100) / 60) + "%",
              }}
            />
          </span>
        </span>
      ),
      priorRate: format(cell.previousRate ?? null),
      dwell_seconds: format(cell.dwell),
      priorDwell: format(cell.previousDwell ?? null),
      rateDelta: format(cell.rateDelta ?? null),
      dwellDelta: format(cell.dwellDelta ?? null),
      trial: cell.hypothesis ? t("flow." + cell.hypothesis) : t("flow.unknown"),
    };
    return { key, label, values };
  });
  return (
    <section aria-label={t("flow.rate")} className="panel min-w-0 space-y-3">
      <h3 className="font-semibold">{t("flow.rate")}</h3>
      <p>{t("flow.rateNote")}</p>
      {!rows.length ? (
        <p>{t("flow.unknown")}</p>
      ) : (
        <>
          <div className="grid gap-4 md:grid-cols-2 xl:hidden">
            {rows.map(({ key, label, values }) => (
              <div key={key} className="border-t pt-3">
                <h4 className="mb-2 font-semibold">{label}</h4>
                <dl className="space-y-2">
                  {rateFields.map((field) => (
                    <div
                      key={field}
                      className="grid grid-cols-[minmax(0,1fr)_minmax(0,0.75fr)] gap-2"
                    >
                      <dt>{t("flow." + field)}</dt>
                      <dd className="text-right font-medium [overflow-wrap:anywhere]">
                        {values[field]}
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
          <div tabIndex={0} className="hidden overflow-x-auto xl:block">
            <table className="w-full text-left">
              <caption className="sr-only">{t("flow.rate")}</caption>
              <thead>
                <tr>
                  {["day", ...rateFields].map((field) => (
                    <th className="p-2" key={field} scope="col">
                      {t("flow." + field)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(({ key, label, values }) => (
                  <tr key={key} className="border-t">
                    <th scope="row" className="p-2">
                      {label}
                    </th>
                    {rateFields.map((field) => (
                      <td className="p-2" key={field}>
                        {values[field]}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

function Heat({ heat }: { heat: Record<string, number> }) {
  const { t, i18n } = useTranslation();

  const [compact, setCompact] = useState(true);
  const hours = Array.from({ length: 24 }, (_, h) => h);
  const days = hours.slice(0, 7).map((d) =>
    new Date(2024, 0, 1 + d).toLocaleDateString(i18n.language, {
      weekday: "short",
    }),
  );
  const rows = days.flatMap((day, d) =>
    hours.flatMap((hour) => {
      const entries = heat[d + "-" + hour];
      return entries === undefined ? [] : [{ day, hour, entries }];
    }),
  );
  return (
    <div className="panel space-y-3" role="region" aria-label={t("flow.heat")}>
      <h3 className="font-semibold">{t("flow.heat")}</h3>
      {rows.length > 0 && (
        <Button onClick={() => setCompact(!compact)}>
          {t(compact ? "flow.showGrid" : "flow.showList")}
        </Button>
      )}
      {compact && rows.length > 0 ? (
        <div className="max-h-72 overflow-auto" tabIndex={0}>
          <table className="w-full text-left">
            <caption className="text-left">{t("flow.recordedOnly")}</caption>
            <thead className="sticky top-0 bg-background_alt">
              <tr>
                <th scope="col">{t("flow.day")}</th>
                <th scope="col">{t("flow.localHour")}</th>
                <th scope="col">{t("flow.entries")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ day, hour, entries }) => (
                <tr key={day + hour} className="border-t">
                  <th scope="row">{day}</th>
                  <td>{hour}:00</td>
                  <td>{entries}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <>
          <p>{t("flow.scale")}</p>
          <div className="overflow-x-auto" tabIndex={0}>
            <table
              className="w-full text-center text-xs"
              aria-label={t("flow.heat")}
            >
              <thead>
                <tr>
                  <th scope="col">{t("flow.day")}</th>
                  {hours.map((h) => (
                    <th key={h} scope="col">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {days.map((day, d) => (
                  <tr key={d}>
                    <th
                      scope="row"
                      className="sticky left-0 z-10 bg-background_alt"
                    >
                      {day}
                    </th>
                    {hours.map((h) => {
                      const n = heat[d + "-" + h];
                      return (
                        <td key={h} className="relative min-w-8 p-2">
                          <span
                            aria-hidden
                            className="absolute inset-0.5 rounded bg-selected"
                            style={{
                              opacity: n ? 0.1 + 0.22 * Math.min(n / 60, 1) : 0,
                            }}
                          />
                          <span className="relative">
                            {n ?? (
                              <>
                                <span aria-hidden>·</span>
                                <span className="sr-only">
                                  {t("flow.unknown")}
                                </span>
                              </>
                            )}
                          </span>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
