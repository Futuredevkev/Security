import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { ErrorNotice } from "./Common";
import { Field } from "./Till";
import { type Command, cents } from "./salesApi";
import { CreditFields, readCredit, type Order } from "./Credit";
import { confirmAction } from "./Confirm";
type Run = (body: Command) => Promise<void>;
type Rules = {
  orders?: boolean | null;
  attribution?: boolean | null;
  discount?: number | null;
  prices: Record<string, number>;
};
export type Policy = Rules & {
  stamp: string;
  origins: Record<string, string>;
  layers?: Record<string, { rules: Rules; version: number }>;
};
export function Editor({
  policy,
  currency,
  run,
  initial,
  user,
  customers,
  close,
}: {
  policy: Policy;
  currency: string;
  run: Run;
  initial: Order | null;
  user: string;
  customers: boolean;
  close: () => void;
}) {
  const { t } = useTranslation();
  const [lines, setLines] = useState(initial?.draft.items.length ?? 1);
  const [formError, setFormError] = useState("");
  return (
    <form
      autoComplete="off"
      className="panel grid gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        setFormError("");
        const f = new FormData(e.currentTarget);
        let items: {
          sku: FormDataEntryValue | null;
          quantity: number;
          amount: number;
        }[];
        try {
          items = Array.from({ length: lines }, (_, i) => ({
            sku: f.get("sku" + i),
            quantity: Number(f.get("qty" + i)),
            amount: cents(String(f.get("line" + i))),
          }));
        } catch {
          setFormError("invalid_input");
          return;
        }
        run({
          action: "save",
          id: initial?.id,
          version: initial?.version,
          draft: {
            currency,
            items,
            note: f.get("note"),
            identify: f.has("identify"),
            credit: policy.attribution ? readCredit(f) : { mode: "none" },
          },
        });
      }}
    >
      <ErrorNotice error={formError} />
      <p role="status">{t("orders.local")}</p>
      <p>
        {currency} ·{" "}
        {Object.keys(policy.prices).length
          ? Object.entries(policy.prices)
              .map(([k, n]) => k + " " + (n / 100).toFixed(2))
              .join(" · ")
          : t("orders.manual")}
      </p>
      {Array.from({ length: lines }, (_, i) => {
        const x = initial?.draft.items[i];
        return (
          <div className="grid gap-2 sm:grid-cols-3" key={i}>
            <Field
              name={"sku" + i}
              title="sku"
              maxLength={48}
              pattern="[A-Za-z0-9_.\-]{1,48}"
              defaultValue={x?.sku}
            />
            <Field
              name={"qty" + i}
              title="quantity"
              type="number"
              min="1"
              max="100000"
              defaultValue={x?.quantity ?? 1}
            />
            <Field
              name={"line" + i}
              title="line"
              decimal
              defaultValue={x ? (x.amount / 100).toFixed(2) : undefined}
            />
          </div>
        );
      })}
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          disabled={lines >= 48}
          onClick={() => setLines(lines + 1)}
        >
          {t("pos.addItem")}
        </Button>
        <Button
          type="button"
          disabled={lines === 1}
          onClick={() => setLines(lines - 1)}
        >
          {t("pos.removeItem")}
        </Button>
      </div>
      <label>
        {t("orders.note")}
        <select name="note" defaultValue={initial?.draft.note}>
          {["", "gift", "pickup", "delivery"].map((k) => (
            <option key={k} value={k}>
              {t("orders." + (k || "none"))}
            </option>
          ))}
        </select>
      </label>
      {customers && (
        <label>
          <input
            type="checkbox"
            name="identify"
            defaultChecked={initial?.draft.identify}
          />
          {t("orders.identify")}
        </label>
      )}
      {policy.attribution && (
        <CreditFields
          initial={
            initial?.draft.credit ?? {
              mode: "individual",
              shares: { [user]: 10000 },
            }
          }
        />
      )}
      <Button variant="select">{t("save")}</Button>
      <Button type="button" onClick={close}>
        {t("cancel")}
      </Button>
    </form>
  );
}

