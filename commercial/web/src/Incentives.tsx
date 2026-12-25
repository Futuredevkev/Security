import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { useRead, useWrite } from "./api";
import { Loading, ErrorNotice } from "./Common";
import { RehearsalNotice } from "./Readiness";
import { useMoney, type Scope } from "./salesApi";
import { useTime } from "./Monitoring";
import { IncentiveEditor, type Layers, type Send } from "./IncentiveEditor";
import { confirmAction } from "./Confirm";
import { ShortId } from "./ShortId";

const path = "team/incentives";
const REVERSE_REASONS = [
  "return",
  "calculation",
  "self_purchase",
  "duplicate",
  "exception",
] as const;
type PendingSummary = {
  total: number;
  claims: number;
  shifts: number;
  orders: number;
  sales: number;
  choice: number;
};
type Index = {
  items: {
    id: string;
    name: string;
    start: number;
    end: number;
    status: string;
    pending: PendingSummary;
  }[];
  layers: Layers;
  blocked: string[];
};
type Person = {
  net: number;
  tickets: number;
  individual: number;
  group: number;
  amount: number;
  points: number;
  stars: number;
  level: number;
  minutes: number;
  progress: number;
  hourly?: number;
  size: number;
  ranks: Record<string, number>;
  lines: {
    id: string;
    ts: number;
    bp: number;
    refund: number;
    net: number;
    fee: number | null;
    version: number;
  }[];
};
type Event = {
  ref: string;
  worker: string;
  reason: string;
  status: string;
  code: string;
  expiry: number;
};
type Statement = { people: Record<string, Person> };
type View = Statement & {
  version: number;
  start: number;
  end: number;
  as_of: number;
  currency: string;
  zone: string;
  status: string;
  independent: boolean;
  stamp?: string;
  signals: { id: string; reasons: string[]; version: number; refund: number }[];
  reviews: Record<
    string,
    { reason: string; signal: { version: number; refund: number } }
  >;
  enrollment: boolean;
  choice?: string;
  group_choice?: string;
  group_progress: number;
  shared: boolean;
  recognition: string[];
  provisional: boolean;
  balance: number;
  reserve: number;
  sample: number;
  spent: number;
  total: number;
  pending: string[];
  pending_details?: { id: string; reasons: string[]; can_settle: boolean }[];
  proof?: string;
  snapshots: Statement[];
  rules: {
    features: string[];
    cycle: string;
    name: string;
    target: number;
    group_target: number;
    rate: number;
    fixed: number;
    threshold: number;
    upper: number;
    category: string[];
    budget: number;
    bonus: number;
    cap: number;
    points: number;
    stack: boolean;
    catalog: {
      kind: string;
      code: string;
      price: number;
      days: number;
      limit: number;
    }[];
  };
  stock: Record<string, number>;
  orders: Event[];
  claims: (Event & { resolved: boolean; decision: string; receipt: string })[];
  shifts: (Event & {
    validated: boolean;
    start: number;
    end: number;
    rest: number;
    task: string;
    opportunity: string;
  })[];
  history: {
    ts: number;
    action: string;
    actor: string;
    version: number;
    reason?: string;
  }[];
  staff_names?: Record<string, string>;
};

