import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { type Desk, useSaleRead, scopeOf, useMoney } from "./salesApi";
import { Field, Correction } from "./Till";
import { Loading } from "./Common";
import { useTime } from "./Monitoring";

interface Account {
  member_id: string;
  active: boolean;
  balance: number;
  available: number;
  held: boolean;
  pending: number;
  debt: number;
  purchases: number;
  spend: number;
  tier: string | null;
  version: number;
  program_version: number;
  segmentation: boolean;
  rewards: {
    id: string;
    name: string;
    stock: number;
    cost: number;
    kind: string;
  }[];
  coupons: { id: string; name: string; expires: number }[];
  movements: { seq: number; kind: string; points: number; ts: number }[];
  next: number | null;
}
export default function Member(desk: Desk) {
  const { t } = useTranslation();
  const [code, select] = useState("");
  useEffect(() => {
    if (code) {
      const timer = setTimeout(() => select(""), 120000);
      return () => clearTimeout(timer);
    }
  }, [code]);
  if (code)
    return (
      <>
        <Button onClick={() => select("")}>{t("close")}</Button>
        <Summary desk={desk} code={code} />
      </>
    );
  return (
    <div className="panel grid max-w-lg gap-4">
      <form
        className="grid gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          select(String(new FormData(e.currentTarget).get("code")));
        }}
      >
        <Field
          name="code"
          type="password"
          maxLength={32}
          pattern="[a-fA-F0-9]{32}"
        />
        <Button variant="select">{t("pos.member")}</Button>
      </form>
      {desk.session.portal && (
        <Button onClick={() => desk.op.send({ action: "invite" })}>
          {t("pos.invite")}
        </Button>
      )}
    </div>
  );
}

function Summary({ desk, code }: { desk: Desk; code: string }) {
  const { t } = useTranslation();
  const { session, op, register_id } = desk;
  const time = useTime(session);
  const money = useMoney(session);
  const [before, setBefore] = useState<number>();

  const q = useSaleRead<Account & { customer_id: string; name: string }>(
    scopeOf(desk),
    { action: "account", code, before },
  );
  if (!q.data) return <Loading {...q} />;
  const { customer_id, name } = q.data;
  const a = q.data;
  const admin = ["owner", "admin"].includes(session.role);
  return (
    <>
      <section className="panel grid gap-3 [overflow-wrap:anywhere]">
        <h2 className="text-xl font-semibold">{name}</h2>
        <p>{customer_id}</p>
        {session.role !== "cashier" && (
          <div className="flex flex-wrap gap-3">
            {(session.portal ? ["activate", "physical"] : ["physical"]).map(
              (action) => (
                <Button
                  key={action}
                  onClick={() => {
                    if (window.confirm(t("pos.verified") + " · " + name))
                      op.send({ action, customer_id });
                  }}
                >
                  {t("pos." + action)}
                </Button>
              ),
            )}
          </div>
        )}
      </section>
      {!a ? (
        <Loading {...q} />
      ) : !a.version ? (
        <section className="panel space-y-4">
          {["join", ...(admin ? ["link"] : [])].map((action) => (
            <form
              className="grid gap-3"
              key={action}
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                op.send({
                  action,
                  code,
                  segmentation: f.has("segment"),
                  consent: true,
                  ...(action === "join"
                    ? { referrer_id: f.get("referrer_id") || undefined }
                    : {
                        host_branch_id: f.get("host_branch_id"),
                        host_customer_id: f.get("host_customer_id"),
                      }),
                });
              }}
            >
              <h3 className="font-semibold">{t("pos." + action)}</h3>
              {action === "join" ? (
                <Field
                  name="referrer_id"
                  pattern="[a-f0-9]{32}"
                  required={false}
                />
              ) : (
                <>
                  <Field name="host_branch_id" pattern="[a-f0-9]{32}" />
                  <Field name="host_customer_id" pattern="[a-f0-9]{32}" />
                </>
              )}
              <label className="flex">
                <input type="checkbox" required />
                {t(action === "link" ? "pos.linked" : "pos.consent")}
              </label>
              <label className="flex">
                <input name="segment" type="checkbox" />
                {t("pos.segment")}
              </label>
              <Button variant="select">{t("pos." + action)}</Button>
            </form>
          ))}
        </section>
      ) : (
        <>
          <div className="panel grid gap-3">
            <strong className="text-xl">
              {a.available} {t("pos.points")} · {a.tier}
              {a.held && (
                <span className="block">
                  {t("pos.held")} · {t("pos.pending")} · {a.pending}
                </span>
              )}
            </strong>
            <p>
              {t("pos.debt")} · {a.debt}
            </p>
            {session.role !== "cashier" && (
              <>
                <p>
                  {t("pos.spend")} · {money(a.spend)} · {a.purchases}{" "}
                  {t("pos.tickets")}
                </p>
                <Button
                  onClick={() => {
                    if (window.confirm(t("pos.verified") + " · " + name))
                      op.send({
                        action: "segment",
                        code,
                        segmentation: !a.segmentation,
                      });
                  }}
                >
                  {t(a.segmentation ? "pos.withdrawSegment" : "pos.segment")}
                </Button>
                {register_id && (
                  <details>
                    <summary className="cursor-pointer">
                      {t("pos.adjust")}
                    </summary>
                    <Correction
                      desk={desk}
                      target={customer_id}
                      mode="adjust"
                    />
                  </details>
                )}
              </>
            )}
          </div>
          <section className="grid gap-3 md:grid-cols-2">
            {[...a.rewards, ...a.coupons].map((item) => {
              const reward = "cost" in item;
              return (
                <form
                  key={item.id}
                  className="panel grid gap-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (
                      window.confirm(
                        name +
                          " · " +
                          item.name +
                          " · " +
                          (reward
                            ? item.cost + " " + t("pos.points")
                            : t("pos.use")),
                      )
                    )
                      op.send({
                        action: reward ? "redeem" : "use",
                        code,
                        authorization: new FormData(e.currentTarget).get(
                          "authorization",
                        ),
                        ...(reward
                          ? {
                              reward_id: item.id,
                              version: a.version,
                              program_version: a.program_version,
                            }
                          : { coupon_id: item.id }),
                      });
                  }}
                >
                  <strong>
                    {item.name} ·{" "}
                    {reward
                      ? item.cost + " " + t("pos.points")
                      : time(item.expires)}
                  </strong>
                  <p className="break-all">
                    {t("client.register")} · {register_id}
                  </p>
                  <Field
                    name="authorization"
                    type="password"
                    maxLength={32}
                    pattern="[a-fA-F0-9]{32}"
                  />
                  <Button
                    variant="select"
                    disabled={
                      !register_id ||
                      a.held ||
                      (reward && (!item.stock || item.cost > a.available))
                    }
                  >
                    {t(reward ? "pos.redeem" : "pos.use")}
                  </Button>
                </form>
              );
            })}
          </section>
          {session.role !== "cashier" && (
            <section className="panel space-y-3">
              {a.movements.map((row) => (
                <p key={row.seq}>
                  {time(row.ts)} · {t(["pos." + row.kind, "pos.operation"])} ·{" "}
                  {row.points}
                </p>
              ))}
              <Button disabled={!before} onClick={() => setBefore(undefined)}>
                {t("first")}
              </Button>
              <Button
                disabled={!a.next}
                onClick={() => setBefore(a.next ?? undefined)}
              >
                {t("next")}
              </Button>
            </section>
          )}
        </>
      )}
    </>
  );
}
