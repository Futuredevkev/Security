import type { ReportWindow } from "./StaffChat";
import { lazy, Suspense, useState } from "react";
import { useTranslation } from "react-i18next";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "@ui/button";
import { type Session, type User, type Page, useRead } from "./api";
import { ErrorNotice, Loading, Pager, useCursor } from "./Common";
import { confirmAction } from "./Confirm";
import { ShortId, shortId } from "./ShortId";
import { ParentPicker } from "./Resources";
import { useTime } from "./Monitoring";
import {
  type Desk,
  type Scope,
  useMoney,
  useOperation,
  useSaleRead,
} from "./salesApi";
import { Field, ShiftForm, Purchase, RequestForm, Decisions } from "./Till";
import Member from "./Member";
const Campaigns = lazy(() => import("./Campaigns"));
const Orders = lazy(() => import("./Orders"));
const Incentives = lazy(() => import("./Incentives"));
const Team = lazy(() => import("./Team"));
const Imports = lazy(() => import("./Imports"));
const Program = lazy(() => import("./Program"));
const StaffChat = lazy(() => import("./StaffChat"));
const Reports = lazy(() => import("./SalesReports"));

export default function Sales({ session }: { session: Session }) {
  const { t } = useTranslation();
  const [branchName, setBranchName] = useState("");
  const [branch, setBranch] = useState(session.branch_id);
  const [register, setRegister] = useState("");
  const [targetPage, setTargetPage] = useState<string>();
  const [chat, showChat] = useState(false);
  if (session.role === "seller" && branch)
    return (
      <Suspense fallback={<p>{t("loading")}</p>}>
        <Button aria-expanded={chat} onClick={() => showChat(!chat)}>
          {t("pos.ask")}
        </Button>
        {chat && <StaffChat session={session} branch_id={branch} />}
        <Orders session={session} branch_id={branch} />
        {session.team && <Incentives session={session} branch_id={branch} />}
      </Suspense>
    );
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 print:hidden">
        {session.branch_id ? (
          <p className="[overflow-wrap:anywhere]">
            {t("branch")} · {session.branch_name ?? shortId(session.branch_id)}
          </p>
        ) : (
          <ParentPicker
            onSelect={(id, name) => {
              setBranchName(name);
              setBranch(id);
              setRegister("");
              setTargetPage(undefined);
            }}
          />
        )}
        {branch && (
          <ParentPicker
            key={branch + (targetPage ? ":" + register : "")}
            register
            branch={branch}
            value={register}
            onSelect={(id) => {
              setTargetPage(undefined);
              setRegister(id);
            }}
          />
        )}
      </div>
      {branch && (session.role !== "cashier" || register) ? (
        <Station
          branchName={branchName}
          initialPage={targetPage}
          openImportRegister={(regId) => {
            setTargetPage("imports");
            setRegister(regId);
          }}
          key={branch + register}
          session={session}
          branch_id={branch}
          register_id={register || undefined}
        />
      ) : (
        <p>{t("client.scope")}</p>
      )}
    </div>
  );
}

/** Screens by task. The first allowed screen opens when choosing a group. */
const GROUPS = {
  counter: ["till", "orders", "history", "review", "imports"],
  club: ["member", "campaigns"],
  manage: ["report", "check", "incentives", "team", "ask"],
  setup: ["program", "assign"],
};
type Group = keyof typeof GROUPS;

function Pending({ count }: { count: number }) {
  const { t } = useTranslation();
  if (!count) return null;
  return (
    <span className="ml-1.5 rounded-full bg-background px-1.5 py-0.5 text-xs font-semibold text-foreground">
      {count}
      <span className="sr-only"> {t("pos.pendingBadge")}</span>
    </span>
  );
}

