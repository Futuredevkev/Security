import { useRef, useEffect, useState, type ComponentProps } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { CreditFields, readCredit, type Order } from "./Credit";
import { useWrite } from "./api";
import { ErrorNotice, Loading } from "./Common";
import { useTime } from "./Monitoring";
import {
  type Desk,
  type Command,
  useSaleRead,
  scopeOf,
  cents,
  useMoney,
} from "./salesApi";
import { confirmAction } from "./Confirm";
import { ShortId, shortId } from "./ShortId";

export function Field({
  name,
  title,
  decimal = false,
  ...props
}: ComponentProps<"input"> & { name: string; decimal?: boolean }) {
  const { t } = useTranslation();
  return (
    <label>
      {t("pos." + (title || name))}
      <Input
        name={name}
        autoComplete="off"
        required
        maxLength={96}
        {...(decimal
          ? { inputMode: "decimal", pattern: "[0-9]{1,11}([.,][0-9]{1,2})?" }
          : {})}
        {...props}
      />
    </label>
  );
}

export function ShiftForm({
  action,
  desk,
}: {
  action: "open" | "cash" | "close";
  desk: Desk;
}) {
  const { t } = useTranslation();
  const name =
    action === "open" ? "opening" : action === "close" ? "declared" : "amount";
  return (
    <form
      className="panel grid max-w-lg content-start gap-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        let value: number;
        try {
          value =
            cents(String(f.get(name))) * (f.get("dir") === "out" ? -1 : 1);
        } catch {
          desk.op.fail("invalid_input");
          return;
        }
        if (
          await confirmAction(t("pos." + action) + " · " + String(f.get(name)))
        )
          desk.op.send({
            action,
            [name]: value,
            ...(f.get("reason") ? { reason: f.get("reason") } : {}),
          });
      }}
    >
      <strong>{t("pos." + action)}</strong>
      {action === "cash" && (
        <label>
          {t("pos.dir")}
          <select name="dir">
            <option value="in">{t("pos.in")}</option>
            <option value="out">{t("pos.out")}</option>
          </select>
        </label>
      )}
      {action === "close" && <p>{t("pos.drawer")}</p>}
      <Field decimal name={name} />
      {action !== "open" && (
        <Field name="reason" required={action === "cash"} />
      )}
      <Button variant="select">{t("pos." + action)}</Button>
    </form>
  );
}
const methods = ["cash", "card", "transfer", "other"];
function Payments({ split }: { split: boolean }) {
  const { t } = useTranslation();
  return split ? (
    <div className="grid grid-cols-2 gap-3">
      {methods.map((m) => (
        <Field
          key={m}
          title={m === "cash" ? "bills" : m}
          name={m}
          decimal
          defaultValue="0"
        />
      ))}
    </div>
  ) : (
    <label>
      {t("pos.payment")}
      <select name="method">
        {methods.map((m) => (
          <option key={m} value={m}>
            {t("pos." + (m === "cash" ? "bills" : m))}
          </option>
        ))}
      </select>
    </label>
  );
}
function allocation(f: FormData, amount: number) {
  if (f.has("method")) return { [String(f.get("method"))]: amount };
  return Object.fromEntries(methods.map((m) => [m, cents(String(f.get(m)))]));
}
type Sale = {
  credit?: ReturnType<typeof readCredit>;
  action: "purchase";
  amount: number;
  code?: string;
  reference?: string;
  payments: Record<string, number>;
  items?: { sku: string; quantity: number; amount: number }[];
};
export function Purchase(
  desk: Desk & { order?: Order; attribution?: boolean },
) {
  const order = desk.order;
  const { t } = useTranslation();
  const [split, toggle] = useState(false);
  const [lines, setLines] = useState(0);
  const [sale, preview] = useState<Sale>();
  const form = useRef<HTMLFormElement>(null);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    if (!sale?.code) return;
    const timer = setTimeout(() => {
      preview(undefined);
      setExpired(true);
    }, 120000);
    return () => clearTimeout(timer);
  }, [sale]);
  useEffect(() => {
    if (expired)
      form.current?.querySelector<HTMLInputElement>('[name="code"]')?.focus();
  }, [expired]);
  return (
    <>
      {sale && (
        <Review
          desk={desk}
          sale={sale}
          cancel={() => {
            preview(undefined);
            desk.op.fail("");
          }}
        />
      )}
      <form
        ref={form}
        hidden={!!sale}
        autoComplete="off"
        className={sale ? "hidden" : "panel grid gap-4"}
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          let amount: number;
          let payments: Record<string, number>;
          let items: { sku: string; quantity: number; amount: number }[];
          try {
            amount = order
              ? order.draft.items.reduce((n, x) => n + x.amount, 0)
              : cents(String(f.get("amount")));
            payments = allocation(f, amount);
            items =
              order?.draft.items ??
              Array.from({ length: lines }, (_, i) => ({
                sku: String(f.get("sku" + i)),
                quantity: Number(f.get("qty" + i)),
                amount: cents(String(f.get("line" + i))),
              }));
          } catch {
            desk.op.fail("invalid_input");
            return;
          }
          if (
            amount <= 0 ||
            Object.values(payments).reduce((a, b) => a + b, 0) !== amount ||
            (lines && items.reduce((n, v) => n + v.amount, 0) !== amount)
          ) {
            desk.op.fail("totals");
            return;
          }
          desk.op.fail("");
          setExpired(false);
          const codeField =
            e.currentTarget.querySelector<HTMLInputElement>('[name="code"]');
          if (codeField) codeField.value = "";
          preview({
            action: "purchase",
            amount,
            payments,
            code: String(f.get("code") || "").trim() || undefined,
            reference: String(f.get("reference") || "").trim() || undefined,
            ...(order
              ? {
                  order: {
                    id: order.id,
                    version: order.version,
                    policy: order.lease_policy,
                  },
                }
              : {}),
            ...(desk.attribution && f.get("mode") !== "none"
              ? { credit: readCredit(f) }
              : {}),
            items: items.length ? items : undefined,
          });
        }}
      >
        <h2 className="text-lg font-semibold">{t("pos.purchase")}</h2>
        {expired && <p role="status">{t("pos.codeExpired")}</p>}
        <div className="grid gap-4 md:grid-cols-2">
          <div className="grid content-start gap-3">
            {desk.session.customers && (
              <Field
                name="code"
                title="optionalCode"
                type="password"
                maxLength={32}
                required={!!order?.draft.identify}
                pattern="[a-fA-F0-9]{32}"
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    e.currentTarget.form
                      ?.querySelector<HTMLInputElement>('[name="amount"]')
                      ?.focus();
                  }
                }}
              />
            )}
            {desk.attribution && <CreditFields />}
            {order ? (
              <strong>
                {t("pos.amount")} ·{" "}
                {(
                  order.draft.items.reduce((n, x) => n + x.amount, 0) / 100
                ).toFixed(2)}{" "}
                {order.draft.currency}
              </strong>
            ) : (
              <Field
                name="amount"
                decimal
                className="h-16 text-3xl tabular-nums"
              />
            )}
            <Field
              name="reference"
              required={false}
              maxLength={64}
              pattern={"[A-Za-z0-9_.:\\/\\-]{1,64}"}
            />
          </div>
          <div className="grid content-start gap-3">
            <label className="flex">
              <input
                type="checkbox"
                checked={split}
                onChange={(e) => toggle(e.target.checked)}
              />
              {t("pos.split")}
            </label>
            <Payments split={split} />
          </div>
        </div>
        {Array.from({ length: lines }, (_, i) => (
          <div key={i} className="grid gap-2 sm:grid-cols-3">
            <Field
              name={"sku" + i}
              title="sku"
              maxLength={48}
              pattern={"[A-Za-z0-9_.\\-]{1,48}"}
            />
            <Field
              name={"qty" + i}
              title="quantity"
              type="number"
              min="1"
              defaultValue="1"
            />
            <Field name={"line" + i} title="line" decimal />
          </div>
        ))}
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            disabled={!!order || lines >= 48}
            onClick={() => setLines(lines + 1)}
          >
            {t("pos.addItem")}
          </Button>
          {!!lines && (
            <Button type="button" onClick={() => setLines(lines - 1)}>
              {t("pos.removeItem")}
            </Button>
          )}
          <Button
            type="reset"
            onClick={() => {
              setExpired(false);
              toggle(false);
              setLines(0);
              desk.op.fail("");
            }}
          >
            {t("cancel")}
          </Button>
          <Button variant="select" className="sm:ml-auto">
            {t("pos.preview")}
          </Button>
        </div>
      </form>
    </>
  );
}

