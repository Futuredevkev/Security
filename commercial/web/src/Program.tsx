import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Field } from "./Till";
import { Loading } from "./Common";
import { type Desk, useSaleRead, scopeOf, cents } from "./salesApi";

type Value = string | number | null | boolean | number[];
type Row = Record<string, Value>;
const sections = ["tiers", "promotions", "rewards"] as const;
type Group = (typeof sections)[number];
type Policy = {
  held: boolean;
  version: number;
  latest_version: number;
  latest_config?: Policy["config"];
  draft: boolean;
  start: number;
  host_branch_id: string;
  currency: string;
  timezone: string;
  config: { tiers: Row[]; promotions: Row[]; rewards: Row[] } & Record<
    string,
    Value | Row[]
  >;
};
type Draft = { config: Record<string, unknown>; amount: number };
export default function Program(desk: Desk) {
  const { t } = useTranslation();
  const q = useSaleRead<Policy>(scopeOf(desk), { action: "program" });
  if (!q.data) return <Loading {...q} />;
  return (
    <>
      <p className="break-all">
        {t("pos.host_branch_id")} · {q.data.host_branch_id} · {q.data.currency}{" "}
        · {q.data.timezone}
      </p>
      {q.data.held && <p role="status">{t("pos.held")}</p>}
      {q.data.latest_version !== q.data.version && (
        <p>
          {t(q.data.draft ? "pos.working" : "pos.scheduled")} ·{" "}
          {q.data.latest_version} ·{" "}
          {q.data.start ? new Date(q.data.start * 1000).toISOString() : null}
        </p>
      )}
      {desk.session.role === "owner" &&
        q.data.host_branch_id === desk.branch_id &&
        q.data.version > 0 && (
          <form
            className="panel grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              const enabled = !q.data?.held;
              if (window.confirm(t(enabled ? "pos.hold" : "pos.release")))
                desk.op.send({
                  action: "hold",
                  enabled,
                  reason: new FormData(e.currentTarget).get("reason"),
                });
            }}
          >
            <Field name="reason" />
            <Button>{t(q.data.held ? "pos.release" : "pos.hold")}</Button>
          </form>
        )}
      {(!q.data.host_branch_id || q.data.host_branch_id === desk.branch_id) && (
        <Editor
          desk={desk}
          policy={{ ...q.data, config: q.data.latest_config ?? q.data.config }}
        />
      )}
      <form
        className="panel grid gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (window.confirm(t("pos.shareHint")))
            desk.op.send({
              action: "share",
              host_branch_id: new FormData(e.currentTarget).get(
                "host_branch_id",
              ),
            });
        }}
      >
        <p>{t("pos.shareHint")}</p>
        <Field name="host_branch_id" pattern="[a-f0-9]{32}" />
        <Button>{t("pos.share")}</Button>
      </form>
    </>
  );
}