type Overview = {
  orders?: boolean;
  campaigns?: boolean;
  attribution?: boolean;
  open_shift_requests?: number;
  pending_reviews?: number;
  pending_orders?: number;
  shift: null | {
    id: string;
    actor_id: string;
    opening: number;
    expected: number;
    opened: number;
    currency: string;
  };
  can_operate: boolean;
  frozen: boolean;
};
function Station({
  branchName,
  initialPage,
  openImportRegister,
  ...scope
}: Scope & {
  branchName: string;
  initialPage?: string;
  openImportRegister: (registerId: string) => void;
}) {
  const { t } = useTranslation();
  const { session } = scope;
  const op = useOperation(scope);
  const [initial, setInitial] = useState<ReportWindow>();
  const [orderSale, setOrderSale] = useState<string>();
  const [page, setPage] = useState(initialPage || "till");
  const money = useMoney(session);
  const admin = ["owner", "admin"].includes(session.role);
  const q = useSaleRead<Overview>(
    { session, branch_id: scope.branch_id, register_id: scope.register_id },
    { action: "overview" },
    op.revision,
  );
  // Only the badges follow this read, so a form being filled in never reloads
  const live = useSaleRead<Overview>(
    { session, branch_id: scope.branch_id, register_id: scope.register_id },
    { action: "overview" },
    op.revision,
    30000,
  );
  const pending = live.data ?? q.data;
  const tabs = [
    "till",
    ...(["owner", "manager"].includes(session.role) ||
    q.data?.orders ||
    q.data?.attribution
      ? ["orders"]
      : []),
    ...(scope.register_id ? ["imports"] : []),
    "history",
    "ask",
    ...(session.team && session.role !== "admin" ? ["incentives"] : []),
    ...(session.team && scope.register_id && session.role !== "admin"
      ? ["team"]
      : []),
    ...(session.customers ? ["member"] : []),
    ...(session.role === "cashier" ? [] : ["review", "report", "check"]),
    ...(session.customers && (session.role === "owner" || q.data?.campaigns)
      ? ["campaigns"]
      : []),
    ...(admin && session.customers ? ["program"] : []),
    ...(session.role === "owner" ? ["assign"] : []),
  ];
  const [last, setLast] = useState<Partial<Record<Group, string>>>({});
  const groups = (Object.keys(GROUPS) as Group[])
    .map((name) => ({
      name,
      tabs: GROUPS[name].filter((k) => tabs.includes(k)),
    }))
    .filter((group) => group.tabs.length);
  const group = groups.find((g) => g.tabs.includes(page)) ?? groups[0];
  const waiting = (k: string) =>
    k === "review"
      ? (pending?.pending_reviews ?? 0)
      : k === "orders"
        ? (pending?.pending_orders ?? 0)
        : 0;
  function show(k: string) {
    setInitial(undefined);
    setOrderSale(undefined);
    setPage(k);
    q.refresh();
    live.refresh();
    op.fail("");
    op.dismiss();
  }
  const result = op.result;
  if (op.unknown)
    return (
      <section className="panel grid gap-3" role="alert">
        <strong>{t("pos.uncertain")}</strong>
        <code className="break-all">{op.unknown}</code>
        <ErrorNotice error={op.error} />
        <Button
          disabled={op.busy}
          variant="select"
          onClick={() => op.send(null)}
        >
          {t("pos.status")}
        </Button>
        {op.retry && (
          <Button disabled={op.busy} onClick={() => op.send(op.retry)}>
            {t("retry")}
          </Button>
        )}
        {op.error === "not_found" && (
          <Button
            disabled={op.busy}
            onClick={async () => {
              if (await confirmAction(t("pos.checked"))) op.clear();
            }}
          >
            {t("pos.checked")}
          </Button>
        )}
      </section>
    );
  return (
    <>
      <div className="grid gap-3 border-b pb-4 print:hidden">
        <div
          role="group"
          aria-label={t("pos.groups.label")}
          className="grid grid-cols-2 gap-1 rounded-lg bg-secondary p-1 sm:flex"
        >
          {groups.map(({ name, tabs: inside }) => (
            <Button
              key={name}
              className="flex-1"
              variant={name === group.name ? "select" : "ghost"}
              aria-pressed={name === group.name}
              disabled={op.busy}
              onClick={() => {
                if (name !== group.name) show(last[name] ?? inside[0]);
              }}
            >
              {t("pos.groups." + name)}
              <Pending count={inside.reduce((sum, k) => sum + waiting(k), 0)} />
            </Button>
          ))}
        </div>
        <div
          role="group"
          aria-label={t("pos.groups." + group.name)}
          className="flex flex-wrap gap-2"
        >
          {group.tabs.map((k) => (
            <Button
              key={k}
              variant={k === page ? "select" : "default"}
              aria-pressed={k === page}
              disabled={op.busy}
              onClick={() => {
                setLast({ ...last, [group.name]: k });
                show(k);
              }}
            >
              {t("pos." + k)}
              <Pending count={waiting(k)} />
            </Button>
          ))}
        </div>
      </div>
      {result && (
        <div
          role="status"
          className="panel space-y-2 [overflow-wrap:anywhere] print:hidden"
        >
          <strong>
            {t("saved")} · <ShortId id={result.id} />
          </strong>
          {result.points != null && (
            <p>
              {t("pos.points")} · {result.points}
            </p>
          )}
          {result.held && <p>{t("pos.held")}</p>}
          {result.difference != null && (
            <p>
              {t("pos.difference")} · {money(result.difference)}
            </p>
          )}
          {result.code && (
            <>
              <p>{t("pos.handoff")}</p>
              <QRCodeSVG
                size={208}
                level="M"
                marginSize={4}
                bgColor="#ffffff"
                fgColor="#000000"
                value={result.code}
              />
              <code>{result.code}</code>
            </>
          )}
          <Button className="block" onClick={op.dismiss}>
            {t("close")}
          </Button>
        </div>
      )}
      <ErrorNotice error={op.error} />
      <fieldset
        key={page + op.revision}
        disabled={op.busy}
        aria-busy={op.busy}
        className={
          page === "report"
            ? "min-w-0 space-y-4"
            : "min-w-0 space-y-4 print:hidden"
        }
      >
        <Suspense fallback={<p role="status">{t("loading")}</p>}>
          <Section
            initial={initial}
            orderSale={orderSale}
            openOrder={
              tabs.includes("orders")
                ? (saleId) => {
                    setOrderSale(saleId);
                    setPage("orders");
                  }
                : undefined
            }
            openImport={(regId) => {
              if (regId === scope.register_id) setPage("imports");
              else openImportRegister(regId);
            }}
            openReport={(window) => {
              setInitial(window);
              setPage("report");
            }}
            q={q}
            branchName={branchName}
            page={page}
            desk={{ ...scope, op }}
          />
        </Suspense>
      </fieldset>
    </>
  );
}

