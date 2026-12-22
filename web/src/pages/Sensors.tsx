import { Button } from "@/components/ui/button";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import { cn } from "@/lib/utils";
import axios from "axios";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import useSWR, { SWRConfig } from "swr";

type Site = {
  id: string;
  site: string;
  role: string;
  mode: "simulation" | "monitor";
};
type Device = {
  states?: string[];
  device: string;
  area: string;
  capability: string;
  availability: string;
  age: number | null;
  state: string | null;
  value: number | null;
  unit: string | null;
  verdict: string | null;
};
type Incident = {
  id: string;
  area: string;
  created: number;
  cause: string;
  state: string;
  assigned: string | null;
  priority: string;
  video: number;
};
type Reading = {
  identity: string;
  area: string;
  received: number;
  device: string;
  capability: string;
  signal: string | null;
  value?: number | null;
  unit?: string;
  incident: string | null;
  verdict: string;
  state: string | null;
};
type Status = {
  frozen: number;
  devices: Device[];
  cases: Incident[];
  timeline: Reading[];
  operators: string[];
  loss: Record<string, number>;
  depth: number;
  lag: number;
};
type Details = {
  readings: Array<{
    device: string;
    capability: string;
    verdict: string;
    observed: number;
    priority: string;
    version: string;
  }>;
  history: {
    seq: number;
    ts: number;
    action: string;
    actor: string;
    detail: string;
  }[];
  jobs: { channel: string; status: string; attempts: number }[];
};
type Evidence = { identity: string; observed: number };
const field = "rounded-md border bg-background px-3 py-2 text-sm max-w-full";
const stamp = (utc: number) => new Date(utc * 1000).toLocaleString();
const options = { refreshInterval: 5000, shouldRetryOnError: false };

export default function Sensors() {
  return (
    <SWRConfig value={{ provider: () => new Map() }}>
      <Console />
    </SWRConfig>
  );
}

function Console() {
  const { t } = useTranslation(["views/sensors"]);
  const { data, error, mutate } = useSWR<Site[]>(
    "sensor-console/sites",
    options,
  );
  const [key, select] = useState("");
  const current = key ? data?.find((s) => s.id === key) : data?.[0];
  if (error || (data && !current))
    return (
      <div role="alert" className="p-6">
        {t("unavailable")}{" "}
        <Button
          onClick={() => {
            select("");
            void mutate();
          }}
        >
          {t("retry")}
        </Button>
      </div>
    );
  if (!data || !current) return <ActivityIndicator />;
  return (
    <main className="h-full overflow-y-auto p-4 pb-28 md:p-8">
      <div className="mx-auto max-w-6xl space-y-5">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold">{t("title")}</h1>
          <select
            aria-label={t("site")}
            className={field}
            value={current.id}
            onChange={(e) => select(e.target.value)}
          >
            {data.map((s) => (
              <option key={s.id} value={s.id}>
                {s.site}
              </option>
            ))}
          </select>
        </header>
        <Station
          key={[current.id, current.role, current.mode].join("/")}
          site={current}
        />
      </div>
    </main>
  );
}