type Preview = {
  resulting_balance?: number;
  held: boolean;
  name: string;
  customer_id: string;
  points: number;
  version: number;
  program_version: number;
  balance: number;
};
function Review({
  desk,
  sale,
  cancel,
}: {
  desk: Desk;
  sale: Sale;
  cancel: () => void;
}) {
  const { t } = useTranslation();
  const money = useMoney(desk.session);
  const { op } = desk;
  return (
    <section className="panel grid gap-4 [overflow-wrap:anywhere] print:hidden">
      <h2 className="text-xl font-semibold">
        {t("pos.preview")} · {sale.reference}
      </h2>
      <strong className="text-3xl tabular-nums">{money(sale.amount)}</strong>
      {Object.entries(sale.payments).map(
        ([m, n]) =>
          n > 0 && (
            <p key={m}>
              {t("pos." + (m === "cash" ? "bills" : m))} · {money(n)}
            </p>
          ),
      )}
      {sale.credit && (
        <p>
          {t("orders." + sale.credit.mode)} ·{" "}
          {Object.entries(sale.credit.shares)
            .map(([id, bp]) => id + " " + bp / 100 + "%")
            .join(" · ")}
        </p>
      )}
      {sale.items?.map((v, i) => (
        <p key={i}>
          {v.sku} × {v.quantity} · {money(v.amount)}
        </p>
      ))}
      {sale.code ? (
        <Identified desk={desk} sale={sale} />
      ) : (
        <>
          <p>{t("pos.anonymous")}</p>
          <Confirm op={op} sale={sale} />
        </>
      )}
      <Button onClick={cancel}>{t("cancel")}</Button>
    </section>
  );
}
function Identified({ desk, sale }: { desk: Desk; sale: Sale }) {
  const { t } = useTranslation();
  const q = useSaleRead<Preview>(scopeOf(desk), {
    action: "preview",
    amount: sale.amount,
    items: sale.items,
    code: sale.code,
  });
  if (!q.data) return <Loading {...q} />;
  const { name, points, version, program_version, balance } = q.data;
  return (
    <>
      <strong>{name}</strong>
      <p>
        {t("pos.balance")} · {balance} · {t("pos.points")} +{points}{" "}
        {q.data.resulting_balance != null && (
          <>
            {" "}
            · {t("pos.resulting")} {q.data.resulting_balance}
          </>
        )}
      </p>
      {q.data.held && <p>{t("pos.held")}</p>}
      {!version ? (
        <p>{t("pos.unenrolled")}</p>
      ) : (
        <Confirm
          op={desk.op}
          sale={{ ...sale, version, program_version, expected_points: points }}
        />
      )}
    </>
  );
}
function Confirm({ op, sale }: { op: Desk["op"]; sale: Command }) {
  const { t } = useTranslation();
  const acknowledge = op.error === "possible_duplicate";
  return (
    <Button
      variant="select"
      onClick={() =>
        op.send({ ...sale, ...(acknowledge ? { acknowledge: true } : {}) })
      }
    >
      {t(acknowledge ? "pos.override" : "pos.confirm")}
    </Button>
  );
}
type Breakdown = {
  currency: string;
  payments: string | Record<string, number>;
};
function Allocation({ desk, row }: { desk: Desk; row: Breakdown }) {
  const { t } = useTranslation();
  const money = useMoney(desk.session);
  const split: Record<string, number> =
    typeof row.payments === "string" ? JSON.parse(row.payments) : row.payments;
  return (
    <>
      {methods.map((k) =>
        split?.[k] ? (
          <p key={k}>
            {t("pos." + (k === "cash" ? "bills" : k))} ·{" "}
            {money(split[k], row.currency)}
          </p>
        ) : null,
      )}
    </>
  );
}
type RecordLine = Breakdown & {
  kind?: string | null;
  items?: Sale["items"];
  shift_id?: string;
  expected?: number;
  declared?: number;
  seq: number;
  id: string;
  action: string;
  ts: number;
  amount: number;
  reference?: string;
  register_id: string;
  actor_id: string;
  reason: string;
  currency: string;
  refunded: number;
  target: string;
  pending_requests?: number;
  pending_refund_amount?: number;
};
export function RequestForm(desk: Desk) {
  const { t } = useTranslation();
  const money = useMoney(desk.session);
  const time = useTime(desk.session);
  const [before, setBefore] = useState<number>();
  const q = useSaleRead<{ items: RecordLine[]; next: number | null }>(
    scopeOf(desk),
    { action: "history", before },
  );
  if (!q.data) return <Loading {...q} />;
  return (
    <>
      <div className="flex gap-3">
        <Button disabled={!before} onClick={() => setBefore(undefined)}>
          {t("first")}
        </Button>
        <Button
          disabled={!q.data.next}
          onClick={() => setBefore(q.data?.next ?? undefined)}
        >
          {t("next")}
        </Button>
        <Button onClick={q.refresh}>{t("refresh")}</Button>
      </div>
      {!q.data.items.length && <p>{t("empty")}</p>}
      {q.data.items.map((r) => (
        <article
          key={r.id}
          className="panel grid gap-2 [overflow-wrap:anywhere]"
        >
          <div className="flex flex-wrap justify-between gap-2">
            <strong>
              {t([
                "actions.sales." + r.action,
                "pos." + r.action,
                "pos.operation",
              ])}{" "}
              · {r.reference} {r.kind && t("pos." + r.kind)}
            </strong>
            <time>{time(r.ts)}</time>
          </div>
          <ShortId id={r.id} />
          {r.shift_id && (
            <p>
              {t("pos.shift")} · {shortId(r.shift_id)}
            </p>
          )}
          {r.declared != null && r.expected != null && (
            <p>
              {t("pos.expected")} · {money(r.expected, r.currency)} ·{" "}
              {t("pos.declared")} · {money(r.declared, r.currency)} ·{" "}
              {t("pos.difference")} ·{" "}
              {money(r.declared - r.expected, r.currency)}
            </p>
          )}
          {r.action === "assign" && (
            <p>{t(r.amount ? "pos.grant" : "pos.withdraw")}</p>
          )}
          {r.items?.map((item, i) => (
            <p key={i}>
              {item.sku} × {item.quantity} · {money(item.amount, r.currency)}
            </p>
          ))}
          {r.amount !== 0 && r.action !== "assign" && (
            <p>
              {["adjust", "redeem", "reverse"].includes(r.kind ?? r.action)
                ? r.amount + " " + t("pos.points")
                : money(r.amount, r.currency)}
            </p>
          )}
          <Allocation desk={desk} row={r} />
          {!!r.refunded && (
            <p>
              {t("pos.refunds")} · {money(r.refunded, r.currency)}
            </p>
          )}
          {(r.pending_requests ?? 0) > 0 && (
            <p role="status" className="text-sm font-medium">
              {r.action === "purchase"
                ? t("pos.pendingCorrectionsSale", {
                    count: r.pending_requests,
                    amount: money(r.pending_refund_amount ?? 0, r.currency),
                  })
                : t("pos.pendingCorrectionsRedeem", {
                    count: r.pending_requests,
                  })}
            </p>
          )}
          <p>
            {r.reason} {r.target && <ShortId id={r.target} />}
          </p>
          {desk.register_id && ["purchase", "redeem"].includes(r.action) && (
            <details>
              <summary className="cursor-pointer text-selected">
                {t("pos.request")}
              </summary>
              <Correction
                desk={desk}
                target={r.id}
                mode={r.action === "purchase" ? "refund" : "reverse"}
                amount={Math.max(
                  0,
                  r.amount - r.refunded - (r.pending_refund_amount ?? 0),
                )}
                pendingCount={r.pending_requests}
                pendingAmount={r.pending_refund_amount}
                currency={r.currency}
              />
            </details>
          )}
        </article>
      ))}
    </>
  );
}
export function Correction({
  desk,
  target,
  mode,
  amount,
  pendingCount = 0,
  pendingAmount = 0,
  currency,
}: {
  desk: Desk;
  target: string;
  mode: string;
  amount?: number;
  pendingCount?: number;
  pendingAmount?: number;
  currency?: string;
}) {
  const { t } = useTranslation();
  const money = useMoney(desk.session);
  const [kind, setKind] = useState(mode);
  return (
    <form
      className="mt-3 grid gap-3"
      onSubmit={async (e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        let value: number;
        let refundPayments: Record<string, number> | undefined;
        try {
          value =
            kind === "refund"
              ? cents(String(f.get("amount")))
              : kind === "adjust"
                ? Number(f.get("points"))
                : 0;
          if (kind === "refund") {
            refundPayments = allocation(f, value || amount || 0);
          }
        } catch {
          desk.op.fail("invalid_input");
          return;
        }
        if (await confirmAction(t("pos." + kind) + " · " + shortId(target)))
          desk.op.send({
            action: "request",
            kind,
            target,
            reason: f.get("reason"),
            amount: value,
            ...(refundPayments ? { payments: refundPayments } : {}),
          });
      }}
    >
      {pendingCount > 0 && (
        <p role="alert" className="text-sm font-medium">
          {mode === "refund"
            ? t("pos.pendingCorrectionsSale", {
                count: pendingCount,
                amount: money(pendingAmount, currency),
              })
            : t("pos.pendingCorrectionsRedeem", { count: pendingCount })}
        </p>
      )}
      {mode === "refund" && (
        <>
          <label>
            {t("pos.request")}
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="refund">{t("pos.refund")}</option>
              <option value="void">{t("pos.void")}</option>
            </select>
          </label>
          {kind === "refund" && (
            <Field
              name="amount"
              decimal
              defaultValue={((amount ?? 0) / 100).toFixed(2)}
            />
          )}
          {kind === "refund" ? (
            <>
              <p>{t("pos.refundHint")}</p>
              <Payments split />
            </>
          ) : (
            <p>{t("pos.voidHint")}</p>
          )}
        </>
      )}
      {mode === "adjust" && <Field name="points" type="number" />}
      <Field name="reason" />
      <Button>{t("pos." + kind)}</Button>
    </form>
  );
}
type Request = Breakdown & {
  id: string;
  kind: string;
  amount: number;
  target: string;
  reason: string;
  actor_id: string;
  register_id: string;
  shift_id?: string | null;
  shift_open?: boolean;
  target_pending_count?: number;
};
type ImportAlert = {
  register_id: string;
  register_name: string;
  batch_id: string;
  status: string;
  posted: number;
  count: number;
  conflict_reference?: string | null;
};
type ClosureItem = {
  customer_id: string;
  name: string;
  version: number;
  requested: number;
  available_points: number;
  active_coupons: number;
  available_awards: number;
};
export function Decisions({
  openImport,
  ...desk
}: Desk & { openImport?: (registerId: string) => void }) {
  const { t } = useTranslation();
  const money = useMoney(desk.session);
  const time = useTime(desk.session);
  const [after, setAfter] = useState<string>();
  const [cursor, setCursor] = useState<string>();
  const [closureStatus, setClosureStatus] = useState("");
  const closureWrite = useWrite(desk.session.csrf);
  const q = useSaleRead<{
    items: Request[];
    import_alerts?: ImportAlert[];
    staff_names?: Record<string, string>;
    next: string | null;
  }>(scopeOf(desk), {
    action: "requests",
    after: cursor,
  });
  const c = useSaleRead<{
    items: ClosureItem[];
    next: string | null;
  }>(scopeOf(desk), { action: "closures", after });
  if (!q.data) return <Loading {...q} />;
  const staffNames = q.data.staff_names;
  return (
    <>
      <Button
        onClick={() => {
          setClosureStatus("");
          q.refresh();
          c.refresh();
        }}
      >
        {t("refresh")}
      </Button>
      {!q.data.items.length && <p>{t("empty")}</p>}
      {q.data.items.map((r) => {
        const shiftClosed = r.shift_open === false;
        return (
          <div key={r.id} className="panel grid gap-2 [overflow-wrap:anywhere]">
            <strong>
              {t("pos." + r.kind)} ·{" "}
              {r.kind === "adjust" ? r.amount : money(r.amount, r.currency)}
            </strong>
            <Allocation desk={desk} row={r} />
            <p>{r.reason}</p>
            <p>
              {t("pos.operation")} · <ShortId id={r.target} />
            </p>
            <p>
              {t("pos.actor")} ·{" "}
              {staffNames?.[r.actor_id]
                ? `${staffNames[r.actor_id]} (${r.actor_id.slice(0, 8)})`
                : shortId(r.actor_id)}
            </p>
            {shiftClosed && <p role="alert">{t("pos.shiftClosedRequest")}</p>}
            {(r.target_pending_count ?? 1) > 1 && (
              <p role="alert">
                {t("pos.overlappingRequestsWarning", {
                  count: r.target_pending_count,
                })}
              </p>
            )}
            {r.actor_id !== desk.session.id &&
              ["approve", "reject"].map((action) => (
                <Button
                  key={action}
                  disabled={action === "approve" && shiftClosed}
                  onClick={async () => {
                    if (
                      await confirmAction(
                        t("pos." + action) + " · " + shortId(r.target),
                      )
                    )
                      desk.op.send({ action, target: r.id });
                  }}
                >
                  {t("pos." + action)}
                </Button>
              ))}
          </div>
        );
      })}
      <Button disabled={!cursor} onClick={() => setCursor(undefined)}>
        {t("first")}
      </Button>
      <Button
        disabled={!q.data.next}
        onClick={() => setCursor(q.data?.next ?? undefined)}
      >
        {t("next")}
      </Button>
      {(q.data.import_alerts?.length ?? 0) > 0 && (
        <section
          className="panel space-y-3"
          aria-label={t("imports.alertsTitle")}
        >
          <h2>{t("imports.alertsTitle")}</h2>
          {q.data.import_alerts?.map((alert) => (
            <article
              key={alert.batch_id}
              className="grid gap-2 rounded border p-3 [overflow-wrap:anywhere]"
            >
              <p role="alert" className="font-medium">
                {alert.register_name} · {t("imports." + alert.status)} ·{" "}
                {t("imports.progress")} {alert.posted}/{alert.count}
              </p>
              <p className="text-xs text-secondary-foreground">
                {shortId(alert.register_id)} · {shortId(alert.batch_id)}
              </p>
              {alert.conflict_reference && (
                <p className="text-sm">
                  {t("imports.conflictReference", {
                    reference: alert.conflict_reference,
                  })}
                </p>
              )}
              {openImport && (
                <div>
                  <Button
                    type="button"
                    onClick={() => openImport(alert.register_id)}
                  >
                    {t("imports.openRegisterImports")}
                  </Button>
                </div>
              )}
            </article>
          ))}
        </section>
      )}
      {desk.session.customers && (
        <section className="panel space-y-3">
          <h2>{t("pos.closures")}</h2>
          {closureStatus && <p role="status">{t(closureStatus)}</p>}
          <ErrorNotice error={closureWrite.error} />
          {!c.data ? (
            <Loading {...c} />
          ) : (
            <>
              {!c.data.items.length && <p>{t("empty")}</p>}
              {c.data.items.map((v) => {
                const hasOutstanding =
                  v.available_points > 0 ||
                  v.active_coupons > 0 ||
                  v.available_awards > 0;
                return (
                  <article
                    className="grid gap-2 rounded border p-3 [overflow-wrap:anywhere]"
                    key={v.customer_id}
                  >
                    <p className="break-all font-medium">
                      {v.name} · <ShortId id={v.customer_id} /> ·{" "}
                      {time(v.requested)}
                    </p>
                    <p className="text-sm text-secondary-foreground">
                      {t("pos.closureBenefits", {
                        points: v.available_points,
                        coupons: v.active_coupons,
                        awards: v.available_awards,
                      })}
                    </p>
                    {hasOutstanding && (
                      <p role="alert" className="text-sm font-medium">
                        {t("pos.closureOutstandingWarning")}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        disabled={closureWrite.busy}
                        onClick={async () => {
                          const confirmText = hasOutstanding
                            ? t("pos.finalizeClosureConfirmOutstanding", {
                                name: v.name,
                                points: v.available_points,
                                coupons: v.active_coupons,
                                awards: v.available_awards,
                              })
                            : t("pos.finalizeClosureConfirm", { name: v.name });
                          if (!(await confirmAction(confirmText))) return;
                          setClosureStatus("");
                          void closureWrite.write(
                            "customers/write",
                            {
                              branch_id: desk.branch_id,
                              action: "close",
                              id: v.customer_id,
                              version: v.version,
                            },
                            () => {
                              setClosureStatus("pos.closureFinalized");
                              c.refresh();
                            },
                          );
                        }}
                      >
                        {t("pos.finalizeClosure")}
                      </Button>
                    </div>
                    {desk.session.role === "owner" && (
                      <details>
                        <summary className="cursor-pointer text-sm text-selected">
                          {t("pos.reopenClosure")}
                        </summary>
                        <form
                          className="mt-2 grid gap-2"
                          onSubmit={async (e) => {
                            e.preventDefault();
                            const reason = String(
                              new FormData(e.currentTarget).get("reason") ?? "",
                            ).trim();
                            if (!reason) return;
                            if (
                              !(await confirmAction(
                                t("pos.reopenClosureConfirm", { name: v.name }),
                              ))
                            )
                              return;
                            setClosureStatus("");
                            desk.op.send({
                              action: "reopen_closure",
                              customer_id: v.customer_id,
                              reason,
                            });
                          }}
                        >
                          <p className="text-sm text-secondary-foreground">
                            {t("pos.reopenClosureHint")}
                          </p>
                          <Field name="reason" />
                          <Button type="submit" disabled={closureWrite.busy}>
                            {t("pos.reopenClosure")}
                          </Button>
                        </form>
                      </details>
                    )}
                  </article>
                );
              })}
              <Button disabled={!after} onClick={() => setAfter(undefined)}>
                {t("first")}
              </Button>
              <Button
                disabled={!c.data.next}
                onClick={() => setAfter(c.data?.next ?? undefined)}
              >
                {t("next")}
              </Button>
            </>
          )}
        </section>
      )}
    </>
  );
}
