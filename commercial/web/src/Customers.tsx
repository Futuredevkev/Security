import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { QRCodeSVG } from "qrcode.react";
import { ScanLine, UserPlus, ChevronRight, UserRound } from "lucide-react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { type Session, useRead, useWrite } from "./api";
import {
  Modal,
  Loading,
  Actions,
  Pager,
  useCursor,
  ErrorNotice,
} from "./Common";
import { ParentPicker } from "./Resources";
import { useTime } from "./Monitoring";
import { PrivateProfilePanel } from "./PrivateProfile";
import { confirmAction } from "./Confirm";
import { ShortId, shortId } from "./ShortId";

interface Match {
  id: string;
  name: string;
  version: number;
  visits: boolean;
}
interface Profile extends Match {
  language: "en" | "es-UY";
  active: boolean;
  credential: boolean;
  closure_requested?: boolean;
  created: number;
  count: number;
  last: number | null;
}
interface HistoryPage {
  profile: Profile;
  items: {
    seq: number;
    action: string;
    ts: number;
    notice: string | null;
    decision: boolean | null;
  }[];
  next: number | null;
}
interface Scope {
  session: Session;
  branch_id: string;
  register_id?: string;
}
interface Result {
  id: string;
  version: number;
  code?: string;
  title?: string;
  hint?: string;
}
type Change = "edit" | "issue" | "revoke" | "consent" | "close" | "erase";
type Done = (result: Result) => void;