function Station({ site }: { site: Site }) {
  const { t } = useTranslation(["views/sensors"]);
  const label = (code: string | null) =>
    code ? t("codes." + code, { defaultValue: code }) : t("unknown");
  const base = "sensor-console/" + site.id + "/";
  const { data, error, mutate } = useSWR<Status>(base + "status", options);
  const [area, filter] = useState("");
  const [selected, select] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [refs, setRefs] = useState<Evidence[]>();
  const [reason, setReason] = useState("");
  const path = "incidents/" + selected;
  const details = useSWR<Details>(selected ? base + path : null, options);
  const canAct = ["operator", "supervisor"].includes(site.role);
  const simulation = site.mode === "simulation";
  function open(id: string) {
    select(id);
    setRefs(undefined);
    setReason("");
    setFailed(false);
  }
  async function send(route: string, body?: object) {
    setBusy(true);
    setFailed(false);
    try {
      const response = await axios.post(base + route, body);
      if (route === "export") {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(
          new Blob([JSON.stringify(response.data, null, 2)], {
            type: "application/json",
          }),
        );
        a.download = site.mode + "-" + site.id + ".json";
        a.click();
        URL.revokeObjectURL(a.href);
      } else if (route.endsWith("/evidence")) setRefs(response.data);
      await Promise.all([mutate(), details.mutate()]);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }
  if (error)
    return (
      <div role="alert">
        {t("unavailable")}{" "}
        <Button onClick={() => mutate()}>{t("retry")}</Button>
      </div>
    );
  if (!data) return <ActivityIndicator />;
  const zones = [...new Set(data.devices.map((d) => d.area))];
  const matches = (item: { area: string }) => !area || area === item.area;
  const devices = data.devices.filter(matches);
  const cases = data.cases.filter(matches);
  const item = cases.find((i) => i.id === selected);
  const losses = Object.values(data.loss).reduce((a, b) => a + b, 0);
  return (
    <>
      <section
        className={cn(
          "rounded-lg border-l-4 bg-secondary p-4",
          simulation ? "border-amber-500" : "border-blue-500",
        )}
      >
        <h2 className="font-semibold">
          {simulation ? t("simulation") : t("monitor")} · {label(site.role)}
        </h2>
        <p className="text-sm">{t("preview")}</p>
      </section>
      <div className="flex flex-wrap items-center gap-3">
        <select
          className={field}
          aria-label={t("zone")}
          value={area}
          disabled={busy}
          onChange={(e) => {
            filter(e.target.value);
            open("");
          }}
        >
          <option value="">{t("all")}</option>
          {zones.map((z) => (
            <option key={z}>{z}</option>
          ))}
        </select>
        <span className="text-sm">
          {t("queue", { depth: data.depth, lag: Math.round(data.lag) })}
        </span>
        {data.frozen > 0 && (
          <strong role="alert">{t("frozen", { total: data.frozen })}</strong>
        )}
        {losses > 0 && (
          <strong role="alert">{t("loss", { total: losses })}</strong>
        )}
        {["owner", "auditor"].includes(site.role) && (
          <Button disabled={busy} onClick={() => send("export")}>
            {t("export")}
          </Button>
        )}
      </div>
      {failed && <p role="alert">{t("failed")}</p>}
      <div className="grid gap-6 lg:grid-cols-2">
        <section className="min-w-0 space-y-3">
          <h2 className="text-lg font-semibold">{t("devices")}</h2>
          {devices.map((d) => (
            <article
              key={d.device + "/" + d.capability}
              className="space-y-2 break-words rounded-lg border p-4"
            >
              <div className="flex flex-wrap justify-between gap-1">
                <strong>
                  {d.device} · {label(d.capability)}
                </strong>
                <span
                  className={cn(
                    d.availability !== "online" && "font-bold underline",
                  )}
                >
                  {label(d.availability)}
                </span>
              </div>
              <div className="text-sm">
                {d.area} ·{" "}
                {d.value !== null ? d.value + " " + d.unit : label(d.state)} ·{" "}
                {d.age === null
                  ? t("never")
                  : t("age", { seconds: Math.floor(d.age) })}{" "}
                {d.verdict && label(d.verdict)}
              </div>
              {simulation && (canAct || site.role === "installer") && (
                <div className="flex flex-wrap gap-2">
                  {d.states?.map((state) => (
                    <Button
                      size="sm"
                      disabled={busy}
                      key={state}
                      onClick={() =>
                        send("simulate", {
                          device: d.device,
                          capability: d.capability,
                          state,
                        })
                      }
                    >
                      {t("exercise", { state: label(state) })}
                    </Button>
                  ))}
                </div>
              )}
            </article>
          ))}
        </section>
        {site.role !== "installer" && (
          <section className="min-w-0 space-y-3">
            <h2 className="text-lg font-semibold">{t("cases")}</h2>
            {data.cases.length > 200 && <p role="alert">{t("truncated")}</p>}
            {!cases.length && <p>{t("empty")}</p>}
            <div
              className="max-h-80 space-y-3 overflow-y-auto"
              tabIndex={0}
              aria-label={t("cases")}
            >
              {cases.map((i) => (
                <button
                  disabled={busy}
                  key={i.id}
                  aria-pressed={selected === i.id}
                  className={cn(
                    "block w-full break-words rounded-lg border p-4 text-left hover:bg-secondary",
                    selected === i.id && "border-selected bg-secondary",
                  )}
                  onClick={() => open(i.id)}
                >
                  <strong>
                    {label(i.priority)} · {label(i.cause)} · {i.area}
                  </strong>
                  <div className="text-sm">
                    {stamp(i.created)} · {label(i.state)} ·{" "}
                    {i.assigned || t("unassigned")}
                  </div>
                  <span className="text-sm">
                    {i.video ? t("motion") : t("noVideo")}
                  </span>
                </button>
              ))}
            </div>
            {selected && (
              <article className="space-y-3 break-words rounded-lg border p-4">
                <h3 className="font-semibold">
                  {t("history")} · {selected.slice(0, 8)}
                </h3>
                {details.error ? (
                  <p role="alert">{t("unavailable")}</p>
                ) : (
                  details.data && (
                    <>
                      {details.data.readings.map((reading, index) => (
                        <p key={index} className="text-sm">
                          {stamp(reading.observed)} · {reading.device} ·{" "}
                          {label(reading.capability)} ·{" "}
                          {label(reading.priority)} · {label(reading.verdict)} ·{" "}
                          {t("rules", { version: reading.version })}
                        </p>
                      ))}
                      {canAct && item && (
                        <div className="flex flex-wrap gap-2">
                          <select
                            className={field}
                            aria-label={t("assign")}
                            disabled={busy}
                            value={item.assigned ?? ""}
                            onChange={(e) =>
                              send(path, {
                                action: "assign",
                                detail: e.target.value,
                              })
                            }
                          >
                            <option disabled value="">
                              {t("assign")}
                            </option>
                            {data.operators.map((u) => (
                              <option key={u}>{u}</option>
                            ))}
                          </select>
                          {["notified", "escalated"].includes(item.state) && (
                            <Button
                              disabled={busy}
                              variant="select"
                              onClick={() =>
                                send(path, { action: "acknowledged" })
                              }
                            >
                              {t("ack")}
                            </Button>
                          )}
                          {item.state === "notified" && (
                            <Button
                              disabled={busy}
                              onClick={() =>
                                send(path, { action: "escalated" })
                              }
                            >
                              {t("escalate")}
                            </Button>
                          )}
                          <select
                            aria-label={t("reason")}
                            className={field}
                            value={reason}
                            onChange={(e) => setReason(e.target.value)}
                          >
                            <option value="">{t("reason")}</option>
                            {["inspected", "false_alarm", "transferred"].map(
                              (r) => (
                                <option key={r} value={r}>
                                  {label(r)}
                                </option>
                              ),
                            )}
                          </select>
                          <Button
                            disabled={!reason || busy}
                            onClick={() =>
                              send(path, { action: "resolved", detail: reason })
                            }
                          >
                            {t("resolve")}
                          </Button>
                        </div>
                      )}
                      {canAct && (
                        <Button
                          disabled={busy}
                          onClick={() => send(path + "/evidence")}
                        >
                          {t("references")}
                        </Button>
                      )}
                      {refs?.length === 0 && <p>{t("noVideo")}</p>}
                      {refs?.map((r) => (
                        <p key={r.identity}>
                          {stamp(r.observed)} · {r.identity}
                        </p>
                      ))}
                      {details.data.jobs.map((j, index) => (
                        <div key={index} className="text-sm">
                          {label(j.channel)} · {label(j.status)} · {j.attempts}
                        </div>
                      ))}
                      <ol className="divide-y text-sm">
                        {details.data.history.map((h) => {
                          const detail = JSON.parse(h.detail);
                          return (
                            <li key={h.seq} className="py-2">
                              {stamp(h.ts)} · {label(h.action)} · {h.actor}{" "}
                              {detail.target}{" "}
                              {detail.reason && label(detail.reason)}
                            </li>
                          );
                        })}
                      </ol>
                    </>
                  )
                )}
              </article>
            )}
            <h2 className="text-lg font-semibold">{t("timeline")}</h2>
            {data.timeline.filter(matches).map((r) => (
              <div
                className="break-words border-t py-2 text-sm"
                key={r.identity}
              >
                {stamp(r.received)} · {r.device} · {label(r.capability)} ·{" "}
                {r.value != null ? r.value + " " + r.unit : label(r.signal)} ·{" "}
                {label(r.verdict)}{" "}
                {r.incident && (
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() => open(r.incident!)}
                  >
                    {label(r.state)}
                  </Button>
                )}
              </div>
            ))}
          </section>
        )}
      </div>
    </>
  );
}
