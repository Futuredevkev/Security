import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { useRead, useWrite } from "./api";
import { Loading, ErrorNotice } from "./Common";
import { type Scope, useMoney } from "./salesApi";
import { useTime } from "./Monitoring";

type Prize = { reward: string; kind: string; threshold: number; cost: number };
type Rules = {
  name: string;
  start: string;
  end: string;
  metric: string;
  audience: string;
  sample: number;
  grace: number;
  cap: number;
  budget: number;
  visible: boolean;
  manual: boolean;
  prizes: Prize[];
};
type Item = {
  id: string;
  state: string;
  version: number;
  rules: Rules;
  program: number;
};
type Data = {
  items: Item[];
  rewards: { id: string; name: string }[];
  host: string;
  currency: string;
  zone: string;
  held: boolean;
  limits: {
    layers: Record<
      string,
      { version: number; rules: Record<string, boolean | null> }
    >;
    blocked: Record<string, string>;
  };
};
type Plan = {
  remaining: number;
  conflicts: { slot: number; rank: number; size: number }[];
  scores: Record<string, number>;
  ranks: Record<string, number>;
  awards: Record<string, number[]>;
};
type Review = {
  id: string;
  plan?: Plan;
  fixture?: Plan;
  changed?: boolean;
  claims?: string[];
  signals?: { id: string; tickets: number }[];
  receipt?: string;
  awards?: {
    id: string;
    state: string;
    slot: number;
    expires: number;
    receipt?: string;
  }[];
  events?: { ts: number; action: string; subject?: string; reason?: string }[];
};
const path = "sales/campaigns";
const metrics = [
  "spend",
  "days",
  "frequency",
  "average",
  "referrals",
  "streak",
];
const blank: Rules = {
  name: "",
  start: "",
  end: "",
  metric: "spend",
  audience: "all",
  sample: 2,
  grace: 7,
  cap: 1,
  budget: 0,
  visible: false,
  manual: false,
  prizes: [],
};
export default function Campaigns({ session, branch_id }: Scope) {
  const { t } = useTranslation();
  const label = (key: string) => t("campaign." + key);
  const money = useMoney(session);
  const date = useTime(session);
  const owner = session.role === "owner";
  const q = useRead<Data>(path, 0, {
    csrf: session.csrf,
    body: JSON.stringify({ branch_id, action: "list" }),
  });
  const { write, busy, error } = useWrite(session.csrf);
  const [rules, edit] = useState(blank);
  const [review, show] = useState<Review>();
  const [fixture, setFixture] = useState("50,40,30,30,20");
  const [reason, setReason] = useState("claim");

  if (!q.data) return <Loading {...q} />;
  const data = q.data;
  const run = (action: string, item?: Item, extra?: object) =>
    write<Review>(
      path,
      { branch_id, action, id: item?.id, version: item?.version, ...extra },
      (result) => {
        show(result);

        if (action !== "review") q.refresh();
      },
    );
  const options = (keys: string[]) =>
    keys.map((key) => (
      <option key={key} value={key}>
        {label(key)}
      </option>
    ));
  const plan = (p: Plan) => (
    <div className="grid gap-1">
      <strong>
        {label("remaining")} · {money(p.remaining, data.currency)}
      </strong>
      {p.conflicts.map((c) => (
        <p key={c.slot}>
          {label("shortage")} · {c.slot + 1} / {c.rank} / {c.size}
        </p>
      ))}
      {Object.keys(p.ranks)
        .sort((a, b) => p.ranks[a] - p.ranks[b])
        .slice(0, 100)
        .map((id) => (
          <p key={id} className="break-all">
            {p.ranks[id]} · {id} · {p.scores[id]} ·{" "}
            {p.awards[id]?.map((i) => i + 1).join(", ")}
          </p>
        ))}
    </div>
  );
  return (
    <fieldset disabled={busy} aria-busy={busy} className="grid min-w-0 gap-4">
      <h2>{t("pos.campaigns")}</h2>
      <p className="break-all">
        {label("source")} · {data.host} · {data.zone} · {data.currency}
      </p>
      {data.held && <p role="alert">{t("pos.held")}</p>}
      <ErrorNotice error={error} />
      {owner && (
        <details className="panel">
          <summary>{label("restrictions")}</summary>
          {Object.entries(data.limits.layers).map(([level, layer]) => (
            <form
              className="grid gap-2 sm:grid-cols-2"
              key={level + layer.version}
              onSubmit={(e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget);
                const restrictions = Object.fromEntries(
                  Array.from(form.entries()).map(([k, v]) => [
                    k,
                    v === "inherit" ? null : v === "allow",
                  ]),
                );
                if (
                  window.confirm(label("restrictions") + " · " + label(level))
                )
                  void run("restrict", undefined, {
                    level,
                    version: layer.version,
                    restrictions,
                  });
              }}
            >
              <h3>
                {label(level)} · {layer.version}
              </h3>
              {["rankings", "challenges", "rewards"].map((k) => (
                <label key={k}>
                  {label(k)}
                  <select
                    name={k}
                    defaultValue={
                      layer.rules[k] == null
                        ? "inherit"
                        : layer.rules[k]
                          ? "allow"
                          : "deny"
                    }
                  >
                    {options(["inherit", "allow", "deny"])}
                  </select>
                </label>
              ))}
              <Button type="submit">{label("restrict")}</Button>
            </form>
          ))}
        </details>
      )}
      {Object.entries(data.limits.blocked).map(([key, level]) => (
        <p key={key}>
          {label(key)} · {label("deny")} · {label(level)}
        </p>
      ))}
      {owner && (
        <details className="panel">
          <summary>{label("editor")}</summary>
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run("draft", undefined, { rules });
            }}
          >
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              {["week", "month", "year"].map((period) => (
                <Button
                  key={period}
                  type="button"
                  disabled={!rules.start}
                  onClick={() => {
                    const end = new Date(rules.start);
                    if (period === "week") end.setUTCDate(end.getUTCDate() + 6);
                    if (period === "month")
                      end.setUTCMonth(end.getUTCMonth() + 1, 0);
                    if (period === "year") end.setUTCMonth(11, 31);
                    edit({ ...rules, end: end.toISOString().slice(0, 10) });
                  }}
                >
                  {label(period)}
                </Button>
              ))}
            </div>
            {(
              [
                "name",
                "start",
                "end",
                "budget",
                "cap",
                "sample",
                "grace",
              ] as const
            ).map((k) => (
              <label key={k}>
                {label(k)}
                <Input
                  required
                  type={
                    k === "name"
                      ? "text"
                      : k === "start" || k === "end"
                        ? "date"
                        : "number"
                  }
                  value={rules[k]}
                  onChange={(e) =>
                    edit({
                      ...rules,
                      [k]:
                        typeof rules[k] === "number"
                          ? Number(e.target.value)
                          : e.target.value,
                    })
                  }
                />
              </label>
            ))}
            {(["metric", "audience"] as const).map((k) => (
              <label key={k}>
                {label(k)}
                <select
                  value={rules[k]}
                  onChange={(e) => edit({ ...rules, [k]: e.target.value })}
                >
                  {options(
                    k === "metric" ? metrics : ["all", "inactive", "birthday"],
                  )}
                </select>
              </label>
            ))}
            {(["visible", "manual"] as const).map((k) => (
              <label key={k}>
                <input
                  type="checkbox"
                  checked={rules[k]}
                  onChange={(e) => edit({ ...rules, [k]: e.target.checked })}
                />{" "}
                {label(k)}
              </label>
            ))}
            <p>{label("terms")}</p>
            {rules.prizes.map((p, i) => {
              const update = (patch: Partial<Prize>) =>
                edit({
                  ...rules,
                  prizes: rules.prizes.map((v, j) =>
                    i === j ? { ...v, ...patch } : v,
                  ),
                });
              return (
                <div key={i} className="grid gap-2">
                  <label>
                    {label("reward")} {i + 1}
                    <select
                      required
                      value={p.reward}
                      onChange={(e) => update({ reward: e.target.value })}
                    >
                      {data.rewards.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {label("kind")}
                    <select
                      value={p.kind}
                      onChange={(e) => update({ kind: e.target.value })}
                    >
                      {options(["top", "place", "goal", "community"])}
                    </select>
                  </label>
                  {(["threshold", "cost"] as const).map((k) => (
                    <label key={k}>
                      {label(k)}
                      <Input
                        type="number"
                        min={1}
                        required
                        value={p[k]}
                        onChange={(e) =>
                          update({ [k]: Number(e.target.value) })
                        }
                      />
                    </label>
                  ))}
                  <Button
                    type="button"
                    onClick={() =>
                      edit({
                        ...rules,
                        prizes: rules.prizes.filter((_, j) => j !== i),
                      })
                    }
                  >
                    {label("remove")}
                  </Button>
                </div>
              );
            })}
            <Button
              type="button"
              disabled={!data.rewards.length || rules.prizes.length >= 8}
              onClick={() =>
                edit({
                  ...rules,
                  prizes: [
                    ...rules.prizes,
                    {
                      reward: data.rewards[0].id,
                      kind: "top",
                      threshold: 3,
                      cost: 100,
                    },
                  ],
                })
              }
            >
              {label("add")}
            </Button>
            <Button type="submit" variant="select">
              {label("draft")}
            </Button>
          </form>
        </details>
      )}
      {owner && (
        <label>
          {label("fixture")}
          <Input value={fixture} onChange={(e) => setFixture(e.target.value)} />
        </label>
      )}
      <label>
        {label("reason")}
        <select value={reason} onChange={(e) => setReason(e.target.value)}>
          {options([
            "claim",
            "return",
            "duplicate",
            "split",
            "conflict",
            "verified",
          ])}
        </select>
      </label>
      <Button
        onClick={() => {
          show(undefined);
          q.refresh();
        }}
      >
        {t("refresh")}
      </Button>
      {data.items.map((item) => {
        const r = item.rules;
        const current = review?.id === item.id ? review : undefined;
        const actions: Record<string, string[]> = {
          draft: ["simulate"],
          simulated: ["simulate", "approve"],
          active: ["pause", "close"],
          paused: ["resume"],
        };
        return (
          <section
            key={item.id}
            className="panel grid min-w-0 gap-3 break-words"
          >
            <h3 className="font-semibold">
              {r.name} · {label(item.state)} · {item.version}
            </h3>
            <p>
              {r.start} / {r.end} · {label(r.metric)} · {label(r.audience)} ·{" "}
              {money(r.budget, data.currency)} · {label("cap")} {r.cap} ·{" "}
              {label("grace")} {r.grace} · {label("program")} {item.program}
              {r.visible && " · " + label("visible")}
              {r.manual && " · " + label("manual")}
              {r.metric === "average" &&
                " · " + label("sample") + " " + r.sample}
            </p>
            {r.prizes.map((p, i) => (
              <p key={i}>
                {i + 1} · {p.reward} · {label(p.kind)} {p.threshold} ·{" "}
                {money(p.cost, data.currency)}
              </p>
            ))}
            <div className="flex flex-wrap gap-2">
              {["review", ...(owner ? (actions[item.state] ?? []) : [])].map(
                (action) => (
                  <Button
                    key={action}
                    onClick={() => {
                      if (
                        ["close", "approve"].includes(action) &&
                        !window.confirm(label(action) + " · " + r.name)
                      )
                        return;
                      void run(
                        action,
                        item,
                        action === "simulate"
                          ? {
                              fixture: fixture
                                ? fixture.split(",").map(Number)
                                : [],
                            }
                          : undefined,
                      );
                    }}
                  >
                    {label(action)}
                  </Button>
                ),
              )}
              {owner && (
                <Button onClick={() => edit(r)}>{label("copy")}</Button>
              )}
            </div>
            {current && (
              <div
                role="status"
                className="grid gap-2 [overflow-wrap:anywhere]"
              >
                {current.receipt}
                {current.claims?.map((claimant) => (
                  <Button
                    key={claimant}
                    className="h-auto whitespace-normal break-all"
                    onClick={() => run("resolve", item, { claimant, reason })}
                  >
                    {label("resolve")} · {claimant}
                  </Button>
                ))}
                {current.signals?.map((s) => (
                  <p key={s.id}>
                    {label("split")} · {s.id} · {s.tickets + 1}
                  </p>
                ))}
                {current.changed && <p>{label("changed")}</p>}
                {current.fixture && (
                  <>
                    {label("fixture")}
                    {plan(current.fixture)}
                  </>
                )}
                {current.plan && (
                  <>
                    {label("private")}
                    {plan(current.plan)}
                  </>
                )}
                {current.awards?.map((a) => (
                  <div key={a.id} className="grid gap-2">
                    {a.id} · {r.prizes[a.slot].reward} · {label(a.state)} ·{" "}
                    {date(a.expires)} · {a.receipt}
                    {a.state === "earned" && owner && (
                      <Button
                        onClick={() => run("issue", item, { award: a.id })}
                      >
                        {label("issue")}
                      </Button>
                    )}
                    {a.state === "available" && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          void run("deliver", item, {
                            award: a.id,
                            proof: new FormData(e.currentTarget).get("proof"),
                          });
                        }}
                      >
                        <label>
                          {label("proof")}
                          <Input required name="proof" autoComplete="off" />
                        </label>
                        <Button type="submit">{label("deliver")}</Button>
                      </form>
                    )}
                    {owner && !a.receipt && a.state !== "corrected" && (
                      <Button
                        onClick={() => {
                          if (window.confirm(label("correct")))
                            void run("correct", item, { award: a.id, reason });
                        }}
                      >
                        {label("correct")}
                      </Button>
                    )}
                  </div>
                ))}
                {current.events?.map((e, i) => (
                  <p key={i}>
                    {date(e.ts)} · {label(e.action)} · {e.subject}{" "}
                    {e.reason && label(e.reason)}
                  </p>
                ))}
                {current.events && (
                  <Button onClick={() => run("resolve", item, { reason })}>
                    {label("resolve")}
                  </Button>
                )}
              </div>
            )}
          </section>
        );
      })}
    </fieldset>
  );
}
