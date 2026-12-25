import { baseUrl } from "@/api/baseUrl";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import ReviewLab from "./ReviewLab";
import axios from "axios";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

type Evidence = Record<string, string | boolean | number | null>;
type Report = {
  revision: string;
  dataRevision: string;
  night: boolean;
  start: number | null;
  end: number | null;
  cutoff: number;
  timezone: string;
  cameras: string[];
  zone: string;
  status: string;
  sensorStatus?: string;
  selector: string;
  kind: string;
  limited: boolean;
  rows: Evidence[];
  coverage: Evidence[];
};
type Thread = { id: string; title: string; turns: Report[]; expires: number };
function newThreadId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(
    "",
  );
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
const fresh = (): Thread => ({
  id: newThreadId(),
  title: "",
  turns: [],
  expires: Date.now() + 900000,
});

export default function SecurityChat({ back }: { back?: () => void }) {
  const { t, i18n } = useTranslation(["views/securityChat"]);
  const [threads, setThreads] = useState<Thread[]>(() => [fresh()]);
  const [current, ...others] = threads;
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const [views, setViews] = useState<string[]>([]);
  const [sensors, setSensors] = useState(false);
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  const revision = useRef("");
  // An outstanding check must never reauthorize a discarded session.
  const sessionGeneration = useRef(0);
  const selection = useRef(0);
  const input = useRef<HTMLInputElement>(null);
  const invalidateChecks = useCallback(() => {
    sessionGeneration.current++;
    selection.current++;
  }, []);
  const clear = useCallback(() => {
    invalidateChecks();
    active.current?.abort();
    active.current = null;
    revision.current = "";
    setThreads([fresh()]);
    setDraft("");
    setBusy(false);
    setSensors(false);
    setViews([]);
    setError("expired");
  }, [invalidateChecks]);
  const verify = useCallback(async () => {
    const generation = sessionGeneration.current;
    try {
      const { data } = await axios.post<{
        revision: string;
        sensors: boolean;
        learning?: string[];
      }>("chat/security", { revision: revision.current }, { timeout: 4000 });
      if (generation !== sessionGeneration.current) return false;
      if (
        !data.revision ||
        (revision.current && revision.current !== data.revision)
      )
        throw new Error();
      revision.current = data.revision;
      setSensors(data.sensors);
      setViews(data.learning ?? []);
      return true;
    } catch {
      if (generation === sessionGeneration.current) clear();
      return false;
    }
  }, [clear]);
  useEffect(() => {
    void verify();
    return invalidateChecks;
  }, [verify, invalidateChecks]);
  useEffect(() => {
    const refresh = () => {
      if (current.expires <= Date.now()) {
        clear();
        return;
      }
      setThreads((old) =>
        old.filter((thread, i) => i === 0 || thread.expires > Date.now()),
      );
      if (revision.current) void verify();
    };
    const timer = setInterval(refresh, 5000);
    window.addEventListener("focus", refresh);
    window.addEventListener("pagehide", clear);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", refresh);
      window.removeEventListener("pagehide", clear);
      active.current?.abort();
    };
  }, [verify, clear, current.expires]);
  const latest = current.turns.at(-1);
  async function ask(question: string, anchor = "") {
    if (!question.trim() || active.current) return;
    selection.current++;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    try {
      const { data } = await axios.post<Report>(
        "chat/security",
        {
          question,
          anchor,
          night: latest?.night ?? false,
          revision: revision.current,
          conversation: current.id,
          timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        },
        { signal: controller.signal, timeout: 12000 },
      );
      if (controller.signal.aborted || active.current !== controller) return;
      if (
        !data.revision ||
        (revision.current && data.revision !== revision.current)
      ) {
        clear();
        return;
      }
      revision.current = data.revision;
      setThreads((old) => [
        {
          ...old[0],
          turns: [...old[0].turns, data].slice(-4),
          expires: Date.now() + 900000,
        },
        ...old.slice(1).filter((x) => x.expires > Date.now()),
      ]);
      setDraft("");
    } catch (e) {
      if (active.current !== controller) return;
      if (axios.isAxiosError(e) && [401, 403].includes(e.response?.status ?? 0))
        clear();
      else setError(controller.signal.aborted ? "cancelled" : "failed");
    } finally {
      if (active.current === controller) {
        active.current = null;
        setBusy(false);
        requestAnimationFrame(() => {
          const focused = document.activeElement;
          if (
            !focused ||
            focused === document.body ||
            focused === input.current
          )
            input.current?.focus();
        });
      }
    }
  }
  const stamp = (time: number, report: Report) =>
    new Date(time * 1000).toLocaleString(i18n.language, {
      timeZone: report.timezone,
    });
  function value(key: string, v: Evidence[string], report: Report) {
    if (v === null) return t("unknown");
    if (key === "imageState") return t("lab." + v);
    if (typeof v === "boolean") return v ? t("yes") : t("no");
    if (typeof v === "number")
      return [
        "observed",
        "received",
        "updated",
        "lastResumed",
        "lastZoneEvent",
        "sampleTime",
        "areaLastResumed",
        "start",
        "end",
        "split",
      ].includes(key)
        ? stamp(v, report)
        : v.toLocaleString(i18n.language);
    if (
      [
        "availability",
        "quality",
        "verdict",
        "signal",
        "state",
        "mode",
      ].includes(key) &&
      /^[a-z_]+$/.test(v)
    )
      return t("code." + v, { defaultValue: v });
    return v;
  }
  return (
    <section
      className="scrollbar-container flex size-full flex-col gap-3 overflow-auto break-words p-3 text-sm md:px-8"
      aria-label={t("title")}
    >
      <div className="flex flex-wrap items-center gap-2">
        {back && (
          <Button variant="outline" onClick={back}>
            {t("back")}
          </Button>
        )}
        <h1 className="text-lg font-semibold">{t("title")}</h1>
      </div>
      <p>{t("limits")}</p>
      {views.length > 0 && (
        <ReviewLab
          key={views.join(",")}
          cameras={views}
          session={revision.current}
        />
      )}
      <fieldset
        disabled={busy}
        className="flex min-w-0 flex-wrap items-center gap-2"
      >
        <Input
          className="w-44"
          maxLength={40}
          aria-label={t("rename")}
          placeholder={t("rename")}
          value={current.title}
          onChange={(e) => {
            const title = e.target.value;
            setThreads((old) => [{ ...old[0], title }, ...old.slice(1)]);
          }}
        />
        <Button
          onClick={() => {
            selection.current++;
            setThreads((old) => [fresh(), ...old.slice(0, 4)]);
            setDraft("");
            setError("");
          }}
        >
          {t("new")}
        </Button>
        <Button
          variant="outline"
          onClick={() => {
            selection.current++;
            setThreads((old) => [fresh(), ...old.slice(1)]);
            setDraft("");
            setError("");
          }}
        >
          {t("delete")}
        </Button>
        {others.map((thread, i) => (
          <Button
            variant="outline"
            key={thread.id}
            onClick={async () => {
              const request = ++selection.current;
              if (
                (await verify()) &&
                selection.current === request &&
                thread.expires > Date.now()
              ) {
                setThreads([
                  thread,
                  ...threads.filter((x) => x.id !== thread.id),
                ]);
                setDraft("");
                setError("");
              }
            }}
          >
            {thread.title || t("resume", { number: i + 1 })}
          </Button>
        ))}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        {[
          "events",
          "health",
          "alarms",
          "sensors",
          "quality",
          "coverageMatrix",
          ...(views.length ? ["imageHealth", "placement"] : []),
          "storage",
          "patterns",
        ]
          .filter((key) => key !== "sensors" || sensors)
          .map((key) => (
            <Button
              key={key}
              size="sm"
              variant="outline"
              disabled={busy}
              className="h-auto whitespace-normal"
              onClick={() => {
                setDraft(t("ask." + key));
                input.current?.focus();
              }}
            >
              {t("ask." + key)}
            </Button>
          ))}
      </div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void ask(draft);
        }}
      >
        <Input
          ref={input}
          aria-label={t("question")}
          placeholder={t("question")}
          value={draft}
          readOnly={busy}
          maxLength={256}
          onChange={(e) => setDraft(e.target.value)}
        />
        {busy ? (
          <Button
            key="cancel"
            type="button"
            onClick={(e) => {
              e.preventDefault();
              const controller = active.current;
              active.current = null;
              controller?.abort();
              setBusy(false);
              setError("cancelled");
              input.current?.focus();
            }}
          >
            {t("cancel")}
          </Button>
        ) : (
          <Button type="submit" disabled={!draft.trim()}>
            {t("send")}
          </Button>
        )}
      </form>
      <div role="status">
        {busy
          ? t("working")
          : error
            ? t(error)
            : latest
              ? t("result." + latest.status)
              : null}
      </div>
      {error === "failed" && (
        <a className="underline" href={baseUrl + "explore"}>
          {t("open")}
        </a>
      )}
      {current.turns
        .slice()
        .reverse()
        .map((report, i) => (
          <details key={report.cutoff} open={i === 0}>
            <summary className="cursor-pointer font-semibold">
              {t("kind." + report.kind)} · {stamp(report.cutoff, report)} ·{" "}
              {report.timezone} · {report.dataRevision}
            </summary>
            <p>
              {t("selector." + report.selector)} ·{" "}
              {t("result." + report.status)}
            </p>
            {report.start !== null && report.end !== null && (
              <p>
                {stamp(report.start, report)} – {stamp(report.end, report)} ·{" "}
                {report.cameras.join(", ")} {report.zone}
              </p>
            )}
            {report.kind === "similar" && <p>{t("matches")}</p>}
            {report.sensorStatus && <p>{t(report.sensorStatus)}</p>}
            {report.limited && <p>{t("limited")}</p>}
            {report.kind === "coverageMatrix" && <p>{t("matrixNote")}</p>}
            {report.kind === "patterns" && <p>{t("patternNote")}</p>}
            {report.kind === "health" && <p>{t("trendNote")}</p>}
            {report.kind === "placement" && <p>{t("placementNote")}</p>}
            {report.kind === "storage" && <p>{t("storageNote")}</p>}
            {report.kind === "quality" && <p>{t("bias")}</p>}
            {["alarms", "sensors"].includes(report.kind) && (
              <p>
                {t("signals")}{" "}
                {sensors && (
                  <a className="underline" href={baseUrl + "sensors"}>
                    {t("console")}
                  </a>
                )}
              </p>
            )}
            {report.coverage.length > 0 && (
              <h2 className="mt-3 font-semibold">{t("coverage")}</h2>
            )}
            {[...report.coverage, ...report.rows].map((row, index) => (
              <div
                className="my-2 flex flex-wrap items-center gap-3 rounded-lg border p-3"
                key={index}
              >
                {Object.entries(row).map(([key, v]) => (
                  <span
                    className="max-w-full [overflow-wrap:anywhere]"
                    key={key}
                  >
                    <strong>{t("field." + key)}</strong> {value(key, v, report)}
                  </span>
                ))}
                {typeof row.event === "string" && (
                  <>
                    <Button
                      disabled={busy}
                      onClick={async () => {
                        const request = ++selection.current;
                        if ((await verify()) && selection.current === request)
                          window.location.assign(
                            baseUrl +
                              "explore?event_id=" +
                              encodeURIComponent(String(row.event)),
                          );
                      }}
                    >
                      {t("open")}
                    </Button>
                    <Button
                      variant="outline"
                      disabled={busy}
                      onClick={() => void ask(t("similar"), String(row.event))}
                    >
                      {t("similar")}
                    </Button>
                  </>
                )}
              </div>
            ))}
            {report.status === "ok" &&
              !report.rows.length &&
              report.kind !== "health" && <p>{t("empty")}</p>}
          </details>
        ))}
    </section>
  );
}
