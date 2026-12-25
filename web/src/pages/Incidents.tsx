import { baseUrl } from "@/api/baseUrl";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { cn } from "@/lib/utils";
import { FrigateConfig } from "@/types/frigateConfig";
import axios from "axios";
import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";
import useSWR from "swr";

type Mode = "disarmed" | "armed_home" | "armed_away";
type ModeStatus = {
  mode: Mode;
  override: { mode: Mode; until: number } | null;
  dry_run: boolean;
  now: number;
  duty: Duty;
};
type Duty = { primary: string[]; backup: string[] };
type Health = {
  failed: string[];
  unlearned?: string[];
  open: number;
  dropped: number;
  undelivered: number;
  unattended: number;
  heartbeat: { sent: number | null; failing: boolean } | null;
};
type Incident = {
  id: string;
  state: string;
  created: number;
  camera: string;
  zone: string;
  category: string;
  severity: string;
  delivery: string;
};
type Detail = Incident & {
  event: string;
  now: number;
  recording: "none" | "pending" | "running" | "sent" | "failed" | "cancelled";
  export: string | null;
  vlm_status?: string;
  verdict?: { summary: string };
  label?: Answer;
  cause?: string | null;
  duty?: Duty;
  history: { seq: number; ts: number; action: string; actor: string }[];
  deliveries: {
    id: string;
    channel: string;
    status: string;
    attempts: number;
    due: number;
  }[];
};
type Answer = "real" | "false_alarm";
type Decision = "confirm_threat" | "false_alarm" | "resolve";
type Action = Decision | "ack" | "silence";

const MODES: Mode[] = ["disarmed", "armed_home", "armed_away"];
// Work that does not tell anyone about the incident
const INTERNAL = ["verify", "evidence"];
const HOURS = [1, 8, 24];
const PAGE = 25;
const WAITING = ["notified", "escalated"];
const PROBLEMS = ["failed", "uncertain", "retrying"];
const CLOSED = ["resolved", "false_alarm"];
const CAUSES = ["authorized", "animal", "light", "object", "noise", "other"];
// Decisions that end or change an incident ask first
const DECISIONS: Action[] = ["confirm_threat", "false_alarm", "resolve"];
const decides = (action: Action): action is Decision =>
  DECISIONS.includes(action);
const LIVE = {
  refreshInterval: 5000,
  shouldRetryOnError: false,
  keepPreviousData: true,
};
const field = "max-w-full rounded-md border bg-background px-3 py-2 text-sm";

function actionsFor(state: string): Action[] {
  if (WAITING.includes(state))
    return ["ack", "confirm_threat", "false_alarm", "resolve", "silence"];
  if (state === "acknowledged")
    return ["confirm_threat", "false_alarm", "resolve", "silence"];
  return state === "confirmed_threat" ? ["resolve"] : [];
}

function useStamp() {
  const { i18n } = useTranslation();
  const { data: config } = useSWR<FrigateConfig>("config", {
    revalidateOnFocus: false,
  });
  // The recorder sends null when no time zone is configured
  const timeZone = config?.ui.timezone ?? undefined;
  return useMemo(() => {
    const format = new Intl.DateTimeFormat(i18n.language, {
      dateStyle: "medium",
      timeStyle: "medium",
      timeZone,
    });
    return (seconds: number) => format.format(seconds * 1000);
  }, [i18n.language, timeZone]);
}

function useLabel() {
  const { t } = useTranslation(["views/incidents"]);
  return (code: string) =>
    t("codes." + code, { defaultValue: code.replaceAll("_", " ") });
}