export default function Customers({ session }: { session: Session }) {
  const { t } = useTranslation();
  const [branch, setBranch] = useState(session.branch_id);
  const [register, setRegister] = useState<string>();
  const cashier = session.role === "cashier";
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-2 print:hidden">
        {branch && session.branch_id ? (
          <Branch session={session} />
        ) : (
          <ParentPicker onSelect={setBranch} />
        )}
        {cashier && <ParentPicker register onSelect={setRegister} />}
      </div>
      {branch && (!cashier || register) ? (
        <Desk
          key={branch + register}
          session={session}
          branch_id={branch}
          register_id={register}
        />
      ) : (
        <p>{t("client.scope")}</p>
      )}
    </div>
  );
}
function Branch({ session }: { session: Session }) {
  const data = useRead<{ items: { id: string; name: string }[] }>("branches");
  const { t } = useTranslation();
  return data.data ? (
    <p className="self-center break-words">
      {t("branch")} ·{" "}
      {data.data.items.find((b) => b.id === session.branch_id)?.name}
    </p>
  ) : (
    <Loading {...data} />
  );
}
function Desk(scope: Scope) {
  const { t } = useTranslation();
  const [result, setResult] = useState<Result>();
  const [id, select] = useState("");
  const [revision, refresh] = useState(0);
  function done(value: Result) {
    setResult(value);
    refresh((n) => n + 1);
  }
  if (result?.code)
    return (
      <Credential
        value={result.code}
        title={result.title}
        hint={result.hint}
        clear={setResult}
      />
    );
  if (id)
    return (
      <Detail
        key={id + revision}
        scope={scope}
        id={id}
        back={() => {
          select("");
          setResult(undefined);
        }}
        saved={
          result ? (result.code === "" ? "client.reissue" : "saved") : undefined
        }
        done={done}
      />
    );
  return (
    <div className="space-y-5 print:hidden">
      {result && (
        <p role="status">{t(result.version === 1 ? "client.lost" : "saved")}</p>
      )}
      <section className="panel flex flex-wrap items-end gap-4">
        <Lookup key={revision} scope={scope} done={done} />
        <Modal
          title={t("client.enroll")}
          trigger={
            <Button>
              <UserPlus size={16} className="mr-2" />
              {t("client.enroll")}
            </Button>
          }
          render={(close) => (
            <Editor
              scope={scope}
              action="enroll"
              done={(r) => {
                close();
                done(r);
              }}
            />
          )}
        />
      </section>
      {scope.session.role !== "cashier" && (
        <Directory
          key={revision}
          scope={scope}
          select={(value) => {
            setResult(undefined);
            select(value);
          }}
        />
      )}
    </div>
  );
}
function Credential({
  value,
  title,
  hint,
  clear,
}: {
  value: string;
  title?: string;
  hint?: string;
  clear: (value: undefined) => void;
}) {
  const { t } = useTranslation();
  const heading = title ?? t("client.card");
  useEffect(() => {
    const timer = setTimeout(() => clear(undefined), 120000);
    return () => clearTimeout(timer);
  }, [clear]);
  return (
    <section className="panel mx-auto grid max-w-sm justify-items-center gap-4 text-center print:bg-white print:text-black">
      <h2 role="status" className="font-semibold">
        {heading}
      </h2>
      <QRCodeSVG
        size={208}
        level="M"
        marginSize={4}
        title={heading}
        value={value}
      />
      <code className="break-all font-mono">{value}</code>
      <p className="print:hidden">{hint ?? t("client.once")}</p>
      <div className="flex gap-2 print:hidden">
        <Button onClick={() => window.print()}>{t("flow.print")}</Button>
        <Button variant="select" onClick={() => clear(undefined)}>
          {t("close")}
        </Button>
      </div>
    </section>
  );
}
function Lookup({ scope, done }: { scope: Scope; done: Done }) {
  const { t } = useTranslation();
  const { session, ...location } = scope;
  const lookup = useWrite(session.csrf);
  const visit = useWrite(session.csrf);
  const [found, setFound] = useState<{ person: Match; code: string }>();
  const [notice, setNotice] = useState("");
  const [nonce, reset] = useState(0);
  useEffect(() => {
    if (!found) return;
    const timer = setTimeout(() => setFound(undefined), 60000);
    return () => clearTimeout(timer);
  }, [found]);
  return found ? (
    <div className="grid min-w-0 flex-1 basis-64 gap-3">
      <strong role="status" className="break-all">
        {found.person.name}
      </strong>
      <p>{t(found.person.visits ? "client.check" : "client.noVisits")}</p>
      {session.synthetic_assistance &&
        ["manager", "cashier"].includes(session.role) && (
          <Simulation
            scope={scope}
            person={found.person}
            code={found.code}
            finish={(value) => {
              setFound(undefined);
              setNotice(value);
            }}
          />
        )}
      <ErrorNotice error={visit.error} />
      <div className="flex flex-wrap gap-2">
        {found.person.visits && (
          <Button
            variant="select"
            disabled={visit.busy}
            onClick={() =>
              visit.write<Result>(
                "customers/write",
                {
                  ...location,
                  action: "visit",
                  code: found.code,
                  version: found.person.version,
                  confirmed: true,
                },
                done,
              )
            }
          >
            {t("client.visit")}
          </Button>
        )}
        <Button disabled={visit.busy} onClick={() => setFound(undefined)}>
          {t("cancel")}
        </Button>
      </div>
    </div>
  ) : (
    <form
      className="flex min-w-0 flex-1 basis-80 flex-wrap items-end gap-3"
      autoComplete="off"
      onSubmit={(e) => {
        e.preventDefault();
        const code = String(new FormData(e.currentTarget).get("code")).trim();
        setNotice("");
        reset((n) => n + 1);
        lookup.write<Match>(
          "customers/read",
          { ...location, action: "lookup", code },
          (person) => setFound({ person, code }),
        );
      }}
    >
      {notice && (
        <p role="status" className="basis-full">
          {t("simulation." + notice)}
        </p>
      )}
      <label className="flex-1 basis-52">
        {t("client.code")}
        <Input
          key={nonce}
          required
          name="code"
          pattern="[0-9a-fA-F]{32}"
          maxLength={32}
          type="password"
          autoComplete="off"
          spellCheck={false}
          disabled={lookup.busy}
        />
      </label>
      <Button variant="select" disabled={lookup.busy}>
        <ScanLine size={16} className="mr-2" />
        {t("client.lookup")}
      </Button>
      <ErrorNotice error={lookup.error} />
    </form>
  );
}
function useCustomer<T>(scope: Scope, payload: object) {
  return useRead<T>("customers/read", 0, {
    csrf: scope.session.csrf,
    body: JSON.stringify({ branch_id: scope.branch_id, ...payload }),
  });
}
function Directory({
  scope,
  select,
}: {
  scope: Scope;
  select: (id: string) => void;
}) {
  const { t } = useTranslation();
  const time = useTime(scope.session);
  const pages = useCursor();
  const [prefix, filter] = useState("");
  const query = useCustomer<{
    items: Pick<Profile, "id" | "name" | "created" | "active">[];
    next: string | null;
  }>(scope, {
    action: "search",
    prefix,
    cursor: pages.cursor,
  });
  return (
    <section className="panel space-y-4">
      <form
        autoComplete="off"
        className="flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          filter(String(new FormData(e.currentTarget).get("prefix")).trim());
          pages.reset();
          query.refresh();
        }}
      >
        <label className="flex-1 basis-48">
          {t("client.prefix")}
          <Input name="prefix" maxLength={96} />
        </label>
        <Button>{t("client.search")}</Button>
      </form>
      {!query.data ? (
        <Loading {...query} />
      ) : (
        <>
          {!query.data.items.length && <p>{t("empty")}</p>}
          <div className="divide-y">
            {query.data.items.map((person) => (
              <button
                key={person.id}
                className="flex w-full items-center justify-between gap-3 rounded-md px-2 py-3 text-left hover:bg-muted"
                onClick={() => select(person.id)}
              >
                <span className="grid min-w-0 gap-1 break-all">
                  <strong>{person.name}</strong>
                  <span className="text-xs text-secondary-foreground">
                    {t(person.active ? "active" : "inactive")} ·{" "}
                    {time(person.created)} · {person.id.slice(-8)}
                  </span>
                </span>
                <ChevronRight className="shrink-0" size={17} />
              </button>
            ))}
          </div>
          <Pager pages={pages} next={query.data.next} refresh={query.refresh} />
        </>
      )}
    </section>
  );
}
function Detail({
  scope,
  id,
  back,
  done,
  saved,
}: {
  scope: Scope;
  id: string;
  back: () => void;
  done: Done;
  saved?: string;
}) {
  const { t } = useTranslation();
  const pages = useCursor();
  const time = useTime(scope.session);
  const before = pages.cursor ? Number(pages.cursor) : undefined;
  const query = useCustomer<HistoryPage>(scope, {
    action: "history",
    id,
    before,
  });
  const owner = scope.session.role === "owner";
  const profile = query.data?.profile;
  const recovery = useWrite(scope.session.csrf);
  const canRecover =
    Boolean(profile?.active) &&
    !profile?.closure_requested &&
    Boolean(scope.session.sales) &&
    scope.session.role !== "cashier";
  function change(action: Change) {
    return (
      <Modal
        title={t("client." + action)}
        trigger={<Button>{t("client." + action)}</Button>}
        render={(close) => (
          <Editor
            scope={scope}
            action={action}
            profile={profile}
            done={(r) => {
              close();
              if (action === "erase" || (action === "close" && !owner)) back();
              done(action === "issue" && !r.code ? { ...r, code: "" } : r);
            }}
          />
        )}
      />
    );
  }
  return (
    <div className="space-y-4 print:hidden">
      <Button onClick={back}>{t("client.back")}</Button>
      {saved && <p role="status">{t(saved)}</p>}
      {!query.data || !profile ? (
        <Loading {...query} />
      ) : (
        <>
          <section className="panel grid gap-4">
            <div className="break-all">
              <h2 className="text-lg font-semibold">{profile.name}</h2>
              <p className="text-xs text-secondary-foreground">
                <ShortId id={profile.id} />
              </p>
            </div>
            <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {Object.entries({
                created: time(profile.created),
                preferred: t("client." + profile.language),
                credential: t(profile.credential ? "active" : "inactive"),
                registry: t(profile.active ? "active" : "inactive"),
                visits: t(profile.visits ? "active" : "inactive"),
                total: profile.count,
                last: profile.last ? time(profile.last) : t("empty"),
              }).map(([key, value]) => (
                <div key={key}>
                  <dt className="text-secondary-foreground">
                    {t("client." + key)}
                  </dt>
                  <dd className="font-semibold">{value}</dd>
                </div>
              ))}
            </dl>
            <div className="flex flex-wrap gap-2">
              {owner && scope.session.private_profiles && (
                <Modal
                  wide
                  title={t("privateProfile.title") + " · " + profile.name}
                  trigger={
                    <Button type="button">
                      <UserRound size={15} className="mr-1.5" />
                      {t("privateProfile.openButton")}
                    </Button>
                  }
                  render={() => (
                    <PrivateProfilePanel
                      session={scope.session}
                      branch_id={scope.branch_id}
                      customerId={profile.id}
                      alias={profile.name}
                      purpose="customer_request"
                    />
                  )}
                />
              )}
              {profile.closure_requested && (
                <p role="alert" className="basis-full text-sm font-medium">
                  {t("client.closureRequested")}
                </p>
              )}
              {canRecover &&
                (scope.session.portal
                  ? (["activate", "physical"] as const)
                  : (["physical"] as const)
                ).map((action) => (
                  <Button
                    key={action}
                    type="button"
                    disabled={recovery.busy}
                    onClick={async () => {
                      if (
                        !(await confirmAction(
                          t("pos.verified") + " · " + profile.name,
                        ))
                      )
                        return;
                      void recovery.write<{ id: string; code?: string }>(
                        "sales/write",
                        {
                          branch_id: scope.branch_id,
                          action,
                          customer_id: profile.id,
                        },
                        (res) =>
                          done({
                            id: profile.id,
                            version: profile.version,
                            code: res.code,
                            title: t("pos." + action),
                            hint: t("pos.handoff"),
                          }),
                      );
                    }}
                  >
                    {t("pos." + action)}
                  </Button>
                ))}
              {profile.active ? (
                <>
                  {scope.session.synthetic_assistance && (
                    <Removal scope={scope} person={profile} done={done} />
                  )}
                  {change("edit")}
                  {change("consent")}
                  {change("issue")}
                  {profile.credential && change("revoke")}
                  {change("close")}
                </>
              ) : (
                owner && change("erase")
              )}
            </div>
            <ErrorNotice error={recovery.error} />
          </section>
          <section className="panel space-y-3">
            <h2 className="font-semibold">
              {t("client.history")} · {scope.session.organization.timezone}
            </h2>
            {owner && scope.session.sales && (
              <CommercialExport scope={scope} id={profile.id} />
            )}
            {owner && (
              <Modal
                title={t("client.export")}
                trigger={<Button>{t("client.export")}</Button>}
                render={(close) => (
                  <ExportPage
                    scope={scope}
                    profile={profile}
                    before={before}
                    close={close}
                  />
                )}
              />
            )}
            <ol className="divide-y">
              {query.data.items.map((item) => (
                <li
                  key={item.seq}
                  className="flex flex-wrap justify-between gap-1 py-3"
                >
                  <span>
                    {t("actions.customer." + item.action)} {item.notice}{" "}
                    {item.decision != null &&
                      item.notice !== "simulation-v1" &&
                      t(item.decision ? "client.yes" : "client.no")}
                  </span>
                  <span className="text-secondary-foreground">
                    {time(item.ts)}
                  </span>
                </li>
              ))}
            </ol>
            <Pager
              pages={pages}
              next={query.data.next?.toString() ?? null}
              refresh={query.refresh}
            />
          </section>
        </>
      )}
    </div>
  );
}
function CommercialExport({ scope, id }: { scope: Scope; id: string }) {
  const { t } = useTranslation();
  const [before, setBefore] = useState<number>();
  const command = useWrite(scope.session.csrf);
  return (
    <>
      <Button
        disabled={command.busy}
        onClick={async () => {
          if (await confirmAction(t("client.exportHint")))
            command.write<{ items: unknown[]; next: number | null }>(
              "sales/read",
              {
                branch_id: scope.branch_id,
                action: "rights",
                customer_id: id,
                before,
              },
              (data) => {
                const link = document.createElement("a");
                link.href = URL.createObjectURL(
                  new Blob([JSON.stringify(data, null, 2)], {
                    type: "application/json",
                  }),
                );
                link.download = "history-" + (before ?? "first") + ".json";
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 1000);
                setBefore(data.next ?? undefined);
              },
            );
        }}
      >
        {t("pos.rights")} · {t(before ? "next" : "first")}
      </Button>
      <ErrorNotice error={command.error} />
    </>
  );
}
function ExportPage({
  scope,
  profile,
  before,
  close,
}: {
  scope: Scope;
  profile: Profile;
  before?: number;
  close: () => void;
}) {
  const { t } = useTranslation();
  const command = useWrite(scope.session.csrf);
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        command.write<HistoryPage>(
          "customers/read",
          {
            branch_id: scope.branch_id,
            action: "export",
            id: profile.id,
            before,
          },
          (data) => {
            const link = document.createElement("a");
            link.href = URL.createObjectURL(
              new Blob([JSON.stringify(data, null, 2)], {
                type: "application/json",
              }),
            );
            link.download = "customer-" + (before ?? "first") + ".json";
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            close();
          },
        );
      }}
    >
      <p className="break-all">
        {profile.name} · {shortId(profile.id)}
      </p>
      <p>{t("client.exportHint")}</p>
      <Actions {...command} label="client.export" />
    </form>
  );
}
function Editor({
  scope,
  action,
  profile,
  done,
}: {
  scope: Scope;
  action: Change | "enroll";
  profile?: Profile;
  done: Done;
}) {
  const { t, i18n } = useTranslation();
  const { session, ...location } = scope;
  const command = useWrite(session.csrf);
  const enroll = action === "enroll";
  return (
    <form
      autoComplete="off"
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        const fields = {
          name: form.get("name"),
          language: form.get("language"),
        };
        const visits = form.has("visits");
        const body = enroll
          ? { ...fields, consent: true, visits }
          : {
              id: profile?.id,
              version: profile?.version,
              ...(action === "edit"
                ? fields
                : action === "consent"
                  ? { visits: !profile?.visits }
                  : {}),
            };
        command.write<Result>(
          "customers/write",
          { ...location, action, ...body },
          done,
        );
      }}
    >
      {profile && (
        <strong className="break-all">
          {profile.name} · {shortId(profile.id)}
        </strong>
      )}
      {(enroll || action === "edit") && (
        <>
          <label>
            {t("client.alias")}
            <Input
              name="name"
              required
              maxLength={96}
              pattern={".*\\S.*"}
              defaultValue={profile?.name}
            />
          </label>
          <label>
            {t("client.preferred")}
            <select
              name="language"
              defaultValue={profile?.language ?? i18n.language}
            >
              {["en", "es-UY"].map((k) => (
                <option key={k} value={k}>
                  {t("client." + k)}
                </option>
              ))}
            </select>
          </label>
        </>
      )}
      {enroll ? (
        <>
          <p>{t("client.notice")}</p>
          <label className="flex items-start">
            <input type="checkbox" required />
            {t("client.accept")}
          </label>
          <label className="flex items-start">
            <input type="checkbox" name="visits" />
            {t("client.optional")}
          </label>
        </>
      ) : (
        <p>
          {t(
            "client.hint." +
              (action === "consent"
                ? profile?.visits
                  ? "withdraw"
                  : "allow"
                : action),
          )}
        </p>
      )}
      <Actions
        {...command}
        label={enroll ? "client.enroll" : "client.confirm"}
      />
    </form>
  );
}