const fields = {
  tiers: ["name", "min_spend", "multiplier", "days", "grace_days"],
  promotions: [
    "id",
    "name",
    "start",
    "end",
    "weekdays",
    "priority",
    "exclusive",
    "multiplier",
    "bonus",
    "min_spend",
    "tier",
    "branch_id",
    "inactivity_days",
    "birthday",
    "sku",
  ],
  rewards: ["id", "name", "kind", "cost", "stock", "days", "tier"],
  base: [
    "name",
    "unit",
    "points",
    "rounding",
    "expiry_days",
    "limit",
    "daily_limit",
    "monthly_limit",
    "visit_points",
    "referral_points",
    "frequency",
    "frequency_points",
  ],
};
function Controls({
  group,
  values,
  prefix,
}: {
  group: Group | "base";
  values: Record<string, Value | Row[]>;
  prefix: string;
}) {
  const { t } = useTranslation();
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {fields[group].map((k) => {
        const name = prefix + k;
        const v = values[k];
        const fallback = String(v ?? "");
        const choices =
          k === "rounding"
            ? ["floor", "half_up"]
            : k === "kind"
              ? ["coupon", "product", "discount", "benefit"]
              : null;
        if (choices)
          return (
            <label key={k}>
              {t("pos." + k)}
              <select name={name} defaultValue={fallback}>
                {choices.map((x) => (
                  <option key={x} value={x}>
                    {t("pos." + x)}
                  </option>
                ))}
              </select>
            </label>
          );
        if (k === "exclusive" || k === "birthday")
          return (
            <label key={k} className="flex items-center">
              <input type="checkbox" name={name} defaultChecked={v === true} />
              {t("pos." + k)}
            </label>
          );
        if (k === "start" || k === "end")
          return (
            <Field
              key={k}
              title={k}
              name={name}
              type="datetime-local"
              step="1"
              defaultValue={
                v != null
                  ? new Date(Number(v) * 1000).toISOString().slice(0, 19)
                  : ""
              }
            />
          );
        if (k === "weekdays")
          return (
            <Field
              key={k}
              title={k}
              name={name}
              defaultValue={fallback || "1,2,3,4,5,6,7"}
              pattern="[1-7](,[1-7]){0,6}"
            />
          );
        if (["name", "id", "tier", "branch_id", "sku"].includes(k))
          return (
            <Field
              key={k}
              title={k}
              name={name}
              defaultValue={fallback}
              required={["name", "id"].includes(k)}
              pattern={
                k === "id"
                  ? "[A-Za-z0-9_\\-]{1,32}"
                  : k === "branch_id"
                    ? "[a-f0-9]{32}"
                    : undefined
              }
            />
          );
        if (k === "unit" || k === "min_spend")
          return (
            <Field
              key={k}
              title={k}
              name={name}
              decimal
              defaultValue={(Number(v ?? 0) / 100).toFixed(2)}
            />
          );
        return (
          <Field
            key={k}
            title={k}
            name={name}
            type="number"
            min={0}
            defaultValue={
              fallback ||
              (k === "multiplier"
                ? 10000
                : k === "days" && group === "rewards"
                  ? 30
                  : 0)
            }
          />
        );
      })}
    </div>
  );
}
function values(f: FormData, group: Group | "base", prefix: string) {
  return Object.fromEntries(
    fields[group].map((k) => {
      const raw = String(f.get(prefix + k) ?? "");
      const val = [
        "name",
        "tier",
        "id",
        "branch_id",
        "sku",
        "rounding",
        "kind",
      ].includes(k)
        ? raw || null
        : k === "exclusive" || k === "birthday"
          ? f.has(prefix + k)
          : k === "start" || k === "end"
            ? Date.parse(raw + "Z") / 1000
            : k === "weekdays"
              ? raw.split(",").map(Number)
              : k === "unit" || k === "min_spend"
                ? cents(raw)
                : Number(raw);
      return [k, val];
    }),
  );
}
function Editor({ desk, policy }: { desk: Desk; policy: Policy }) {
  const { t } = useTranslation();
  const [draft, simulate] = useState<Draft>();
  const [rows, setRows] = useState(() => ({
    tiers: policy.config.tiers.map((_, i) => String(i)),
    promotions: policy.config.promotions.map((_, i) => String(i)),
    rewards: policy.config.rewards.map((_, i) => String(i)),
  }));
  return (
    <form
      className="space-y-4"
      onChange={() => simulate(undefined)}
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const config: Record<string, unknown> = values(f, "base", "");
        for (const group of sections)
          config[group] = rows[group].map((i) => values(f, group, group + i));
        const intent = (e.nativeEvent as SubmitEvent).submitter?.getAttribute(
          "name",
        );
        if (intent === "publish" || intent === "draft") {
          if (intent === "draft" || window.confirm(t("pos.publishHint")))
            desk.op.send({
              action: "publish",
              draft: intent === "draft",
              start: f.get("effective")
                ? Date.parse(String(f.get("effective")) + "Z") / 1000
                : undefined,
              version: policy.latest_version ?? policy.version,
              config,
            });
        } else simulate({ config, amount: cents(String(f.get("amount"))) });
      }}
    >
      <section className="panel grid gap-3">
        <h2 className="text-lg font-semibold">
          {t("pos.program")} · {policy.version}
        </h2>
        <p>{t("pos.rulesHint")}</p>
        <Controls group="base" values={policy.config} prefix="" />
      </section>
      {sections.map((group) => (
        <section key={group} className="panel space-y-4">
          <h3 className="font-semibold">{t("pos." + group)}</h3>
          {rows[group].map((i) => (
            <div key={i} className="space-y-3 border-b pb-4">
              <Controls
                group={group}
                values={policy.config[group][Number(i)] ?? {}}
                prefix={group + i}
              />
              <Button
                type="button"
                onClick={() => {
                  simulate(undefined);
                  setRows({
                    ...rows,
                    [group]: rows[group].filter((id) => id !== i),
                  });
                }}
              >
                {t("pos.remove")}
              </Button>
            </div>
          ))}
          <Button
            type="button"
            disabled={
              rows[group].length >=
              { tiers: 10, promotions: 32, rewards: 50 }[group]
            }
            onClick={() => {
              simulate(undefined);
              setRows({
                ...rows,
                [group]: [...rows[group], crypto.randomUUID()],
              });
            }}
          >
            {t("pos.add")} · {t("pos." + group)}
          </Button>
        </section>
      ))}
      <section className="panel grid gap-3">
        <Field
          name="effective"
          title="start"
          type="datetime-local"
          required={false}
        />
        <Field name="amount" decimal defaultValue="100" />
        <Button>{t("pos.simulate")}</Button>
        {draft && <Simulation desk={desk} draft={draft} />}
      </section>
    </form>
  );
}
function Simulation({ desk, draft }: { desk: Desk; draft: Draft }) {
  const { t } = useTranslation();
  const q = useSaleRead<{
    points: number;
    detail: { promotions: string[]; rate: number; bonus: number };
  }>(scopeOf(desk), { action: "simulate", ...draft });
  if (!q.data) return <Loading {...q} />;
  const { detail, points } = q.data;
  return (
    <>
      <strong role="status">
        {points} {t("pos.points")}
      </strong>
      <p>
        {t("pos.promotions")} · {detail.promotions.join(", ") || t("empty")}
      </p>
      <p>
        {t("pos.multiplier")} · {detail.rate} · {t("pos.bonus")} ·{" "}
        {detail.bonus}
      </p>
      <Button name="draft">{t("pos.draft")}</Button>
      <Button variant="select" name="publish">
        {t("pos.publish")}
      </Button>
    </>
  );
}