export default function Incentives({
  session,
  branch_id,
  openOrder,
}: Scope & { openOrder?: (saleId: string) => void }) {
  const { t } = useTranslation();
  const [id, pick] = useState("");
  const q = useRead<Index>(path, 0, {
    csrf: session.csrf,
    body: JSON.stringify({ branch_id, action: "list" }),
  });
  const { write, error, busy } = useWrite(session.csrf);
  const manager = ["owner", "manager"].includes(session.role);
  if (!q.data) return <Loading {...q} />;
  const send: Send = (action, fields) =>
    void write<{ id: string }>(
      path,
      { branch_id, action, ...fields },
      (reply) => {
        if (action === "draft") pick(reply.id);
        q.refresh();
      },
    );
  return (
    <fieldset
      disabled={busy}
      aria-busy={busy}
      className="panel min-w-0 space-y-3 break-words"
    >
      <legend>{t("pos.incentives")}</legend>
      <RehearsalNotice session={session} feature="incentives" />
      <p>{t("trial.notice")}</p>
      <Button onClick={q.refresh}>{t("trial.refresh")}</Button>
      <ErrorNotice error={error} />
      {manager && (
        <>
          <p>
            {t("trial.deny")}{" "}
            {q.data.blocked.map((f) => t("trial." + f)).join(", ")}
          </p>
          <IncentiveEditor
            layers={q.data.layers}
            owner={session.role === "owner"}
            send={send}
          />
        </>
      )}
      <div className="flex flex-wrap gap-2">
        {q.data.items.map((i) => (
          <Button
            key={i.id}
            aria-pressed={i.id === id}
            onClick={() => pick(i.id)}
          >
            {i.name} · {t("trial.state." + i.status)}
            {i.pending.total > 0 && (
              <> · {t("trial.pendingSummary", { count: i.pending.total })}</>
            )}
          </Button>
        ))}
      </div>
      {id && (
        <Period
          key={id}
          session={session}
          branch_id={branch_id}
          id={id}
          blocked={q.data.blocked}
          openOrder={openOrder}
        />
      )}
    </fieldset>
  );
}