function Section({
  initial,
  orderSale,
  openOrder,
  openImport,
  openReport,
  q,
  page,
  desk,
  branchName,
}: {
  initial?: ReportWindow;
  orderSale?: string;
  openOrder?: (saleId: string) => void;
  openImport?: (registerId: string) => void;
  openReport: (window: ReportWindow) => void;
  q: ReturnType<typeof useSaleRead<Overview>>;
  page: string;
  desk: Desk;
  branchName: string;
}) {
  const { session, register_id, op, branch_id } = desk;
  const { t } = useTranslation();
  const time = useTime(session);
  const money = useMoney(session);
  if (page === "ask")
    return (
      <StaffChat
        openReport={openReport}
        session={session}
        branch_id={branch_id}
        register_id={register_id}
      />
    );
  if (page === "incentives")
    return <Incentives {...desk} openOrder={openOrder} />;
  if (page === "team" && register_id)
    return <Team {...desk} register_id={register_id} />;
  if (!q.data) return <Loading {...q} />;
  const { shift, can_operate, frozen } = q.data;
  if (page === "orders") return <Orders {...desk} initialSale={orderSale} />;
  if (page === "imports")
    return (
      <Imports
        session={session}
        branch_id={branch_id}
        register_id={register_id}
      />
    );
  if (page === "check") return <Check {...desk} />;
  if (page === "report") return <Reports {...desk} initial={initial} />;
  if (page === "assign")
    return <Assignments {...desk} branchName={branchName} />;
  if (page === "review") return <Decisions {...desk} openImport={openImport} />;
  if (page === "history") return <RequestForm {...desk} />;
  if (frozen) return <p role="alert">{t("pos.frozen")}</p>;
  if (page === "campaigns") return <Campaigns {...desk} />;
  if (page === "program") return <Program {...desk} />;
  if (page === "member") return <Member {...desk} />;
  if (!register_id) return <p>{t("pos.select")}</p>;
  if (!can_operate && !shift) return <p>{t("pos.permission")}</p>;
  if (!shift) return <ShiftForm desk={desk} action="open" />;
  return (
    <>
      <section className="panel flex flex-wrap items-center justify-between gap-3">
        <div>
          <strong>
            {t("pos.opened")} · {time(shift.opened)}
          </strong>
          <p>
            {t("pos.expected")} · {money(shift.expected, shift.currency)}
          </p>
          {(q.data.open_shift_requests ?? 0) > 0 && (
            <p role="alert" className="mt-1 text-sm font-medium">
              {t("pos.openShiftRequestsWarning", {
                count: q.data.open_shift_requests,
              })}
            </p>
          )}
        </div>
        <Button
          onClick={() => {
            op.fail("");
            q.refresh();
          }}
        >
          {t("refresh")}
        </Button>
      </section>
      {shift.actor_id === session.id && can_operate ? (
        <>
          <Purchase {...desk} attribution={q.data.attribution} />
          <div className="grid gap-4 md:grid-cols-2">
            <ShiftForm desk={desk} action="cash" />
            <ShiftForm desk={desk} action="close" />
          </div>
        </>
      ) : (
        <>
          <p>{t("pos.otherShift")}</p>
          {session.role !== "cashier" && (
            <ShiftForm desk={desk} action="close" />
          )}
        </>
      )}
    </>
  );
}