export default function Incidents() {
  const { t } = useTranslation(["views/incidents"]);
  const isAdmin = useIsAdmin();
  const [params, setParams] = useSearchParams();
  const selected = params.get("id") ?? "";
  const [status, setStatus] = useState<"open" | "closed">("open");
  const [page, setPage] = useState(0);
  const health = useSWR<Health>("security-alerts/health", LIVE);
  const list = useSWR<Incident[]>(
    ["security-alerts/incidents", { status, limit: PAGE, offset: page * PAGE }],
    LIVE,
  );

  useEffect(() => {
    document.title = t("documentTitle");
  }, [t]);

  const select = (id: string) =>
    setParams(id ? { id } : {}, { replace: !!selected });
  const refresh = () => {
    void health.mutate();
    void list.mutate();
  };
  const filter = (next: "open" | "closed") => {
    setStatus(next);
    setPage(0);
  };

  if (!list.data)
    return list.error ? (
      <div role="alert" className="space-y-3 p-6">
        <p>{t("unavailable")}</p>
        <Button onClick={refresh}>{t("retry")}</Button>
      </div>
    ) : (
      <ActivityIndicator />
    );

  return (
    <main className="h-full overflow-y-auto p-4 pb-28 md:p-8">
      <div className="mx-auto max-w-6xl space-y-5">
        <h1 className="text-2xl font-semibold">{t("title")}</h1>
        {(list.error || health.error) && (
          <p role="alert" className="rounded-lg border border-danger p-3">
            {t("offline")}
          </p>
        )}
        <ModePanel />
        {health.data && <Warnings health={health.data} />}
        {isAdmin && <LastDay />}
        <div className="grid items-start gap-6 lg:grid-cols-2">
          <section
            className={cn("min-w-0 space-y-3", selected && "max-lg:hidden")}
          >
            <div className="flex flex-wrap gap-2">
              {(["open", "closed"] as const).map((key) => (
                <Button
                  key={key}
                  size="sm"
                  variant={status === key ? "select" : "default"}
                  aria-pressed={status === key}
                  onClick={() => filter(key)}
                >
                  {t("status." + key)}
                  {key === "open" && health.data
                    ? ` (${health.data.open})`
                    : ""}
                </Button>
              ))}
            </div>
            {!list.data.length && (
              <p className="text-secondary-foreground">
                {t("empty." + status)}
              </p>
            )}
            <ul className="space-y-3">
              {list.data.map((item) => (
                <li key={item.id}>
                  <Row
                    item={item}
                    selected={item.id === selected}
                    onSelect={() => select(item.id)}
                  />
                </li>
              ))}
            </ul>
            {(page > 0 || list.data.length === PAGE) && (
              <div className="flex gap-2">
                <Button
                  size="sm"
                  disabled={!page}
                  onClick={() => setPage(page - 1)}
                >
                  {t("newer")}
                </Button>
                <Button
                  size="sm"
                  disabled={list.data.length < PAGE}
                  onClick={() => setPage(page + 1)}
                >
                  {t("older")}
                </Button>
              </div>
            )}
          </section>
          {selected && (
            <Case
              key={selected}
              id={selected}
              onClose={() => select("")}
              onChange={refresh}
            />
          )}
        </div>
      </div>
    </main>
  );
}

function DutyLine({ duty }: { duty: Duty }) {
  const { t } = useTranslation(["views/incidents"]);
  if (!duty.primary.length) return null;
  return (
    <p className="text-sm">
      {t("duty.primary", { names: duty.primary.join(", ") })}
      {duty.backup.length > 0 &&
        ` · ${t("duty.backup", { names: duty.backup.join(", ") })}`}
    </p>
  );
}