export function Settings({ policy, run }: { policy: Policy; run: Run }) {
  const { t } = useTranslation();
  const [level, setLevel] = useState("branch");
  const layer = policy.layers?.[level];
  if (!layer) return null;
  const flags = ["orders", "attribution"] as const;
  return (
    <details className="panel">
      <summary>{t("orders.policy")}</summary>
      {flags.map((k) => (
        <p key={k}>
          {t("orders." + k)} · {t(policy[k] ? "orders.on" : "orders.off")} ·{" "}
          {t("orders." + (policy.origins[k] ?? "inherit"))}
        </p>
      ))}
      <label>
        {t("orders.level")}
        <select value={level} onChange={(e) => setLevel(e.target.value)}>
          {Object.keys(policy.layers ?? {}).map((k) => (
            <option key={k} value={k}>
              {t("orders." + k)}
            </option>
          ))}
        </select>
      </label>
      <form
        key={level}
        className="grid gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          const prices: Record<string, number> = Object.create(null);
          for (const line of String(f.get("prices") ?? "")
            .split("\n")
            .map((entry) => entry.trim())
            .filter(Boolean)) {
            const [sku, value, ...extra] = line.split(/\s+/);
            prices[sku] =
              extra.length || sku in prices || !/^[0-9]+$/.test(value)
                ? 0
                : Number(value);
          }
          const rules = {
            ...Object.fromEntries(
              flags.map((k) => [
                k,
                f.get(k) === "inherit" ? null : f.get(k) === "on",
              ]),
            ),
            prices,
            discount: f.get("discount") ? Number(f.get("discount")) : null,
          };
          const layers = Object.entries(policy.layers ?? {}).map(
            ([name, item]) => (name === level ? (rules as Rules) : item.rules),
          );
          const effective = flags.map((k) => {
            const values = layers.map((r) => r[k]);
            return (
              t("orders." + k) +
              " · " +
              t(
                values.includes(true) && !values.includes(false)
                  ? "orders.on"
                  : "orders.off",
              )
            );
          });
          const limits = layers.flatMap((r) =>
            r.discount == null ? [] : [r.discount],
          );
          const catalog = level === "branch" ? prices : policy.prices;
          const sample = Object.keys(catalog).length
            ? catalog.A && catalog.B
              ? ((catalog.A * 2 + catalog.B) / 100).toFixed(2)
              : t("orders.off")
            : t("orders.manual");
          if (
            await confirmAction(
              [
                t("orders.approve"),
                ...effective,
                t("orders.discount") +
                  " · " +
                  (limits.length ? Math.min(...limits) : 0),
                t("orders.fixture") + " · " + sample,
                t("orders.budget"),
              ].join("\n"),
            )
          )
            run({
              action: "configure",
              version: layer.version,
              level,
              rules,
              stamp: policy.stamp,
            });
        }}
      >
        {flags.map((k) => (
          <label key={k}>
            {t("orders." + k)}
            <select
              name={k}
              defaultValue={
                layer.rules[k] == null
                  ? "inherit"
                  : layer.rules[k]
                    ? "on"
                    : "off"
              }
            >
              {["inherit", "on", "off"].map((v) => (
                <option key={v} value={v}>
                  {t("orders." + v)}
                </option>
              ))}
            </select>
          </label>
        ))}
        <label>
          {t("orders.discount")}
          <Input
            name="discount"
            type="number"
            min="0"
            max="10000"
            defaultValue={layer.rules.discount ?? ""}
          />
        </label>
        {level === "branch" && (
          <label>
            {t("orders.prices")}
            <textarea
              name="prices"
              defaultValue={Object.entries(layer.rules.prices ?? {})
                .map(([k, n]) => k + " " + n)
                .join("\n")}
            />
          </label>
        )}
        <Button>
          {t("orders.approve")} · v{layer.version + 1}
        </Button>
      </form>
      {policy.attribution && (
        <form
          className="mt-4 grid gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            run({
              action: "map",
              external: f.get("external"),
              id: f.get("id") || null,
            });
          }}
        >
          <label>
            {t("orders.external")}
            <Input name="external" required />
          </label>
          <label>
            {t("orders.person")}
            <Input name="id" pattern="[a-f0-9]{32}" />
          </label>
          <Button>{t("orders.mapping")}</Button>
        </form>
      )}
    </details>
  );
}