function Assignments({
  op,
  branch_id,
  branchName,
}: Desk & { branchName: string }) {
  const { t } = useTranslation();
  const pages = useCursor();
  const users = useRead<Page<User>>("users" + pages.query);
  if (!users.data) return <Loading {...users} />;
  return (
    <section className="panel space-y-3">
      <p>{t("pos.assignHint")}</p>
      {users.data.items
        .filter(
          (u) =>
            u.active &&
            u.role !== "seller" &&
            u.role !== "cashier" &&
            (!u.branch_id || u.branch_id === branch_id),
        )
        .map((u) => (
          <div className="flex flex-wrap items-center gap-2" key={u.id}>
            <strong className="mr-auto break-all">
              {u.username} · {t("roles." + u.role)}
            </strong>
            {[true, false].map((enabled) => (
              <Button
                key={String(enabled)}
                onClick={async () => {
                  if (
                    await confirmAction(
                      [
                        t("pos.validated"),
                        t(enabled ? "pos.grant" : "pos.withdraw"),
                        u.username,
                        [t("branch"), branchName || shortId(branch_id)]
                          .filter(Boolean)
                          .join(" · "),
                      ].join("\n"),
                    )
                  )
                    op.send({ action: "assign", target: u.id, enabled });
                }}
              >
                {t(enabled ? "pos.grant" : "pos.withdraw")}
              </Button>
            ))}
          </div>
        ))}
      <Pager
        pages={pages}
        next={users.data.next_cursor}
        refresh={users.refresh}
      />
    </section>
  );
}

function Check({ op, session, branch_id }: Desk) {
  const { t } = useTranslation();
  const time = useTime(session);
  const q = useSaleRead<{
    mismatches: number;
    failed_checks?: number;
    verified: number;
    pending_checks: number;
    oldest_check: number | null;
    last_check: number | null;
    open_requests: number;
    frozen: boolean;
  }>({ session, branch_id }, { action: "reconcile" });
  if (!q.data) return <Loading {...q} />;
  const failedChecks = q.data.failed_checks ?? 0;
  return (
    <section className="panel grid gap-4">
      <p>
        {t("pos.mismatches")} · {q.data.mismatches}
      </p>
      <p>
        {t("pos.failedChecks")} · {failedChecks}
      </p>
      {failedChecks > 0 && <p role="alert">{t("pos.failedChecksHint")}</p>}
      <p>
        {t("pos.open_requests")} · {q.data.open_requests}
      </p>
      <p>
        {t("pos.verifiedSeq")} · {q.data.verified}
      </p>
      <p>
        {t("pos.pendingChecks")} · {q.data.pending_checks}
      </p>
      <p>
        {t("pos.oldest")} ·{" "}
        {q.data.oldest_check ? time(q.data.oldest_check) : t("empty")}
      </p>
      <p>
        {t("pos.last")} ·{" "}
        {q.data.last_check ? time(q.data.last_check) : t("unknown")}
      </p>
      <Button onClick={q.refresh}>{t("refresh")}</Button>
      {q.data.frozen && (
        <>
          <p role="alert">{t("pos.frozen")}</p>
          {session.role === "owner" && !q.data.mismatches && (
            <form
              className="grid gap-3"
              onSubmit={async (e) => {
                e.preventDefault();
                const reason = new FormData(e.currentTarget).get("reason");
                if (await confirmAction(t("pos.checked")))
                  op.send({ action: "resume", reason });
              }}
            >
              <Field name="reason" />
              <Button>{t("pos.resume")}</Button>
            </form>
          )}
        </>
      )}
    </section>
  );
}
