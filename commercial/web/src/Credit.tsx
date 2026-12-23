import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Input } from "@ui/input";
export type Credit = { mode: string; shares: Record<string, number> };
export type Order = {
  id: string;
  version: number;
  creator: string;
  state: string;
  expires: number;
  mine: boolean;
  available: boolean;
  sale?: string;
  lease_policy: string;
  return_reason?: string;
  returned_at?: number;
  creator_active?: boolean;
  draft: {
    currency: string;
    credit: Credit;
    items: { sku: string; amount: number; quantity: number }[];
    note: string;
    identify: boolean;
  };
};

export function readCredit(f: FormData): Credit {
  const mode = String(f.get("mode"));
  const shares: Record<string, number> = {};
  for (const [i, id] of f.getAll("person").entries()) {
    shares[String(id)] =
      mode === "individual" ? 10000 : Number(f.getAll("bp")[i]);
  }
  if (Object.keys(shares).length !== f.getAll("person").length)
    return { mode, shares: {} };
  return { mode, shares };
}
export function CreditFields({ initial }: { initial?: Credit }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState(initial?.mode ?? "none");
  const people = Object.entries(initial?.shares ?? {});
  const [count, setCount] = useState(Math.max(2, people.length));
  return (
    <div className="grid gap-2">
      <label>
        {t("orders.credit")}
        <select
          name="mode"
          value={mode}
          onChange={(e) => setMode(e.target.value)}
        >
          {["none", "individual", "shared", "collective", "pending"].map(
            (k) => (
              <option key={k} value={k}>
                {t("orders." + k)}
              </option>
            ),
          )}
        </select>
      </label>
      {mode === "shared" && (
        <label>
          {t("orders.people")}
          <select
            value={count}
            onChange={(e) => setCount(Number(e.target.value))}
          >
            {[2, 3, 4, 5, 6, 7, 8].map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
      )}
      {Array.from(
        { length: mode === "shared" ? count : mode === "individual" ? 1 : 0 },
        (_, i) => (
          <div key={i}>
            <label>
              {t("orders.person")} {i + 1}
              <Input
                required
                name="person"
                pattern="[0-9a-f]{32}"
                defaultValue={people[i]?.[0]}
              />
            </label>
            {mode === "shared" && (
              <label>
                {t("orders.bp")}
                <Input
                  required
                  name="bp"
                  type="number"
                  min={1}
                  max={9999}
                  defaultValue={
                    initial?.mode === "shared" ? people[i]?.[1] : undefined
                  }
                />
              </label>
            )}
          </div>
        ),
      )}
    </div>
  );
}