function Simulation({
  scope,
  person,
  code,
  finish,
}: {
  scope: Scope;
  person: Match;
  code: string;
  finish: (result: string) => void;
}) {
  const { t } = useTranslation();
  const { session, branch_id, register_id } = scope;
  const request = useWrite(session.csrf);
  const [choice, choose] = useState("");
  const [answer, show] = useState("");
  const [consent, agree] = useState(false);
  const [voluntary, allow] = useState(false);
  const base = { branch_id, id: person.id, version: person.version, code };
  return (
    <details className="rounded-md border p-3">
      <summary className="cursor-pointer font-semibold">
        {t("simulation.title")}
      </summary>
      <fieldset disabled={request.busy} className="mt-3 grid gap-3">
        <p>{t("simulation.notice")}</p>
        {session.role === "manager" && (
          <>
            <label>
              <input
                type="checkbox"
                checked={consent}
                onChange={(e) => agree(e.target.checked)}
              />{" "}
              {t("simulation.consent")}
            </label>
            <Button
              disabled={!consent}
              onClick={() =>
                request.write<{ simulation: string }>(
                  "assistance",
                  {
                    ...base,
                    action: "simulate_enroll",
                    consent,
                    notice: "simulation-v1",
                  },
                  (r) => finish(r.simulation),
                )
              }
            >
              {t("simulation.enroll")}
            </Button>
          </>
        )}
        <label>
          {t("simulation.scenario")}
          <select
            className="block w-full"
            value={choice}
            onChange={(e) => {
              choose(e.target.value);
              show("");
              allow(false);
            }}
          >
            {[
              "",
              "clear",
              "noise",
              "occluded",
              "other",
              "similar",
              "missing",
            ].map((x) => (
              <option key={x} value={x}>
                {t("simulation." + (x || "select"))}
              </option>
            ))}
          </select>
        </label>
        <label>
          <input
            type="checkbox"
            checked={voluntary}
            onChange={(e) => allow(e.target.checked)}
          />{" "}
          {t("simulation.voluntary")}
        </label>
        <Button
          disabled={!choice || !voluntary}
          onClick={() => {
            show("");
            void request.write<{ simulation: string }>(
              "assistance",
              {
                ...base,
                register_id,
                action: "simulate_check",
                voluntary,
                scenario: choice,
              },
              (r) => {
                show(r.simulation);
                allow(false);
              },
            );
          }}
        >
          {t("simulation.check")}
        </Button>
        {answer && <p role="status">{t("simulation." + answer)}</p>}
        <ErrorNotice error={request.error} />
      </fieldset>
    </details>
  );
}

function Removal({
  scope,
  person,
  done,
}: {
  scope: Scope;
  person: Match;
  done: Done;
}) {
  const { t } = useTranslation();
  const request = useWrite(scope.session.csrf);
  return (
    <div>
      <Button
        disabled={request.busy}
        onClick={() =>
          request.write(
            "assistance",
            {
              action: "simulate_remove",
              branch_id: scope.branch_id,
              id: person.id,
              version: person.version,
            },
            () => done({ id: person.id, version: person.version + 1 }),
          )
        }
      >
        {t("simulation.remove")}
      </Button>
      <ErrorNotice error={request.error} />
    </div>
  );
}