function Period({
  session,
  branch_id,
  id,
  blocked,
  openOrder,
}: Scope & {
  id: string;
  blocked: string[];
  openOrder?: (saleId: string) => void;
}) {
  const { t } = useTranslation();
  const l = (key: string) => t("trial." + key);
  const money = useMoney(session);
  const [reason, choose] = useState("opportunity");
  const [receipt, setReceipt] = useState("");
  const [edit, correct] = useState("");
  const [reverseReasons, setReverseReasons] = useState<Record<string, string>>(
    {},
  );
  const q = useRead<View>(path, 0, {
    csrf: session.csrf,
    body: JSON.stringify({ branch_id, id, action: "view" }),
  });
  const { write, error, busy } = useWrite(session.csrf);
  const time = useTime({
    ...session,
    organization: {
      ...session.organization,
      timezone: q.data?.zone ?? session.organization.timezone,
    },
  });
  if (!q.data) return <Loading {...q} />;
  const v = q.data,
    r = v.rules;
  const staffLabel = (uid: string) =>
    v.staff_names?.[uid] ? `${v.staff_names[uid]} (${uid.slice(0, 8)})` : uid;
  const fmt = (n: number) => money(n, v.currency);
  const send: Send = (action, fields) =>
    void write(
      path,
      { branch_id, id, action, version: v.version, stamp: v.stamp, ...fields },
      () => {
        correct("");
        q.refresh();
      },
    );
  const button = (k: string, fields?: object) => (
    <Button type="button" onClick={() => send(k, fields)}>
      {l(k)}
    </Button>
  );
  const manager = ["owner", "manager"].includes(session.role);
  const live =
    v.status === "live" &&
    v.as_of < v.end &&
    !r.features.some((f) => blocked.includes(f));
  const shift = v.shifts.find((s) => s.ref === edit);
  const ready =
    v.independent &&
    !v.pending?.length &&
    !v.claims.some((c) => !c.resolved) &&
    !v.shifts.some((s) => !s.validated);
  return (
    <fieldset
      className="min-w-0 space-y-3 [overflow-wrap:anywhere]"
      disabled={busy}
      aria-busy={busy}
    >
      <legend className="font-semibold">
        {r.name} · {l("state." + v.status)} · {v.version}
      </legend>
      <ErrorNotice error={error} />
      <p role="status">
        {l(v.provisional ? "estimate" : "confirmed")} · {l("source")} ·{" "}
        {time(v.as_of)}
      </p>
      <p>
        {l(r.cycle)} · {time(v.start)} / {time(v.end)} · {v.zone}
      </p>
      <p>
        {r.features.map(l).join(", ")} · {l("target")} {fmt(r.target)} ·{" "}
        {l("points")} {r.points}
      </p>
      {r.features.includes("commission") && (
        <p>
          {l("rate")} {r.rate} · {l("threshold")} {fmt(r.threshold)} ·{" "}
          {l("upper")} {r.upper} · {l("fixed")} {fmt(r.fixed)} · {l("cap")}{" "}
          {fmt(r.cap)} · {l("category")} {r.category.join(", ")}
        </p>
      )}
      {r.features.includes("group") && (
        <p>
          {l("group_target")} {fmt(r.group_target)} · {l("bonus")}{" "}
          {fmt(r.bonus)}
        </p>
      )}
      {manager && (
        <>
          <p>
            {l("budget")} {fmt(r.budget)} · {l("reserve")} {fmt(v.reserve)} ·{" "}
            {l("sample")} {fmt(v.sample)} · {l("total")} {fmt(v.total)} ·{" "}
            {l("spent")} {fmt(v.spent)}
          </p>
          {(
            v.pending_details ??
            v.pending.map((p) => ({ id: p, reasons: [], can_settle: false }))
          ).map((item) => (
            <div
              key={item.id}
              className="flex flex-wrap items-center gap-2 text-sm"
            >
              <span>
                {l("pending")} · <ShortId id={item.id} />
                {item.reasons.length > 0 && (
                  <>
                    {" "}
                    ·{" "}
                    {item.reasons
                      .map((reasonKey) => l("pendingReason." + reasonKey))
                      .join(", ")}
                  </>
                )}
              </span>
              {openOrder && (
                <Button type="button" onClick={() => openOrder(item.id)}>
                  {l("openInOrders")}
                </Button>
              )}
            </div>
          ))}
          {v.signals.map((s) => {
            const review = v.reviews[s.id];
            return (
              <p key={s.id}>
                {l("signal")} · <ShortId id={s.id} /> ·{" "}
                {s.reasons.map(l).join(", ")}{" "}
                {review &&
                review.signal.version === s.version &&
                review.signal.refund === s.refund
                  ? l(review.reason)
                  : v.independent &&
                    ["verified", "exception"].map((k) => (
                      <Button
                        key={k}
                        onClick={() =>
                          send("inspect", { ref: s.id, reason: k })
                        }
                      >
                        {l(k)}
                      </Button>
                    ))}
              </p>
            );
          })}
          {!v.independent && <p>{l("reviewer")}</p>}
          {session.role === "owner" &&
            v.status === "draft" &&
            v.independent &&
            button("publish")}
          {session.role === "owner" &&
            v.status === "live" &&
            v.as_of < v.end &&
            button("pause")}
          {ready &&
            v.status !== "draft" &&
            v.as_of >= v.end &&
            (!v.snapshots.length
              ? button("close")
              : v.provisional
                ? button("adjust", { reason: "calculation" })
                : ["close", "adjust"].includes(v.status)
                  ? button("reconcile")
                  : v.status === "reconcile" &&
                    !v.proof &&
                    button("proof", {
                      ref: crypto.randomUUID().replaceAll("-", ""),
                    }))}
          {v.proof && (
            <p>
              {l("proof")} · {v.proof}
            </p>
          )}
        </>
      )}
      {!manager &&
        live &&
        !v.choice &&
        r.features.some((f) => ["challenge", "ranking"].includes(f)) && (
          <p>
            {v.enrollment && button("join")}
            {button("decline")}
          </p>
        )}
      {v.choice && <p>{l(v.choice)}</p>}
      {r.features.includes("group") && (
        <p>
          {l("progress")} {v.group_progress / 100}% · {l("distribution")}{" "}
          {v.group_choice && l(v.group_choice)}
          {!manager && live && v.enrollment && v.group_choice !== "leave" && (
            <>
              {!v.group_choice && button("enroll")}
              {button("leave")}
            </>
          )}
        </p>
      )}
      {v.choice === "join" &&
        r.features.includes("recognition") &&
        (v.shared || live) &&
        button(v.shared ? "hide" : "share")}
      {v.recognition.map((u) => (
        <p key={u}>
          {l("badge")} · {staffLabel(u)}
        </p>
      ))}
      {Object.entries(v.people).map(([u, p]) => (
        <article className="panel space-y-2" key={u}>
          <strong>{staffLabel(u)}</strong>
          <p>
            {l("net")} {fmt(p.net)} · {l("tickets")} {p.tickets} ·{" "}
            {l("progress")} {p.progress / 100}%
          </p>
          {r.features.includes("challenge") && (
            <p>
              {l("stars")} {p.stars} · {l("level")} {p.level} · {l("points")}{" "}
              {p.points}
            </p>
          )}
          <p>
            {p.lines.some((line) => line.fee == null) ? (
              l("pending")
            ) : (
              <>
                {r.features.includes("commission") && (
                  <>
                    {l("commission")} {fmt(p.individual)} ·{" "}
                  </>
                )}
                {r.features.includes("group") && (
                  <>
                    {l("group")} {fmt(p.group)} ·{" "}
                  </>
                )}
                {(r.features.includes("commission") ||
                  r.features.includes("group")) && (
                  <>
                    {l("spent")} {fmt(p.amount)}
                  </>
                )}
              </>
            )}
          </p>
          {r.features.includes("ranking") &&
            (p.hourly == null ? (
              <p>{l("excluded")}</p>
            ) : (
              <p>
                {l("minutes")} {p.minutes} · {l("hourly")} {fmt(p.hourly)} ·{" "}
                {l("ranking")} / {p.size} ·{" "}
                {Object.entries(p.ranks)
                  .map(([k, n]) => l(k) + " " + n)
                  .join(", ")}
              </p>
            ))}
          {v.snapshots.map((s, i) => (
            <p key={i}>
              {l("snapshot")} {i + 1} · {fmt(s.people[u].amount)}
            </p>
          ))}
          <details>
            <summary>{l("lines")}</summary>
            {p.lines.map((line) => (
              <p key={line.id}>
                {time(line.ts)} · <ShortId id={line.id} /> · {line.version} ·{" "}
                {line.bp / 100}% · {fmt(line.net)} · {l("return")}{" "}
                {fmt(line.refund)} ·{" "}
                {line.fee == null ? l("pending") : fmt(line.fee)}
              </p>
            ))}
          </details>
        </article>
      ))}
      {v.shifts.map((s) => (
        <p key={s.ref}>
          {staffLabel(s.worker)} · {time(s.start)} / {time(s.end)} · {s.task} ·{" "}
          {s.opportunity} · {l("rest")} {s.rest} ·{" "}
          {l(s.validated ? "confirmed" : "pending")}{" "}
          {v.independent && !s.validated && button("validate", { ref: s.ref })}
          {!manager && (
            <Button onClick={() => correct(s.ref)}>{l("correct")}</Button>
          )}
        </p>
      ))}
      {!manager &&
        r.features.includes("hours") &&
        (edit || (!blocked.includes("hours") && v.status !== "paused")) && (
          <form
            className="grid gap-2 sm:grid-cols-2"
            key={edit}
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              send("record", {
                ref: edit || undefined,
                span: {
                  start: Date.parse(String(f.get("start"))) / 1000,
                  end: Date.parse(String(f.get("end"))) / 1000,
                  rest: Number(f.get("rest")),
                  task: f.get("task"),
                  opportunity: f.get("opportunity"),
                },
              });
            }}
          >
            {(["start", "end"] as const).map((k) => (
              <label key={k}>
                {l(k)} · {l("iso")}
                <Input
                  name={k}
                  pattern="[0-9]{4}.*T.*(Z|(\+|-)[0-9]{2}:[0-9]{2})"
                  required
                  defaultValue={
                    shift ? new Date(shift[k] * 1000).toISOString() : ""
                  }
                />
              </label>
            ))}
            {(["task", "opportunity", "rest"] as const).map((k) => (
              <label key={k}>
                {l(k)}
                <Input
                  name={k}
                  required
                  type={k === "rest" ? "number" : "text"}
                  defaultValue={shift?.[k]}
                />
              </label>
            ))}
            <Button type="submit">{l(edit ? "correct" : "record")}</Button>
          </form>
        )}
      {v.claims.map((c) => (
        <p key={c.ref}>
          {staffLabel(c.worker)} · {l(c.reason)} · {c.receipt} ·{" "}
          {c.resolved ? l(c.decision) : l("reviewer")}{" "}
          {!c.resolved &&
            v.independent &&
            ["verified", "exception"].map((k) => (
              <Button
                key={k}
                onClick={() => send("resolve", { ref: c.ref, reason: k })}
              >
                {l(k)}
              </Button>
            ))}
        </p>
      ))}
      {!manager && !v.claims.some((c) => !c.resolved) && (
        <div>
          <label>
            {l("appeal")}
            <select value={reason} onChange={(e) => choose(e.target.value)}>
              {[
                "opportunity",
                "missing",
                "collaboration",
                "hours",
                "return",
                "calculation",
                "self_purchase",
                "duplicate",
              ].map((k) => (
                <option key={k} value={k}>
                  {l(k)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {l("receipt")}
            <Input
              value={receipt}
              onChange={(e) => setReceipt(e.target.value)}
            />
          </label>
          {button("appeal", { reason, ref: receipt || undefined })}
        </div>
      )}
      {!manager && r.catalog.length > 0 && (
        <p>
          {l("balance")} {v.balance}
        </p>
      )}
      {r.catalog.map((b) => (
        <p key={b.code}>
          {l(b.kind)} · {b.code} · {l("price")} {b.price} · {l("stock")}{" "}
          {v.stock[b.code]} · {l("limit")} {b.limit} · {l("expiry")} {b.days}
          {!manager &&
            v.orders.filter(
              (o) =>
                o.code === b.code && !["expire", "reverse"].includes(o.status),
            ).length < b.limit &&
            v.balance >= b.price &&
            v.stock[b.code] > 0 &&
            !blocked.includes("catalog") &&
            v.as_of < v.end + b.days * 86400 &&
            button("redeem", { code: b.code })}
        </p>
      ))}
      {v.orders.map((o) => {
        const nextAction =
          v.as_of >= o.expiry
            ? "expire"
            : o.status === "redeem"
              ? "approve"
              : "deliver";
        const reverseReason = reverseReasons[o.ref] ?? "return";
        return (
          <div
            key={o.ref}
            className="flex flex-wrap items-center gap-2 rounded border border-border/60 p-2 text-sm"
          >
            <span>
              {staffLabel(o.worker)} · {o.code} · {l(o.status)} ·{" "}
              {time(o.expiry)}
              {o.reason && <> · {l(o.reason)}</>}
              {o.status === "deliver" && (
                <>
                  {" "}
                  · {l("deliveryReceipt")}{" "}
                  <code className="break-all">{o.ref}</code>
                </>
              )}
            </span>
            {v.independent && !["reverse", "expire"].includes(o.status) && (
              <>
                {o.status !== "deliver" && (
                  <Button
                    type="button"
                    onClick={async () => {
                      if (
                        await confirmAction(
                          t("trial.confirm." + nextAction, { code: o.code }),
                        )
                      ) {
                        send(nextAction, { ref: o.ref });
                      }
                    }}
                  >
                    {l(nextAction)}
                  </Button>
                )}
                <label className="flex items-center gap-1">
                  <span>{l("reverseReason")}</span>
                  <select
                    aria-label={l("reverseReason")}
                    value={reverseReason}
                    onChange={(e) =>
                      setReverseReasons((prev) => ({
                        ...prev,
                        [o.ref]: e.target.value,
                      }))
                    }
                  >
                    {REVERSE_REASONS.map((k) => (
                      <option key={k} value={k}>
                        {l(k)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button
                  type="button"
                  onClick={async () => {
                    if (
                      await confirmAction(
                        t("trial.confirm.reverse", {
                          code: o.code,
                          reason: l(reverseReason),
                        }),
                      )
                    ) {
                      send("reverse", { ref: o.ref, reason: reverseReason });
                    }
                  }}
                >
                  {l("reverse")}
                </Button>
              </>
            )}
          </div>
        );
      })}
      <details>
        <summary>{l("history")}</summary>
        {v.history.map((h) => (
          <p key={h.version}>
            {h.version} · {time(h.ts)} · {h.actor ? staffLabel(h.actor) : ""} ·{" "}
            {l(h.action)} {h.reason && l(h.reason)}
          </p>
        ))}
      </details>
    </fieldset>
  );
}
