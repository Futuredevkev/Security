import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { ErrorNotice, Loading } from "./Common";
import { RehearsalNotice } from "./Readiness";
import { useRead, useWrite, type Session } from "./api";
import { useTime } from "./Monitoring";
import { useMoney } from "./salesApi";

type ClaimableSale = {
  id: string;
  ts: number;
  amount: number;
  currency: string;
  reference: string;
};
type Goal = {
  shift: string;
  badge: string;
  worker: string;
  hours: number;
  target: number;
  closed: boolean;
  revoked: boolean;
  star: boolean;
  count: number;
  state: string;
  claimable?: ClaimableSale[];
  events: {
    action: string;
    ts: number;
    sale: string | null;
    refunded: number | null;
    reason: string | null;
  }[];
};
export default function Team({
  session,
  branch_id,
  register_id,
}: {
  session: Session;
  branch_id: string;
  register_id: string;
}) {
  const { t } = useTranslation();
  const time = useTime(session);
  const money = useMoney(session);
  const [before, page] = useState<string>();
  const scope = { branch_id, register_id };
  const q = useRead<{
    current: { id: string; actor_id: string } | null;
    items: Goal[];
    staff_names?: Record<string, string>;
    next: string | null;
  }>("team/read", 0, {
    body: JSON.stringify({ ...scope, before }),
    csrf: session.csrf,
  });
  const { write, error, busy } = useWrite(session.csrf);
  function send(id: string, action: string, fields: object = {}) {
    void write("team/write", { ...scope, shift: id, action, ...fields }, () =>
      q.refresh(),
    );
  }
  if (!q.data) return <Loading {...q} />;
  const { items, next, current, staff_names } = q.data;
  const staffLabel = (uid: string) =>
    staff_names?.[uid] ? `${staff_names[uid]} (${uid.slice(0, 8)})` : uid;
  const shift = current?.id;
  const worker = session.role === "cashier";
  return (
    <fieldset
      disabled={busy}
      aria-busy={busy}
      className="min-w-0 space-y-4 break-words"
    >
      <legend className="font-semibold">{t("pos.team")}</legend>
      <RehearsalNotice session={session} feature="team" />
      <p>{t("team.notice")}</p>
      <Button onClick={q.refresh}>{t("team.refresh")}</Button>
      <ErrorNotice error={error} />
      {session.role === "manager" &&
        shift &&
        !before &&
        !items.some((g) => g.shift === shift) && (
          <form
            className="panel grid gap-3"
            onSubmit={(e) => {
              e.preventDefault();
              const data = new FormData(e.currentTarget);
              send(shift, "offer", {
                hours: Number(data.get("hours")),
                rate: Number(data.get("rate")),
              });
            }}
          >
            <p>{t("team.review")}</p>
            <p className="break-all">
              {t("pos.actor")} ·{" "}
              {current?.actor_id ? staffLabel(current.actor_id) : ""}
            </p>
            <label>
              {t("team.hours")}
              <Input type="number" min={1} max={12} required name="hours" />
            </label>
            <label>
              {t("team.rate")}
              <Input type="number" min={1} max={5} required name="rate" />
            </label>
            <Button type="submit">{t("team.offer")}</Button>
          </form>
        )}
      {!items.length && <p role="status">{t("team.empty")}</p>}
      {items.map((g) => (
        <section
          className="panel grid min-w-0 gap-3 [overflow-wrap:anywhere]"
          key={g.badge}
        >
          <h3>
            {t("team.badge")} · {g.badge} · {t("pos.actor")} ·{" "}
            {staffLabel(g.worker)}
          </h3>
          <p role="status">
            {t("team.hours")} · {g.hours} | {t("team.progress")} · {g.count} /{" "}
            {g.target} ·{" "}
            {t(
              "team." + (g.revoked ? "revoked" : g.closed ? "closed" : "open"),
            )}{" "}
            · {t("team.event." + g.state)} {g.star && t("team.star")}
          </p>
          <details>
            <summary>{t("team.history")}</summary>
            <ol>
              {g.events.map((e, i) => (
                <li key={i}>
                  {time(e.ts)} · {t("team.event." + e.action)}{" "}
                  {e.reason && t("team." + e.reason)} {e.sale}{" "}
                  {e.refunded ? t("team.returned") : null}
                </li>
              ))}
            </ol>
          </details>
          {!g.revoked && worker && !g.closed && g.state === "offer" && (
            <div className="flex flex-wrap gap-2">
              {["accept", "decline"].map((a) => (
                <Button key={a} onClick={() => send(g.shift, a)}>
                  {t("team." + a)}
                </Button>
              ))}
            </div>
          )}
          {!g.revoked &&
            worker &&
            g.state === "accept" &&
            (g.closed ? (
              <form
                className="grid gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  send(g.shift, "appeal", {
                    reason: new FormData(e.currentTarget).get("reason"),
                  });
                }}
              >
                <label>
                  {t("team.reason")}
                  <select name="reason">
                    {["opportunity", "credit", "returns"].map((r) => (
                      <option key={r} value={r}>
                        {t("team." + r)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button type="submit">{t("team.appeal")}</Button>
              </form>
            ) : (
              <ClaimForm
                claimable={g.claimable ?? []}
                time={time}
                money={money}
                onClaim={(sale) => send(g.shift, "claim", { sale })}
              />
            ))}
          {session.role === "owner" && g.state === "appeal" && (
            <div className="flex flex-wrap gap-2">
              {["grant", "uphold"].map((a) => (
                <Button
                  key={a}
                  onClick={() =>
                    send(g.shift, a, {
                      reason: a === "grant" ? "exception" : "verified",
                    })
                  }
                >
                  {t("team." + a)}
                </Button>
              ))}
            </div>
          )}
        </section>
      ))}
      {before && (
        <Button onClick={() => page(undefined)}>{t("team.latest")}</Button>
      )}
      {next && <Button onClick={() => page(next)}>{t("team.older")}</Button>}
    </fieldset>
  );
}

function ClaimForm({
  claimable,
  time,
  money,
  onClaim,
}: {
  claimable: ClaimableSale[];
  time: (ts: number) => string;
  money: (amount: number, currency: string) => string;
  onClaim: (sale: string) => void;
}) {
  const { t } = useTranslation();
  const [sale, setSale] = useState("");
  return (
    <form
      className="grid gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        onClaim(sale);
        setSale("");
      }}
    >
      {claimable.length > 0 ? (
        <label>
          {t("team.pickSale")}
          <select
            value={claimable.some((s) => s.id === sale) ? sale : ""}
            onChange={(e) => setSale(e.target.value)}
          >
            <option value="">{t("team.pickSalePlaceholder")}</option>
            {claimable.map((s) => (
              <option key={s.id} value={s.id}>
                {time(s.ts)} · {money(s.amount, s.currency)}
                {s.reference ? ` · ${s.reference}` : ""} · {s.id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p className="text-sm text-muted-foreground">{t("team.noClaimable")}</p>
      )}
      <label>
        {t("team.sale")}
        <Input
          required
          name="sale"
          value={sale}
          onChange={(e) => setSale(e.target.value)}
          autoComplete="off"
          pattern="[0-9a-f]{32}"
        />
      </label>
      <Button type="submit">{t("team.claim")}</Button>
    </form>
  );
}
