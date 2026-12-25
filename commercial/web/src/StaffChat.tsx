import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { api, code, useRead, useWrite } from "./api";
import { ErrorNotice, Loading } from "./Common";
import { type Scope, useMoney } from "./salesApi";

type Row = Record<string, number | string | null>;
type Reply = {
  scope: {
    controls?: Record<string, { version: number; paused: boolean }>;
    tools: string[];
    history: string;
    branch: string;
    org: string;
    register?: string;
  };
  zone: string;
  currency: string;
  tool: string;
  rows: Row[];
  warnings: string[];
  choices?: string[];
  choice_labels?: Record<string, string>;
  cutoff: number;
  source?: string;
  revision: string;
  local: string;
  provisional: boolean;
  end?: string;
  days?: number;
  tuesday?: boolean;
  evidence?: Row[];
  reference?: string;
};
export type ReportWindow = {
  end?: string;
  days: number;
  currency: string;
  tuesday: boolean;
};
type Thread = ReportWindow & {
  id: string;
  title: string;
  tools: string[];
  expires: number;
};
const uid = () => crypto.randomUUID().replaceAll("-", "");
const prefix = "staff.read.";
const ttl = 900000;
function restore(key: string): Thread[] {
  try {
    for (const name of Object.keys(sessionStorage).filter((n) =>
      n.startsWith(prefix),
    )) {
      const items: Thread[] = JSON.parse(sessionStorage.getItem(name) ?? "[]");
      const valid = items
        .filter(
          (x) =>
            x.expires > Date.now() &&
            x.expires <= Date.now() + ttl &&
            /^[a-f0-9]{32}$/.test(x.id) &&
            Array.isArray(x.tools),
        )
        .slice(0, 8);
      if (valid.length) sessionStorage.setItem(name, JSON.stringify(valid));
      else sessionStorage.removeItem(name);
    }
    return JSON.parse(sessionStorage.getItem(key) ?? "[]");
  } catch {
    return [];
  }
}

type Props = Scope & { openReport?: (period: ReportWindow) => void };
export default function StaffChat(scope: Props) {
  const { session, branch_id, register_id } = scope;
  const [seed] = useState(uid);
  const { t } = useTranslation();
  const owner = useWrite(session.csrf);
  const menu = useRead<Reply>("sales/ask", 0, {
    csrf: session.csrf,
    body: JSON.stringify({
      branch_id,
      register_id,
      conversation: seed,
      question: "",
    }),
  });
  if (!menu.data) return <Loading {...menu} />;
  const slot = [prefix + menu.data.scope.history, branch_id, register_id].join(
    ".",
  );
  return (
    <>
      {session.role === "owner" &&
        Object.keys(menu.data.scope.controls ?? {}).length > 0 && (
          <details className="panel space-y-2 print:hidden">
            <summary>{t("ask.settings")}</summary>
            <p>{t("ask.settingNote")}</p>
            <ErrorNotice error={owner.error} />
            <div className="flex flex-wrap gap-2">
              {Object.entries(menu.data.scope.controls ?? {}).map(
                ([module, control]) => (
                  <Button
                    key={module}
                    variant="outline"
                    disabled={owner.busy}
                    onClick={() =>
                      owner.write(
                        "sales/analysis",
                        {
                          branch_id,
                          module,
                          version: control.version,
                          paused: !control.paused,
                        },
                        menu.refresh,
                      )
                    }
                  >
                    {t(
                      control.paused ? "ask.enableModule" : "ask.pauseModule",
                      { name: t("ask." + module) },
                    )}
                  </Button>
                ),
              )}
              {owner.error && (
                <Button onClick={menu.refresh}>{t("ask.reloadModules")}</Button>
              )}
            </div>
          </details>
        )}
      <Conversation
        key={slot}
        {...scope}
        slot={slot}
        tools={menu.data.scope.tools}
      />
    </>
  );
}

