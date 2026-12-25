import { useEffect, useRef, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { api, code, useWrite, useRead } from "./api";
import { Loading, ErrorNotice } from "./Common";
import { Purchase } from "./Till";
import { type Desk, type Command, type Scope, useMoney } from "./salesApi";
import { CreditFields, readCredit, type Order, type Credit } from "./Credit";
import { useTime } from "./Monitoring";

import { Editor, Settings, type Policy } from "./OrderForms";
import { confirmAction } from "./Confirm";
import { ShortId, shortId } from "./ShortId";
type Data = {
  mine: string[];
  mine_status?: Record<string, string>;
  reviews: string[];
  unanswered?: string[];
  staff_names?: Record<string, string>;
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
    order?: string;
    order_version?: number;
    batch?: string;
    kind?: string;
    seller?: string;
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
  initialSale,
}: Scope & { op?: Desk["op"]; initialSale?: string }) {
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
    settle_reasons?: string[];
    staff_names?: Record<string, string>;
  }>();
  const [saved, setSaved] = useState(false);
  const [expired, setExpired] = useState(false);
  const [returnReasons, setReturnReasons] = useState<Record<string, string>>(
    {},
  );
  const heading = useRef<HTMLHeadingElement>(null);
  const newOrder = useRef<HTMLButtonElement>(null);
  const seller = session.role === "seller";

  const restoreFocus = () => {
    requestAnimationFrame(() => {
      (newOrder.current ?? heading.current)?.focus();
    });
  };

  useEffect(() => {
    if (!token) return;
    const timer = setTimeout(() => setToken(""), 300000);
    return () => clearTimeout(timer);
  }, [token]);
  useEffect(() => {
    if (edit === undefined) return;
    const timer = setTimeout(() => {
      setEdit(undefined);
      setExpired(true);
      restoreFocus();
    }, 900000);
    return () => clearTimeout(timer);
  }, [edit]);
  useEffect(() => {
    if (!initialSale) return;
    const controller = new AbortController();
    void api<{
      events: Evidence[];
      remaining: number;
      currency: string;
      settle_reasons?: string[];
      staff_names?: Record<string, string>;
    }>(path, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({
        branch_id,
        register_id,
        action: "history",
        id: initialSale,
      }),
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setReview({
            id: initialSale,
            events: data.events,
            remaining: data.remaining,
            currency: data.currency,
            settle_reasons: data.settle_reasons ?? [],
            staff_names: data.staff_names,
          });
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) fail(code(err));
      });
    return () => controller.abort();
  }, [initialSale, branch_id, register_id, session.csrf]);
  const run: Run = async (body) => {
    fail("");
    setSaved(false);
    setExpired(false);
    await write<{
      token?: string;
      denied?: boolean;
      events?: Evidence[];
      remaining: number;
      currency: string;
      settle_reasons?: string[];
      staff_names?: Record<string, string>;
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
              settle_reasons: data.settle_reasons ?? [],
              staff_names: data.staff_names,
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
  const {
    policy,
    items,
    currency,
    operate,
    mine,
    mine_status,
    reviews,
    unanswered,
    staff_names,
  } = q.data;
  const staffLabel = (uid: string) => {
    const resolved = review?.staff_names?.[uid] ?? staff_names?.[uid];
    return resolved ? `${resolved} (${uid.slice(0, 8)})` : uid;
  };
  const pendingMine = mine.filter(
    (saleId) => (mine_status?.[saleId] ?? "pending") === "pending",
  );
  const respondedMine = mine.filter(
    (saleId) => (mine_status?.[saleId] ?? "pending") !== "pending",
  );
  const actionRequiredIds = [
    ...new Set([...reviews, ...(unanswered ?? []), ...pendingMine]),
  ];
  const respondedOnlyIds = respondedMine.filter(
    (saleId) => !actionRequiredIds.includes(saleId),
  );
  const returnedCount = seller
    ? items.filter((item) => item.state === "returned").length
    : 0;
  const activeError = error || transport;
  return (
    <fieldset
      className="grid min-w-0 gap-4 break-words"
      disabled={busy}
      aria-busy={busy}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 ref={heading} tabIndex={-1} className="mr-auto font-semibold">
          {t("pos.orders")}
        </h2>
        <Button
          disabled={edit !== undefined}
          onClick={() => {
            setToken("");
            setReview(undefined);
            setExpired(false);
            q.refresh();
          }}
        >
          {t("refresh")}
        </Button>
      </div>
      <ErrorNotice error={activeError} />
      {activeError === "unavailable" && (
        <div role="alert" className="panel grid gap-2">
          <p>{t("orders.uncertainRecovery")}</p>
          <div>
            <Button
              type="button"
              disabled={edit !== undefined}
              onClick={() => {
                fail("");
                setToken("");
                setReview(undefined);
                q.refresh();
              }}
            >
              {t("refresh")}
            </Button>
          </div>
        </div>
      )}
      {returnedCount > 0 && (
        <p role="alert" className="panel font-medium">
          {t("orders.returnedBanner", { count: returnedCount })}
        </p>
      )}
      {saved && <p role="status">{t("saved")}</p>}
      {expired && <p role="status">{t("orders.draftExpired")}</p>}
      {seller && (
        <code className="break-all">
          {t("orders.person")} · <ShortId id={session.id} />
        </code>
      )}
      {session.role === "owner" && <Settings policy={policy} run={run} />}
      {token && (
        <div className="panel grid gap-2">
          <QRCodeSVG
            size={208}
            level="M"
            marginSize={4}
            bgColor="#ffffff"
            fgColor="#000000"
            title={t("orders.token")}
            value={token}
          />
          <code className="break-all">{token}</code>
          <p>{t("orders.transient")}</p>
        </div>
      )}
      {seller && policy.orders && edit === undefined && (
        <Button
          ref={newOrder}
          variant="select"
          onClick={() => {
            setExpired(false);
            setEdit(null);
          }}
        >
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
            close: () => {
              setEdit(undefined);
              setExpired(false);
              restoreFocus();
            },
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
          <article className="panel grid min-w-0 gap-3 break-words" key={id}>
            <strong>
              {t("orders." + state)} ·{" "}
              {money(
                draft.items.reduce((n, x) => n + x.amount, 0),
                draft.currency,
              )}
            </strong>
            <code className="break-all">
              <ShortId id={id} /> · v{version} · {time(row.expires)}
            </code>
            <p>
              {t("orders.creator")} ·{" "}
              <code className="break-all">{staffLabel(row.creator)}</code>
            </p>
            <p>
              {t("orders." + credit.mode)}{" "}
              {Object.entries(credit.shares).map(([person, bp], index) => (
                <span key={person}>
                  {index > 0 ? " · " : ""}
                  <code className="break-all">{staffLabel(person)}</code>{" "}
                  {bp / 100}%
                </span>
              ))}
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
            {state === "returned" && (
              <p role="alert" className="text-sm font-medium">
                {t("orders.returnedAlert")}
                {row.return_reason
                  ? " · " +
                    t("orders.returnReasonLabel") +
                    ": " +
                    t("orders.returnReason." + row.return_reason)
                  : ""}
              </p>
            )}
            {row.mine && row.creator_active === false && (
              <p role="alert" className="text-sm font-medium">
                {t("errors.creator_inactive")}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              {seller && active && edit === undefined && (
                <>
                  {policy.orders && (
                    <>
                      <Button
                        onClick={() => {
                          setExpired(false);
                          setEdit(row);
                        }}
                      >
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
                  <ShortId id={row.sale} />
                  {(mine.includes(row.sale) ||
                    ["owner", "manager"].includes(session.role)) && (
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
              {row.mine && row.creator_active === false && button("cancel")}
              {row.mine && row.creator_active !== false && (
                <>
                  <label className="flex items-center gap-2 text-sm">
                    <span>{t("orders.returnReasonLabel")}</span>
                    <select
                      aria-label={t("orders.returnReasonLabel")}
                      value={returnReasons[id] ?? ""}
                      onChange={(e) =>
                        setReturnReasons((prev) => ({
                          ...prev,
                          [id]: e.target.value,
                        }))
                      }
                    >
                      <option value="">{t("choose")}</option>
                      {[
                        "price",
                        "stock",
                        "customer_id",
                        "changed_mind",
                        "other",
                      ].map((reasonKey) => (
                        <option key={reasonKey} value={reasonKey}>
                          {t("orders.returnReason." + reasonKey)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button
                    onClick={() =>
                      run({
                        id,
                        version,
                        action: "return",
                        ...(returnReasons[id]
                          ? { return_reason: returnReasons[id] }
                          : {}),
                      })
                    }
                  >
                    {t("orders.return")}
                  </Button>
                  {button("release")}
                </>
              )}
            </div>
            {row.mine &&
              row.creator_active !== false &&
              op &&
              policy.orders && (
                <Purchase
                  {...{ session, branch_id, register_id, op, order: row }}
                />
              )}
          </article>
        );
      })}
      {actionRequiredIds.length > 0 && (
        <section className="panel space-y-2">
          <h3 className="font-semibold">
            {t("orders.inboxActionTitle")} ({actionRequiredIds.length})
          </h3>
          <div className="flex flex-wrap gap-2">
            {actionRequiredIds.map((id) => {
              const badge = reviews.includes(id)
                ? t("orders.reviewRequired")
                : unanswered?.includes(id)
                  ? t("orders.settlePending")
                  : t("orders.awaitingResponse");
              return (
                <Button
                  key={id}
                  className="h-auto whitespace-normal break-all"
                  onClick={() => run({ action: "history", id })}
                >
                  {badge} · {shortId(id)}
                </Button>
              );
            })}
          </div>
        </section>
      )}
      {respondedOnlyIds.length > 0 && (
        <details className="panel space-y-2">
          <summary className="cursor-pointer font-semibold">
            {t("orders.inboxRespondedTitle")} ({respondedOnlyIds.length})
          </summary>
          <div className="mt-2 flex flex-wrap gap-2">
            {respondedOnlyIds.map((id) => {
              const st = mine_status?.[id] ?? "accept";
              return (
                <Button
                  key={id}
                  variant="secondary"
                  className="h-auto whitespace-normal break-all"
                  onClick={() => run({ action: "history", id })}
                >
                  {t("orders.history")} · {t("orders." + st)} · {shortId(id)}
                </Button>
              );
            })}
          </div>
        </details>
      )}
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
        <section key={version} className="panel grid gap-2 break-words">
          <strong>
            {t("orders." + action)} · {time(ts)} · v{version}
          </strong>
          <p>
            <code className="break-all">{staffLabel(actor)}</code> ·{" "}
            {t("orders." + x.source)} · {t("orders." + x.credit.mode)}{" "}
            {x.reason && t("orders." + x.reason)}
          </p>
          <p>
            {t("roles.cashier")} ·{" "}
            <code className="break-all">{staffLabel(x.cashier)}</code> ·{" "}
            {Object.entries(x.versions)
              .map(([level, v]) => t("orders." + level) + " v" + v)
              .join(" · ")}
          </p>
          {(x.order || x.creator) && (
            <p>
              {x.order && (
                <>
                  {t("orders.order")} · <ShortId id={x.order} />
                  {x.order_version ? ` · v${x.order_version}` : ""}
                </>
              )}
              {x.order && x.creator ? " · " : ""}
              {x.creator && (
                <>
                  {t("orders.creator")} ·{" "}
                  <code className="break-all">{staffLabel(x.creator)}</code>
                </>
              )}
            </p>
          )}
          {(x.batch || x.kind || x.seller) && (
            <p>
              {[
                x.kind ? t("imports." + x.kind) : "",
                x.seller ? `${t("orders.mapping")} · ${x.seller}` : "",
              ]
                .filter(Boolean)
                .join(" · ")}
              {x.batch && (
                <>
                  {x.kind || x.seller ? " · " : ""}
                  <ShortId id={x.batch} />
                </>
              )}
            </p>
          )}
          {Object.entries(x.credit.shares).map(([person, bp]) => (
            <p key={person}>
              <code className="break-all">{staffLabel(person)}</code> ·{" "}
              {bp / 100}% · {money(x.allocated[person], review.currency)} ·{" "}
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
            session.id !== x.creator &&
            (review.settle_reasons?.length ?? 0) > 0 && (
              <form
                className="grid gap-2 rounded-lg border p-3"
                onSubmit={async (e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  if (!(await confirmAction(t("orders.settleConfirm")))) return;
                  run({
                    action: "settle",
                    id: review.id,
                    version,
                    reason: f.get("reason"),
                  });
                }}
              >
                <p className="text-sm">{t("orders.settleHint")}</p>
                <label>
                  {t("pos.reason")}
                  <select name="reason">
                    {(review.settle_reasons ?? []).map((k) => (
                      <option key={k} value={k}>
                        {t("orders." + k)}
                      </option>
                    ))}
                  </select>
                </label>
                <Button>{t("orders.settle")}</Button>
              </form>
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