function ModePanel() {
  const { t } = useTranslation(["views/incidents"]);
  const isAdmin = useIsAdmin();
  const label = useLabel();
  const stamp = useStamp();
  const { data, mutate } = useSWR<ModeStatus>("security-alerts/mode", LIVE);
  const [mode, setMode] = useState<Mode>("armed_away");
  const [hours, setHours] = useState(8);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function change(request: () => Promise<{ data: ModeStatus }>) {
    setBusy(true);
    setFailed(false);
    try {
      await mutate((await request()).data, { revalidate: false });
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  if (!data) return null;
  return (
    <section
      aria-labelledby="security-mode"
      className="space-y-3 rounded-lg bg-secondary p-4"
    >
      <div>
        <h2 id="security-mode" className="font-semibold">
          {t("mode.current", { mode: label(data.mode) })}
        </h2>
        <p className="text-sm">
          {data.override
            ? t("mode.until", { time: stamp(data.override.until) })
            : t("mode.schedule")}
        </p>
        <DutyLine duty={data.duty} />
        {data.dry_run && (
          <p className="mt-2 text-sm font-semibold">{t("dryRun")}</p>
        )}
      </div>
      {isAdmin && (
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label={t("mode.select")}
            className={field}
            value={mode}
            disabled={busy}
            onChange={(e) => setMode(e.target.value as Mode)}
          >
            {MODES.map((key) => (
              <option key={key} value={key}>
                {label(key)}
              </option>
            ))}
          </select>
          <select
            aria-label={t("mode.duration")}
            className={field}
            value={hours}
            disabled={busy}
            onChange={(e) => setHours(Number(e.target.value))}
          >
            {HOURS.map((count) => (
              <option key={count} value={count}>
                {t("mode.hours", { count })}
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="select"
            disabled={busy}
            onClick={() =>
              change(() =>
                axios.post("security-alerts/mode", {
                  mode,
                  ttl_seconds: hours * 3600,
                }),
              )
            }
          >
            {t("mode.apply")}
          </Button>
          {data.override && (
            <Button
              size="sm"
              disabled={busy}
              onClick={() => change(() => axios.delete("security-alerts/mode"))}
            >
              {t("mode.clear")}
            </Button>
          )}
        </div>
      )}
      {failed && <p role="alert">{t("failed")}</p>}
    </section>
  );
}

type DaySummary = {
  incidents: number;
  categories: Record<string, number>;
  false_alarm: number;
  unattended: number;
  undelivered: number;
  equipment: number;
  cameras: string[];
};

/** The same figures as the daily message to the owner. */
function LastDay() {
  const { t } = useTranslation(["views/incidents"]);
  const label = useLabel();
  const { data } = useSWR<DaySummary>("security-alerts/summary", LIVE);
  if (!data) return null;
  const lines = [
    data.incidents
      ? Object.entries(data.categories)
          .map(([category, count]) => `${label(category)}: ${count}`)
          .join(" · ")
      : t("lastDay.none"),
    [
      data.false_alarm > 0 &&
        t("lastDay.false_alarm", { count: data.false_alarm }),
      data.unattended > 0 &&
        t("lastDay.unattended", { count: data.unattended }),
      data.undelivered > 0 &&
        t("lastDay.undelivered", { count: data.undelivered }),
    ]
      .filter(Boolean)
      .join(" · "),
    data.equipment > 0 &&
      t("lastDay.equipment", { count: data.equipment }) +
        (data.cameras.length ? ` (${data.cameras.join(", ")})` : ""),
  ].filter(Boolean);
  return (
    <section
      aria-labelledby="last-day"
      className="space-y-1 break-words rounded-lg border p-4 text-sm"
    >
      <h2 id="last-day" className="font-semibold">
        {t("lastDay.title")}
      </h2>
      {lines.map((line) => (
        <p key={String(line)}>{line}</p>
      ))}
    </section>
  );
}

function Warnings({ health }: { health: Health }) {
  const { t } = useTranslation(["views/incidents"]);
  const label = useLabel();
  const lines = [
    health.undelivered > 0 &&
      t("warnings.undelivered", { count: health.undelivered }),
    health.unattended > 0 &&
      t("warnings.unattended", { count: health.unattended }),
    health.heartbeat?.failing && t("warnings.heartbeat"),
    health.dropped > 0 && t("warnings.dropped", { count: health.dropped }),
    ...health.failed.map((key) => {
      const [kind, source] = key.split("/");
      return source ? `${label(kind)}: ${source}` : label(kind);
    }),
    ...(health.unlearned ?? []).map(
      (camera) => `${camera}: ${t("warnings.unlearned")}`,
    ),
  ].filter(Boolean);
  if (!lines.length) return null;
  return (
    <ul
      role="status"
      aria-label={t("warnings.title")}
      className="space-y-1 rounded-lg border border-danger p-4 text-sm"
    >
      {lines.map((line) => (
        <li key={String(line)}>{line}</li>
      ))}
    </ul>
  );
}

function Row({
  item,
  selected,
  onSelect,
}: {
  item: Incident;
  selected: boolean;
  onSelect: () => void;
}) {
  const { t } = useTranslation(["views/incidents"]);
  const label = useLabel();
  const stamp = useStamp();
  const waiting = WAITING.includes(item.state);
  return (
    <button
      type="button"
      aria-pressed={selected}
      onClick={onSelect}
      className={cn(
        "block w-full space-y-1 break-words rounded-lg border p-4 text-left hover:bg-secondary",
        waiting && "border-l-4 border-l-danger",
        selected && "bg-secondary",
      )}
    >
      <strong className="block">
        {label(item.category)} · {item.camera}
        {item.zone && ` / ${item.zone}`}
      </strong>
      <span className="block text-sm">
        {stamp(item.created)} · {t("severity", { level: label(item.severity) })}
      </span>
      <span className={cn("block text-sm", waiting && "font-semibold")}>
        {label(item.state)}
        {PROBLEMS.includes(item.delivery) &&
          ` · ${t("delivery." + item.delivery)}`}
      </span>
    </button>
  );
}

function Case({
  id,
  onClose,
  onChange,
}: {
  id: string;
  onClose: () => void;
  onChange: () => void;
}) {
  const { t } = useTranslation(["views/incidents"]);
  const label = useLabel();
  const stamp = useStamp();
  const { data, error, mutate } = useSWR<Detail>(
    `security-alerts/incidents/${encodeURIComponent(id)}`,
    LIVE,
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [asking, setAsking] = useState<Decision>();
  const heading = useRef<HTMLHeadingElement>(null);
  const ready = !!data;

  useEffect(() => {
    if (ready) heading.current?.focus();
  }, [ready]);

  const act = (action: Action) =>
    run(action, () => axios.post(`security-alerts/incidents/${id}/${action}`));

  async function run(done: string, request: () => Promise<unknown>) {
    setBusy(true);
    setMessage("");
    try {
      await request();
      setMessage(t("done." + done));
    } catch (reason) {
      const conflict =
        axios.isAxiosError(reason) && reason.response?.status === 409;
      setMessage(t(conflict ? "conflict" : "failed"));
    } finally {
      await mutate().catch(() => undefined);
      onChange();
      setBusy(false);
    }
  }

  if (!data)
    return error ? (
      <div role="alert" className="space-y-3 rounded-lg border p-4">
        <p>{t("missing")}</p>
        <Button onClick={onClose}>{t("back")}</Button>
      </div>
    ) : (
      <div className="relative min-h-40">
        <ActivityIndicator />
      </div>
    );

  const actions = actionsFor(data.state);
  const call = WAITING.includes(data.state)
    ? data.deliveries.find(
        (job) => job.channel === "voice" && job.status === "pending",
      )
    : undefined;
  return (
    <article className="min-w-0 space-y-4 break-words rounded-lg border p-4">
      <div className="flex items-start justify-between gap-3">
        <h2
          ref={heading}
          tabIndex={-1}
          className="text-lg font-semibold outline-none"
        >
          {label(data.category)} · {data.camera}
          {data.zone && ` / ${data.zone}`}
        </h2>
        <Button size="sm" onClick={onClose}>
          {t("back")}
        </Button>
      </div>
      <p className="text-sm">
        {stamp(data.created)} · {t("severity", { level: label(data.severity) })}{" "}
        · {label(data.state)}
      </p>
      <p className="text-sm">{t("delivery." + data.delivery)}</p>
      {data.duty && <DutyLine duty={data.duty} />}
      {call && (
        <p className="text-sm font-semibold">
          {t("nextCall", {
            count: Math.max(0, Math.ceil(call.due - data.now)),
          })}
        </p>
      )}
      {data.verdict?.summary && data.vlm_status === "verified" && (
        <p className="text-sm">{t("model", { text: data.verdict.summary })}</p>
      )}
      {data.event && <Evidence event={data.event} />}
      {data.recording !== "none" && (
        <p className="text-sm">
          {data.export ? (
            <Link
              className="underline"
              to={`/export?id=${encodeURIComponent(data.export)}`}
            >
              {t("recording.open")}
            </Link>
          ) : (
            t("recording." + data.recording)
          )}
        </p>
      )}
      {actions.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {actions.map((action) => (
            <Button
              key={action}
              disabled={busy}
              variant={action === "ack" ? "select" : "default"}
              onClick={() =>
                decides(action) ? setAsking(action) : act(action)
              }
            >
              {t("actions." + action)}
            </Button>
          ))}
        </div>
      )}
      <p role="status" className="text-sm">
        {message}
      </p>
      {CLOSED.includes(data.state) && data.category !== "test" && (
        <Outcome
          item={data}
          busy={busy}
          onAnswer={(label, cause) =>
            run("answered", () =>
              axios.put(`security-alerts/incidents/${id}/label`, {
                label,
                cause,
              }),
            )
          }
        />
      )}
      {data.deliveries.some((job) => !INTERNAL.includes(job.channel)) && (
        <section>
          <h3 className="font-semibold">{t("messages")}</h3>
          <ul className="text-sm">
            {data.deliveries
              .filter((job) => !INTERNAL.includes(job.channel))
              .map((job) => (
                <li key={job.id}>
                  {label(job.channel)} · {label(job.status)} ·{" "}
                  {t("attempts", { count: job.attempts })}
                </li>
              ))}
          </ul>
        </section>
      )}
      <section>
        <h3 className="font-semibold">{t("history")}</h3>
        <ol className="divide-y text-sm">
          {data.history.map((entry) => (
            <li key={entry.seq} className="py-2">
              {stamp(entry.ts)} · {label(entry.action)}
              {entry.actor !== "system" && ` · ${entry.actor}`}
            </li>
          ))}
        </ol>
      </section>
      <AlertDialog
        open={!!asking}
        onOpenChange={(open) => !open && setAsking(undefined)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {asking && t("actions." + asking)}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {asking && t("confirm." + asking)}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t("cancel")}</AlertDialogCancel>
            <AlertDialogAction onClick={() => asking && act(asking)}>
              {t("continue")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </article>
  );
}

function Outcome({
  item,
  busy,
  onAnswer,
}: {
  item: Detail;
  busy: boolean;
  onAnswer: (label: Answer, cause: string | null) => void;
}) {
  const { t } = useTranslation(["views/incidents"]);
  const said = (action: string) =>
    item.history.some((entry) => entry.action === action);
  const answer =
    item.label ??
    (said("false_alarm")
      ? "false_alarm"
      : said("confirmed_threat")
        ? "real"
        : undefined);
  return (
    <section className="space-y-2 rounded-lg border p-3">
      <h3 className="font-semibold">{t("outcome.title")}</h3>
      <div className="flex flex-wrap gap-2">
        {(["real", "false_alarm"] as const).map((label) => (
          <Button
            key={label}
            size="sm"
            disabled={busy}
            aria-pressed={answer === label}
            variant={answer === label ? "select" : "default"}
            onClick={() => onAnswer(label, null)}
          >
            {t("outcome." + label)}
          </Button>
        ))}
      </div>
      {answer === "false_alarm" && (
        <label className="block text-sm">
          {t("outcome.cause")}
          <select
            className={cn(field, "mt-1 block w-full")}
            disabled={busy}
            value={item.cause ?? ""}
            onChange={(event) =>
              onAnswer("false_alarm", event.target.value || null)
            }
          >
            <option value="">{t("outcome.unknown")}</option>
            {CAUSES.map((cause) => (
              <option key={cause} value={cause}>
                {t("outcome.causes." + cause)}
              </option>
            ))}
          </select>
        </label>
      )}
      <p className="text-xs text-secondary-foreground">{t("outcome.hint")}</p>
    </section>
  );
}

function Evidence({ event }: { event: string }) {
  const { t } = useTranslation(["views/incidents"]);
  const [missing, setMissing] = useState(false);
  const id = encodeURIComponent(event);
  return (
    <div className="space-y-2">
      {missing ? (
        <p className="text-sm">{t("noImage")}</p>
      ) : (
        <img
          className="max-h-72 rounded-lg"
          src={`${baseUrl}api/events/${id}/snapshot.jpg`}
          alt={t("image")}
          onError={() => setMissing(true)}
        />
      )}
      <Link className="text-sm underline" to={`/explore?event_id=${id}`}>
        {t("video")}
      </Link>
    </div>
  );
}
