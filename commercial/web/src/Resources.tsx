import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Pencil, Plus } from "lucide-react";
import {
  type Named,
  type Organization,
  type User,
  type Resource,
  type Session,
  type Page,
  type Role,
  useWrite,
  useRead,
} from "./api";
import {
  Actions,
  Credentials,
  Password,
  Modal,
  Loading,
  Pager,
  useCursor,
} from "./Common";
import { shortId } from "./ShortId";

function Name({ value }: { value?: string }) {
  const { t } = useTranslation();
  return (
    <label>
      {t("name")}
      <Input
        required
        pattern={".*\\S.*"}
        name="name"
        maxLength={96}
        defaultValue={value}
      />
    </label>
  );
}
export function OrganizationEditor({
  session,
  update,
}: {
  session: Session;
  update: (session: Session) => void;
}) {
  const { t } = useTranslation();
  const org = session.organization;
  const [copyStatus, setCopyStatus] = useState("copy");
  return (
    <section className="panel max-w-2xl space-y-5">
      <div className="flex items-center justify-between gap-3">
        <h2 className="break-all text-lg font-semibold">{org.name}</h2>
        {session.role === "owner" && (
          <Modal
            title={t("editOrganization")}
            trigger={
              <Button>
                <Pencil size={15} className="mr-2" />
                {t("edit")}
              </Button>
            }
            render={(close) => (
              <EditOrganization
                session={session}
                onSave={(organization) => {
                  update({ ...session, organization });
                  close();
                }}
              />
            )}
          />
        )}
      </div>
      <div className="grid gap-2">
        <label htmlFor="org-id">{t("organizationId")}</label>
        <div className="flex gap-2">
          <Input
            id="org-id"
            readOnly
            value={org.id}
            onFocus={(e) => e.currentTarget.select()}
          />
          <Button
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(org.id);
                setCopyStatus("copied");
              } catch {
                setCopyStatus("copyFailed");
              }
            }}
          >
            {t(copyStatus === "copied" ? "copied" : "copy")}
          </Button>
        </div>
      </div>
      {copyStatus === "copyFailed" && <p role="status">{t(copyStatus)}</p>}
      <p className="text-sm text-secondary-foreground">{t("idHint")}</p>
      <dl className="grid gap-4 sm:grid-cols-2">
        {(["timezone", "currency"] as const).map((k) => (
          <div key={k}>
            <dt className="text-secondary-foreground">{t(k)}</dt>
            <dd className="mt-1 font-medium">{org[k]}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
function EditOrganization({
  session,
  onSave,
}: {
  session: Session;
  onSave: (org: Organization) => void;
}) {
  const { t } = useTranslation();
  const org = session.organization;
  const save = useWrite(session.csrf);
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.write(
          "organization",
          {
            ...Object.fromEntries(new FormData(e.currentTarget)),
            version: org.version,
          },
          onSave,
          "PATCH",
        );
      }}
    >
      <Name value={org.name} />
      <label>
        {t("timezone")}
        <Input
          name="timezone"
          list="zones"
          required
          defaultValue={org.timezone}
        />
      </label>
      <datalist id="zones">
        {Intl.supportedValuesOf("timeZone").map((zone) => (
          <option key={zone} value={zone} />
        ))}
      </datalist>
      <label>
        {t("currency")}
        <select name="currency" defaultValue={org.currency}>
          {["UYU", "USD", "ARS", "BRL", "EUR"].map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      <Actions {...save} />
    </form>
  );
}

export function ParentPicker({
  register = false,
  branch,
  onSelect,
  business = false,
  value,
}: {
  business?: boolean;
  register?: boolean;
  branch?: string;
  onSelect?: (id: string, name: string) => void;
  value?: string | null;
}) {
  const { t } = useTranslation();
  const pages = useCursor();
  const query = useRead<Page<Named>>(
    (register ? "registers" : business ? "businesses" : "branches") +
      pages.query,
  );
  const [selected, setSelected] = useState(value ?? "");
  if (!query.data)
    return (
      <>
        <select required aria-label={t("loading")}>
          <option value="">{t("loading")}</option>
        </select>
        <Loading {...query} />
      </>
    );
  const { items: choices, next_cursor } = query.data;
  const items = branch
    ? choices.filter((row) => row.branch_id === branch)
    : choices;
  return (
    <div>
      <label>
        {t(register ? "client.register" : business ? "business" : "branch")}
        <select
          required
          name={
            register ? "register_id" : business ? "business_id" : "branch_id"
          }
          value={selected}
          onChange={(e) => {
            setSelected(e.target.value);
            onSelect?.(
              e.target.value,
              items.find((row) => row.id === e.target.value)?.name ?? "",
            );
          }}
        >
          <option value="">
            {t(items.length || next_cursor ? "choose" : "noParents")}
          </option>
          {selected && !items.some((x) => x.id === selected) && (
            <option value={selected}>{shortId(selected)}</option>
          )}
          {items.map((row) => (
            <option key={row.id} value={row.id}>
              {row.name}
              {items.some((x) => x.id !== row.id && x.name === row.name) &&
                " · " + shortId(row.id)}
            </option>
          ))}
        </select>
      </label>
      {(pages.cursor || next_cursor) && (
        <Pager pages={pages} next={next_cursor} refresh={query.refresh} />
      )}
    </div>
  );
}

type Row = User | Named;
function Editor({
  session,
  resource,
  row,
  done,
}: {
  session: Session;
  resource: Resource;
  row?: Row;
  done: () => void;
}) {
  const { t } = useTranslation();
  const user = row && "username" in row ? row : undefined;
  const [role, setRole] = useState<Role>(user?.role ?? "cashier");
  const [active, setActive] = useState<boolean>(user?.active ?? true);
  const [branchId, setBranchId] = useState<string>(user?.branch_id ?? "");
  const save = useWrite(session.csrf);
  const scopeChanging =
    Boolean(user) &&
    (!active ||
      (user?.branch_id != null &&
        (role === "admin" ||
          (branchId !== "" && branchId !== user.branch_id))));
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const fields = Object.fromEntries(new FormData(e.currentTarget));
    const body: Record<string, unknown> = { ...fields };
    if (resource === "users") {
      if (role === "admin") body.branch_id = null;
      if (row) {
        body.active = fields.active === "yes";
        if (!fields.password) delete body.password;
      }
    }
    if (row) body.version = row.version;
    save.write(
      resource + (row ? "/" + encodeURIComponent(row.id) : ""),
      body,
      done,
      row ? "PATCH" : "POST",
    );
  }
  return (
    <form className="grid gap-4" onSubmit={submit}>
      {resource === "users" ? (
        <>
          {user ? (
            <>
              <p className="break-all font-semibold">{user.username}</p>
              <Password optional />
            </>
          ) : (
            <Credentials />
          )}
          <label>
            {t("role")}
            <select
              name="role"
              value={role}
              onChange={(e) => setRole(e.target.value as Role)}
            >
              {(session.role === "owner"
                ? ["admin", "manager", "cashier", "seller"]
                : ["manager", "cashier", "seller"]
              ).map((r) => (
                <option key={r} value={r}>
                  {t("roles." + r)}
                </option>
              ))}
            </select>
          </label>
          {role !== "admin" && (
            <ParentPicker
              value={user?.branch_id}
              onSelect={(id) => setBranchId(id)}
            />
          )}
          {user && (
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                name="active"
                value="yes"
                checked={active}
                onChange={(e) => setActive(e.target.checked)}
              />
              {t("active")}
            </label>
          )}
          {scopeChanging && (
            <p role="alert" className="text-sm font-medium">
              {t("help.userScopeChangeWarning")}
            </p>
          )}
        </>
      ) : (
        <>
          <Name value={row && "name" in row ? row.name : undefined} />
          {!row && resource !== "businesses" && (
            <ParentPicker business={resource === "branches"} />
          )}
        </>
      )}
      <Actions {...save} />
    </form>
  );
}
export function Resources({
  session,
  resource,
}: {
  session: Session;
  resource: Resource;
}) {
  const { t } = useTranslation();
  const editable = ["admin", "owner"].includes(session.role);
  const pages = useCursor();
  const query = useRead<Page<Row>>(resource + pages.query);
  const [saved, setSaved] = useState(false);
  function editor(row?: Row) {
    const title = t((row ? "editRow." : "newRow.") + resource);
    return (
      <Modal
        title={title}
        trigger={
          row ? (
            <Button
              onClick={() => setSaved(false)}
              aria-label={
                t("edit") + " " + ("username" in row ? row.username : row.name)
              }
              size="icon"
              variant="ghost"
            >
              <Pencil size={17} />
            </Button>
          ) : (
            <Button variant="select" onClick={() => setSaved(false)}>
              <Plus size={17} className="mr-2" />
              {title}
            </Button>
          )
        }
        render={(close) => (
          <Editor
            {...{ session, resource, row }}
            done={() => {
              close();
              setSaved(true);
              query.refresh();
            }}
          />
        )}
      />
    );
  }
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-xl text-secondary-foreground">
          {t("help." + resource)}
        </p>
        {editable && editor()}
      </div>
      {saved && (
        <p
          role="status"
          className="mb-3 font-medium text-green-800 dark:text-green-300"
        >
          {t("saved")}
        </p>
      )}
      {!query.data ? (
        <Loading {...query} />
      ) : (
        <>
          <ul className="divide-y rounded-xl border">
            {query.data.items.map((row) => {
              const user = "username" in row;
              const canEdit =
                editable &&
                (!user ||
                  (row.id !== session.id &&
                    row.role !== "owner" &&
                    (session.role === "owner" || row.role !== "admin")));
              return (
                <li
                  key={row.id}
                  className="flex items-center justify-between gap-2 p-4 hover:bg-background_alt"
                >
                  <div className="min-w-0 space-y-1 [overflow-wrap:anywhere]">
                    <p className="font-medium">
                      {user ? row.username : row.name}
                    </p>
                    {user && (
                      <p>
                        {t("roles." + row.role)} ·{" "}
                        {t(row.active ? "active" : "inactive")}
                      </p>
                    )}
                    {!user && row.business_name && (
                      <p>
                        {t("business")} · {row.business_name}
                      </p>
                    )}
                    {row.branch_name && (
                      <p>
                        {t("branch")} · {row.branch_name}
                      </p>
                    )}
                    <details className="text-xs text-secondary-foreground">
                      <summary className="cursor-pointer py-1">
                        {t("identifiers")}
                      </summary>
                      <p className="select-all">{row.id}</p>
                      {!user && row.business_id && (
                        <p>
                          {t("business")} ·{" "}
                          <span className="select-all">{row.business_id}</span>
                        </p>
                      )}
                      {row.branch_id && (
                        <p>
                          {t("branch")} ·{" "}
                          <span className="select-all">{row.branch_id}</span>
                        </p>
                      )}
                    </details>
                  </div>
                  {canEdit && editor(row)}
                </li>
              );
            })}
            {!query.data.items.length && (
              <li className="p-8 text-center">{t("empty")}</li>
            )}
          </ul>
          <Pager
            pages={pages}
            next={query.data.next_cursor}
            refresh={query.refresh}
          />
        </>
      )}
    </>
  );
}