function Conversation({
  session,
  branch_id,
  register_id,
  slot,
  tools,
  openReport,
}: Props & { slot: string; tools: string[] }) {
  const { t } = useTranslation();
  const label = (k: string) => t("ask." + k);
  const fresh = (): Thread => ({
    id: uid(),
    title: "",
    tools: [],
    expires: Date.now() + ttl,
    days: 1,
    currency: session.organization.currency,
    tuesday: false,
  });
  const [threads, setThreads] = useState(() => restore(slot));
  const [thread, setThread] = useState(fresh);
  const [draft, setDraft] = useState("");
  const [subject, setSubject] = useState("");
  const [reply, setReply] = useState<Reply>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  function cancel() {
    pending.current?.abort();
    setBusy(false);
    requestAnimationFrame(() => input.current?.focus());
  }
  function select(item: Thread) {
    if (item.expires <= Date.now()) {
      setThreads(restore(slot));
      item = fresh();
    }
    cancel();
    setReply(undefined);
    setError("");
    setSubject("");
    setDraft("");
    setThread(item);
  }
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!threads.length) return;
    const expiration = Math.min(...threads.map((item) => item.expires));
    const timer = setTimeout(
      () => setThreads(restore(slot)),
      Math.max(1, expiration - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [threads, slot]);
  useEffect(() => {
    const timer = setTimeout(
      () => {
        pending.current?.abort();
        setBusy(false);
        setThreads(restore(slot));
        setReply(undefined);
        setDraft("");
        setSubject("");
        setThread({
          days: 1,
          currency: session.organization.currency,
          tuesday: false,
          id: uid(),
          title: "",
          tools: [],
          expires: Date.now() + ttl,
        });
      },
      Math.max(0, thread.expires - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [thread, slot, session.organization.currency]);
  function save(items: Thread[]) {
    setThreads(items);
    try {
      if (items.length) sessionStorage.setItem(slot, JSON.stringify(items));
      else sessionStorage.removeItem(slot);
    } catch {
      setError("unavailable");
    }
  }
  async function send(question: string, id = "", evidence = false) {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setReply(undefined);
    setError("");
    setDraft(question);
    setSubject(id);
    const { end, days, currency, tuesday } = thread;
    try {
      const data = await api<Reply>("sales/ask", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf,
        },
        signal: controller.signal,
        body: JSON.stringify({
          branch_id,
          register_id,
          question,
          conversation: thread.id,
          end,
          days,
          currency,
          tuesday,
          subject: id || undefined,
          evidence,
        }),
      });
      if (controller.signal.aborted) return;
      setReply(data);
      if (tools.includes(data.tool)) {
        const updated = {
          ...thread,
          expires: Date.now() + ttl,
          end: data.end ?? end,
          days: data.days ?? days,
          tuesday: data.tuesday ?? tuesday,
          tools: evidence
            ? thread.tools
            : [...thread.tools, data.tool].slice(-6),
        };
        setThread(updated);
        save(
          [
            updated,
            ...threads.filter(
              (x) => x.id !== updated.id && x.expires > Date.now(),
            ),
          ].slice(0, 8),
        );
      }
    } catch (e) {
      if (!controller.signal.aborted) setError(code(e));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  const reports = tools.includes("sales");
  return (
    <section className="panel min-w-0 space-y-4 break-words print:hidden">
      <h2 className="text-xl font-semibold">{t("pos.ask")}</h2>
      <p>{label("intro")}</p>
      <div className="flex flex-wrap items-end gap-2">
        <Button onClick={() => select(fresh())}>{label("new")}</Button>
        <label>
          {label("history")}
          <select
            value={threads.some((x) => x.id === thread.id) ? thread.id : ""}
            onChange={(e) =>
              select(threads.find((x) => x.id === e.target.value) ?? fresh())
            }
          >
            <option value="">{label("new")}</option>
            {threads.map((x, i) => (
              <option key={x.id} value={x.id}>
                {x.title || label("thread") + " " + (i + 1)}
              </option>
            ))}
          </select>
        </label>
        {thread.tools.length > 0 && (
          <>
            <label>
              {label("rename")}
              <Input
                maxLength={36}
                value={thread.title}
                onChange={(e) => {
                  const updated = { ...thread, title: e.target.value };
                  setThread(updated);
                  save(threads.map((x) => (x.id === updated.id ? updated : x)));
                }}
              />
            </label>
            <Button
              onClick={() => {
                save(threads.filter((x) => x.id !== thread.id));
                select(fresh());
              }}
            >
              {label("delete")}
            </Button>
          </>
        )}
      </div>
      <fieldset disabled={busy} className="min-w-0 space-y-3">
        {reports && (
          <div className="grid gap-2 sm:grid-cols-3">
            <label>
              {t("pos.until")}
              <Input
                type="date"
                value={thread.end ?? ""}
                onChange={(e) => {
                  setThread({
                    ...thread,
                    end: e.target.value || undefined,
                    tuesday: false,
                  });
                  setReply(undefined);
                }}
              />
            </label>
            <label>
              {t("pos.window")}
              <Input
                type="number"
                min={1}
                max={31}
                value={thread.days}
                onChange={(e) => {
                  setThread({
                    ...thread,
                    days: Number(e.target.value),
                    tuesday: false,
                  });
                  setReply(undefined);
                }}
              />
            </label>
            <label>
              {t("currency")}
              <select
                value={thread.currency}
                onChange={(e) => {
                  setThread({ ...thread, currency: e.target.value });
                  setReply(undefined);
                }}
              >
                {["UYU", "USD", "ARS", "BRL", "EUR"].map((c) => (
                  <option key={c}>{c}</option>
                ))}
              </select>
            </label>
          </div>
        )}
        <div className="flex flex-wrap gap-2">
          {tools.map((k) => (
            <Button
              className="h-auto whitespace-normal text-left"
              key={k}
              onClick={() => send(label(k))}
            >
              {label(k)}
            </Button>
          ))}
        </div>
        {thread.tools.length > 0 && (
          <ol className="list-decimal pl-6">
            {thread.tools
              .filter((k) => tools.includes(k))
              .map((k, i) => (
                <li key={i}>
                  <button
                    className="text-left underline"
                    onClick={() => send(label(k))}
                  >
                    {label(k)}
                  </button>
                </li>
              ))}
          </ol>
        )}
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            void send(draft, subject);
          }}
        >
          <label>
            {label("question")}
            <Input
              ref={input}
              autoComplete="off"
              required
              value={draft}
              maxLength={320}
              onChange={(e) => {
                setDraft(e.target.value);
                setSubject("");
                setReply(undefined);
              }}
            />
          </label>
          {reply?.tool === "split" && (
            <label>
              {label("receipt")}
              <Input
                autoComplete="off"
                maxLength={32}
                value={subject}
                onChange={(e) => {
                  setSubject(e.target.value);
                  if (reply.rows.length)
                    setReply({
                      ...reply,
                      rows: [],
                      evidence: undefined,
                      warnings: ["receipt"],
                    });
                }}
              />
            </label>
          )}
          <Button variant="select" type="submit">
            {error ? t("retry") : label("send")}
          </Button>
        </form>
      </fieldset>
      {busy && <Button onClick={cancel}>{t("cancel")}</Button>}
      <ErrorNotice error={error} />
      <p className="sr-only" role="status">
        {busy
          ? t("loading")
          : reply
            ? label(reply.local) + " · " + label("answer_" + reply.tool)
            : ""}
      </p>
      {busy && <p>{t("loading")}</p>}
      {reply && (
        <>
          <div className="flex flex-wrap gap-2">
            {reply.choices?.map((id) => (
              <Button
                className="h-auto max-w-full whitespace-normal break-all"
                key={id}
                onClick={() => send(draft, id)}
              >
                {reply.choice_labels?.[id]
                  ? `${reply.choice_labels[id]} · ${id.slice(0, 8)}`
                  : id}
              </Button>
            ))}
          </div>
          {openReport && reply.end && reply.days && (
            <Button
              onClick={() =>
                openReport({
                  end: reply.end,
                  days: reply.days ?? 1,
                  currency: reply.currency,
                  tuesday: false,
                })
              }
            >
              {t("pos.report")}
            </Button>
          )}
          <Result
            scope={{ session, branch_id, register_id }}
            data={reply}
            open={() => send(draft, subject, true)}
          />
        </>
      )}
    </section>
  );
}

const moneyKeys =
  "recommended selectedMae estimate lowNet highNet lastNet mae baselineMae bias gross refunds fee remaining net average delta volume basket timing credited target gap amount individual group cap fixed threshold previous priorCredit share budget allocated redemptionBudget left controlNet netDifference differenceLow differenceHigh rewardCost studyCost marginDifference".split(
    " ",
  );
const times = "first stop hour expires studyCutoff".split(" ");
function Result({
  scope,
  data: d,
  open,
}: {
  scope: Scope;
  data: Reply;
  open: () => void;
}) {
  const { t, i18n } = useTranslation();
  const money = useMoney(scope.session);
  const label = (key: string) => t("ask." + key);
  const time = (v: number) =>
    new Date(v * 1000).toLocaleString(i18n.language, { timeZone: d.zone });
  function format(key: string, v: Row[string]) {
    if (v === null) return t("unknown");
    if (typeof v === "string")
      return /^\d{4}-\d\d-\d\d$/.test(v)
        ? new Date(v + "T12:00Z").toLocaleDateString(i18n.language, {
            timeZone: "UTC",
          })
        : v;
    if (key === "trialImproved")
      return label(v ? "betterReplay" : "retainReplay");
    if (times.includes(key)) return time(v);
    if (moneyKeys.includes(key)) return money(v, d.currency);
    return v.toLocaleString(i18n.language);
  }
  const rows = d.evidence ?? d.rows;
  const max = Math.max(
    1,
    ...rows.flatMap((r) =>
      Object.entries(r)
        .filter(([k]) => moneyKeys.includes(k))
        .map(([, v]) => Math.abs(Number(v))),
    ),
  );
  return (
    <article className="space-y-2 border-t pt-3">
      <p>{label(d.local)}</p>
      <h3 className="font-semibold">{label("answer_" + d.tool)}</h3>
      {["why", "trial"].includes(d.tool) && <p>{label("answer_sales")}</p>}
      {d.rows.some((row) => "volume" in row) && d.tool !== "why" && (
        <p>{label("answer_why")}</p>
      )}
      {d.tuesday && <p>{label("tuesday")}</p>}
      <p className="break-all">
        {d.scope.org} / {d.scope.branch}{" "}
        {d.tool === "orders" && d.scope.register} · {time(d.cutoff)} · {d.zone}{" "}
        · {d.currency}
      </p>
      {d.source && <p>{label("src_" + d.source)}</p>}
      {d.provisional && rows.length > 0 && <p>{label("provisional")}</p>}
      {d.warnings.map((k) => (
        <p key={k}>{label(k)}</p>
      ))}
      {!rows.length && !d.warnings.length && d.source && (
        <p>{label("empty")}</p>
      )}
      {d.choices?.length === 0 && <p>{label("empty")}</p>}
      {rows.length > 0 && (
        <>
          {d.reference && <p className="break-all">{d.reference}</p>}
          {d.source && !d.evidence && (
            <Button className="h-auto whitespace-normal" onClick={open}>
              {label("source")} · {label("src_" + d.source)}
            </Button>
          )}
          <p className="break-all text-sm">{d.revision}</p>
          <div className="grid gap-3 lg:grid-cols-2">
            {rows.map((row, i) => {
              const entries = Object.entries(row);
              const main =
                entries.find(([k]) =>
                  [
                    "net",
                    "entries",
                    "points",
                    "left",
                    "delta",
                    "amount",
                    "gap",
                    "retained",
                    "share",
                  ].includes(k),
                ) ?? entries[0];
              return (
                <table
                  key={i}
                  className="w-full table-fixed self-start border text-left"
                >
                  <caption className="py-2 text-left font-semibold">
                    {label("f_" + main[0])} · {format(...main)}
                  </caption>
                  <tbody>
                    {entries.map(([k, v]) => (
                      <tr key={k} className="border-t">
                        <th className="p-2" scope="row">
                          {label("f_" + k)}
                        </th>
                        <td className="break-all p-2">
                          {format(k, v)}
                          {typeof v === "number" && moneyKeys.includes(k) && (
                            <meter
                              className="block w-full"
                              aria-label={label("f_" + k)}
                              aria-valuetext={format(k, v)}
                              min={-max}
                              max={max}
                              value={v}
                            />
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              );
            })}
          </div>
        </>
      )}
    </article>
  );
}
