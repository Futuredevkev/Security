import { useEffect, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { useWrite, useRead } from "./api";
import { Loading, ErrorNotice } from "./Common";
import { Purchase } from "./Till";
import { type Desk, type Command, type Scope, useMoney } from "./salesApi";
import { CreditFields, readCredit, type Order, type Credit } from "./Credit";
import { useTime } from "./Monitoring";

import { Editor, Settings, type Policy } from "./OrderForms";
type Data = {
  mine: string[];
  reviews: string[];
  policy: Policy;
  items: Order[];
  operate: boolean;
  currency: string;
};
type Evidence = {
  version: number;
  actor: string;
  ts: number;
  action: string;
  evidence: {
    credit: Credit;
    source: string;
    responses: Record<string, string>;
    creator?: string;
    cashier: string;
    versions: Record<string, number>;
    reason?: string;
    allocated: Record<string, number>;
  };
};
type Run = (body: Command) => Promise<void>;
const path = "sales/orders";
export default function Orders({
  session,
  branch_id,
  register_id,
  op,
}: Scope & { op?: Desk["op"] }) {
  const { t } = useTranslation();
  const money = useMoney(session);
  const time = useTime(session);
  const scope = { branch_id, register_id };
  const q = useRead<Data>(path, 0, {
    csrf: session.csrf,
    body: JSON.stringify({ ...scope, action: "list" }),
  });
  const [error, fail] = useState("");
  const { busy, write, error: transport } = useWrite(session.csrf);
  const [token, setToken] = useState("");
  const [edit, setEdit] = useState<Order | null>();
  const [review, setReview] = useState<{
    id: string;
    events: Evidence[];
    remaining: number;
    currency: string;
  }>();
  const [saved, setSaved] = useState(false);
  const seller = session.role === "seller";

  useEffect(() => {
    if (!token) return;
    const timer = setTimeout(() => setToken(""), 300000);
    return () => clearTimeout(timer);
  }, [token]);
  useEffect(() => {
    if (edit === undefined) return;
    const timer = setTimeout(() => setEdit(undefined), 900000);
    return () => clearTimeout(timer);
  }, [edit]);
  const run: Run = async (body) => {
    fail("");
    setSaved(false);
    await write<{
      token?: string;
      denied?: boolean;
      events?: Evidence[];
      remaining: number;
      currency: string;
    }>(path, { ...scope, ...body }, (data) => {
      if (data.denied) {
        fail("conflict");
        return;
      }
      setReview(
        data.events
          ? {
              id: String(body.id),
              events: data.events,
              remaining: data.remaining,
              currency: data.currency,
            }
          : undefined,
      );
      if (!data.events) {
        setEdit(undefined);
        setToken(data.token ?? "");
        setSaved(true);
        q.refresh();
      }
    });
  };
  if (!q.data) return <Loading {...q} />;
  const { policy, items, currency, operate } = q.data;
  return (
    <fieldset
      className="grid min-w-0 gap-4 break-words"
      disabled={busy}
      aria-busy={busy}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="mr-auto font-semibold">{t("pos.orders")}</h2>
        <Button
          disabled={edit !== undefined}
          onClick={() => {
            setToken("");
            setReview(undefined);
            q.refresh();
          }}
        >
          {t("refresh")}
        </Button>
      </div>
      <ErrorNotice error={error || transport} />
      {saved && <p role="status">{t("saved")}</p>}
      {seller && (
        <code className="break-all">
          {t("orders.person")} · {session.id}
        </code>
      )}
      {session.role === "owner" && <Settings policy={policy} run={run} />}
      {token && (
        <div className="panel grid gap-2">
          <QRCodeSVG title={t("orders.token")} value={token} marginSize={4} />
          <code>{token}</code>
          <p>{t("orders.transient")}</p>
        </div>
      )}
      {seller && policy.orders && edit === undefined && (
        <Button variant="select" onClick={() => setEdit(null)}>
          {t("orders.new")}
        </Button>
      )}
      {seller && edit !== undefined && (
        <Editor
          {...{
            policy,
            currency,
            run,
            initial: edit,
            user: session.id,
            customers: !!session.customers,
            close: () => setEdit(undefined),
          }}
        />
      )}
      {operate && policy.orders && (
        <form
          className="panel grid gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            run({
              action: "claim",
              token: new FormData(e.currentTarget).get("token"),
            });
          }}
        >
          <label>
            {t("orders.token")}
            <Input
              name="token"
              autoComplete="off"
              pattern="O-[A-F0-9]{16}"
              required
            />
          </label>
          <Button>{t("orders.claim")}</Button>
        </form>
      )}
      {!policy.orders && <p>{t("orders.off")}</p>}
      {items.map((row) => {
        const { id, version, draft, state } = row;
        const credit = draft.credit;
        const active =
          ["draft", "returned", "sent"].includes(state) ||
          (state === "taken" && row.available);
        const button = (action: string) => (
          <Button onClick={() => run({ id, version, action })}>
            {t("orders." + action)}
          </Button>
        );
        return (
          <article className="panel grid min-w-0 gap-3 break-all" key={id}>
            <strong>
              {t("orders." + state)} ·{" "}
              {money(
                draft.items.reduce((n, x) => n + x.amount, 0),
                draft.currency,
              )}
            </strong>
            <code>
              {id} · v{version} · {time(row.expires)}
            </code>
            <p>
              {t("orders.creator")} · {row.creator}
            </p>
            <p>
              {t("orders." + credit.mode)}{" "}
              {Object.entries(credit.shares)
                .map(([person, bp]) => person + " " + bp / 100 + "%")
                .join(" · ")}
            </p>
            {draft.items.map((x, i) => (
              <p key={i}>
                {x.sku} × {x.quantity} · {money(x.amount, draft.currency)}
              </p>
            ))}
            {!seller && (
              <p>
                {Object.keys(policy.prices).length
                  ? draft.items
                      .map(
                        (x) =>
                          x.sku +
                          " × " +
                          (policy.prices[x.sku]
                            ? money(policy.prices[x.sku], currency)
                            : t("unknown")),
                      )
                      .join(" · ")
                  : t("orders.manual")}
              </p>
            )}
            {draft.note && <p>{t("orders." + draft.note)}</p>}
            {draft.identify && <p>{t("orders.identify")}</p>}
            <div className="flex flex-wrap gap-2">
              {seller && active && edit === undefined && (
                <>
                  {policy.orders && (
                    <>
                      <Button onClick={() => setEdit(row)}>
                        {t("orders.edit")}
                      </Button>
                      {button("send")}
                    </>
                  )}
                  {button("cancel")}
                </>
              )}
              {row.sale && (
                <>
                  <code>{row.sale}</code>
                  {credit.shares[session.id] && (
                    <Button
                      onClick={() => run({ action: "history", id: row.sale })}
                    >
                      {t("orders.history")}
                    </Button>
                  )}
                </>
              )}
              {!seller && active && operate && policy.orders && button("claim")}
              {!seller &&
                active &&
                ["owner", "manager"].includes(session.role) &&
                button("cancel")}
              {row.mine && (
                <>
                  {button("return")}
                  {button("release")}
                </>
              )}
            </div>
            {row.mine && op && policy.orders && (
              <Purchase
                {...{ session, branch_id, register_id, op, order: row }}
              />
            )}
          </article>
        );
      })}
      {[...new Set([...q.data.mine, ...q.data.reviews])].map((id) => (
        <Button
          key={id}
          className="h-auto whitespace-normal break-all"
          onClick={() => run({ action: "history", id })}
        >
          {t("orders.history")} · {id}
        </Button>
      ))}
      {review && (
        <p>
          {t("orders.remaining")} · {money(review.remaining, review.currency)}
        </p>
      )}
      {(policy.attribution ||
        seller ||
        session.role === "owner" ||
        session.role === "manager") && (
        <form
          className="panel grid gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            run({
              action: "history",
              id: new FormData(e.currentTarget).get("id"),
            });
          }}
        >
          <label>
            {t("orders.sale")}
            <Input name="id" required pattern="[a-f0-9]{32}" />
          </label>
          <Button>{t("orders.history")}</Button>
        </form>
      )}
      {review?.events.map(({ version, actor, ts, action, evidence: x }, i) => (
        <section key={version} className="panel grid gap-2 break-all">
          <strong>
            {t("orders." + action)} · {time(ts)} · v{version}
          </strong>
          <p>
            {actor} · {t("orders." + x.source)} · {t("orders." + x.credit.mode)}{" "}
            {x.reason && t("orders." + x.reason)}
          </p>
          <p>
            {t("roles.cashier")} · {x.cashier} ·{" "}
            {Object.entries(x.versions)
              .map(([level, v]) => t("orders." + level) + " v" + v)
              .join(" · ")}
          </p>
          {Object.entries(x.credit.shares).map(([person, bp]) => (
            <p key={person}>
              {person} · {bp / 100}% ·{" "}
              {money(x.allocated[person], review.currency)} ·{" "}
              {t("orders." + (x.responses[person] ?? "pending"))}
            </p>
          ))}
          {!i &&
            x.credit.shares[session.id] &&
            x.responses[session.id] !== "dispute" &&
            (x.responses[session.id] ? ["dispute"] : ["accept", "dispute"]).map(
              (k) => (
                <Button
                  key={k}
                  disabled={edit !== undefined}
                  onClick={() => run({ action: k, version, id: review.id })}
                >
                  {t("orders." + k)}
                </Button>
              ),
            )}
          {!i &&
            ["owner", "manager"].includes(session.role) &&
            !x.credit.shares[session.id] &&
            session.id !== x.cashier &&
            session.id !== x.creator && (
              <form
                className="grid gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  run({
                    action: "correct",
                    id: review.id,
                    version,
                    reason: f.get("reason"),
                    credit: readCredit(f),
                  });
                }}
              >
                <CreditFields initial={x.credit} />
                <label>
                  {t("pos.reason")}
                  <select name="reason">
                    {[
                      "mapping",
                      "split",
                      "duplicate",
                      "self_purchase",
                      "other",
                    ].map((k) => (
                      <option key={k} value={k}>
                        {t("orders." + k)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button>{t("orders.correct")}</Button>
              </form>
            )}
        </section>
      ))}
    </fieldset>
  );
}
