import { useTranslation } from "react-i18next";
import { Input } from "@ui/input";
import { Button } from "@ui/button";

export const features = [
  "hours",
  "ranking",
  "commission",
  "challenge",
  "group",
  "catalog",
  "recognition",
];
export type Send = (action: string, fields?: object) => void;
export type Layers = Record<string, { version: number; blocked: string[] }>;
const amounts = {
  target: 100000,
  rate: 0,
  threshold: 0,
  upper: 0,
  fixed: 0,
  cap: 0,
  group_target: 100000,
  bonus: 0,
  budget: 0,
  points: 10,
};
const kinds = ["voucher", "product", "experience", "discount", "other"];
export function IncentiveEditor({
  send,
  layers,
  owner,
}: {
  send: Send;
  layers: Layers;
  owner: boolean;
}) {
  const { t } = useTranslation();
  const label = (key: string) => t("trial." + key);
  const switches = (name: string, blocked: string[] = []) =>
    features.map((f) => (
      <label key={f} className="block">
        <input
          type="checkbox"
          name={name}
          value={f}
          defaultChecked={blocked.includes(f)}
        />{" "}
        {label(f)}
      </label>
    ));
  if (owner)
    return (
      <details>
        <summary>{label("restrict")}</summary>
        <p>{label("deny")}</p>
        {Object.entries(layers).map(([level, l]) => (
          <form
            key={level + l.version}
            onSubmit={(e) => {
              e.preventDefault();
              send("restrict", {
                level,
                version: l.version,
                blocked: new FormData(e.currentTarget).getAll("blocked"),
              });
            }}
          >
            <h3 className="font-semibold">
              {label(level)} · {l.version}
            </h3>
            {switches("blocked", l.blocked)}
            <Button type="submit">{label("restrict")}</Button>
          </form>
        ))}
      </details>
    );
  return (
    <details>
      <summary>{label("draft")}</summary>
      <p>{label("units")}</p>
      <form
        className="grid gap-3 sm:grid-cols-2"
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          const list = (k: string) =>
            String(form.get(k))
              .split(/[,\s]+/)
              .filter(Boolean);
          const numbers = (keys: string[]) =>
            Object.fromEntries(keys.map((k) => [k, Number(form.get(k))]));
          const catalog = kinds.flatMap((kind) =>
            form.get(kind)
              ? [
                  {
                    kind,
                    code: form.get(kind),
                    ...Object.fromEntries(
                      ["price", "stock", "limit", "days"].map((k) => [
                        k,
                        Number(form.get(kind + k)),
                      ]),
                    ),
                  },
                ]
              : [],
          );
          send("draft", {
            rules: {
              name: form.get("name"),
              start: form.get("start"),
              cycle: form.get("cycle"),
              members: list("members"),
              features: form.getAll("features"),
              category: list("category"),
              stack: form.has("stack"),
              catalog,
              ...numbers(Object.keys(amounts)),
            },
          });
        }}
      >
        <label>
          {label("name")}
          <Input name="name" required />
        </label>
        <label>
          {label("members")}
          <Input name="members" required />
        </label>
        <label>
          {label("start")}
          <Input name="start" type="date" required />
        </label>
        <label>
          {label("cycle")}
          <select name="cycle">
            {["daily", "weekly", "monthly"].map((k) => (
              <option key={k} value={k}>
                {label(k)}
              </option>
            ))}
          </select>
        </label>
        <div>{switches("features")}</div>
        <div>
          <label>
            {label("category")}
            <Input name="category" />
          </label>
          <label>
            <input type="checkbox" name="stack" /> {label("stack")}
          </label>
        </div>
        {Object.entries(amounts).map(([k, v]) => (
          <label key={k}>
            {label(k)}
            <Input name={k} type="number" min={0} defaultValue={v} required />
          </label>
        ))}
        {kinds.map((kind) => (
          <details key={kind}>
            <summary>{label(kind)}</summary>
            <label>
              {label("code")}
              <Input name={kind} />
            </label>
            {["price", "stock", "limit", "days"].map((k) => (
              <label key={k}>
                {label(k === "days" ? "expiry" : k)}
                <Input name={kind + k} type="number" min={1} defaultValue={1} />
              </label>
            ))}
          </details>
        ))}
        <Button type="submit">{label("draft")}</Button>
      </form>
    </details>
  );
}
