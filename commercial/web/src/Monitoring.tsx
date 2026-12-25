import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import {
  Table,
  TableHeader,
  TableBody,
  TableRow,
  TableHead,
  TableCell,
} from "@ui/table";
import { RefreshCw } from "lucide-react";
import {
  type Health,
  type Session,
  type Audit,
  type Page,
  useWrite,
  useRead,
} from "./api";
import { Actions, Loading, Modal, Pager, useCursor } from "./Common";

function Toggle({
  session,
  enabled,
  done,
}: {
  session: Session;
  enabled: boolean;
  done: () => void;
}) {
  const { t } = useTranslation();
  const save = useWrite(session.csrf);
  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        save.write("integration", { enabled: !enabled }, done);
      }}
    >
      <p>{t(enabled ? "stopHint" : "startHint")}</p>
      <Actions {...save} label={enabled ? "stop" : "start"} />
    </form>
  );
}
export function useTime(session: Session) {
  const { i18n } = useTranslation();
  const format = new Intl.DateTimeFormat(i18n.language, {
    timeZone: session.organization.timezone,
    dateStyle: "medium",
    timeStyle: "medium",
  });
  return (timestamp: number) => format.format(timestamp * 1000);
}

function Backups({
  backup,
  time,
}: {
  backup: Health["backup"];
  time: (timestamp: number) => string;
}) {
  const { t } = useTranslation();
  return (
    <section className="panel space-y-3" aria-label={t("backup.title")}>
      <h2 className="font-semibold">{t("backup.title")}</h2>
      {!backup.configured && <p>{t("backup.off")}</p>}
      {(["commercial", "video"] as const).map((name) => {
        const copy = backup[name];
        if (!copy) return null;
        return (
          <div key={name} className="border-t pt-3">
            <p className="flex items-center gap-2 font-medium">
              <span
                aria-hidden
                className={
                  "size-2 rounded-full " +
                  (copy.state === "ok" ? "bg-green-500" : "bg-red-500")
                }
              />
              {t("backup." + name)} · {t("backup.state." + copy.state)}
            </p>
            <p className="text-secondary-foreground">
              {copy.last_success
                ? t("backup.last", { when: time(copy.last_success) })
                : t("backup.never")}
            </p>
            {copy.error && (
              <p>{t(["backup.error." + copy.error, "backup.error.failed"])}</p>
            )}
          </div>
        );
      })}
      {backup.configured && !backup.external && <p>{t("backup.sameDisk")}</p>}
    </section>
  );
}

export function HealthView({ session }: { session: Session }) {
  const { t, i18n } = useTranslation();
  const query = useRead<Health>("health");
  const time = useTime(session);
  if (!query.data) return <Loading {...query} />;
  const { ready, mqtt } = query.data;
  const label = t(mqtt.enabled ? "stop" : "start");
  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 font-semibold">
          <span
            className={
              "size-2 rounded-full " + (ready ? "bg-green-500" : "bg-red-500")
            }
          />
          {t(ready ? "ready" : "degraded")}
        </h2>
        <Button onClick={query.refresh}>
          <RefreshCw size={16} className="mr-2" />
          {t("refresh")}
        </Button>
      </div>
      {query.data.storage && (
        <dl className="panel grid gap-4 sm:grid-cols-3">
          {Object.entries(query.data.storage).map(([key, value]) => (
            <div key={key}>
              <dt className="text-secondary-foreground">
                {t("storage." + key)}
              </dt>
              <dd className="mt-1 font-medium tabular-nums">
                {value.toLocaleString(i18n.language)}
              </dd>
            </div>
          ))}
        </dl>
      )}
      <Backups backup={query.data.backup} time={time} />
      <div className="panel space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="font-semibold">
            {t("source")} · {t(["states." + mqtt.state, "unknown"])}
          </h2>
          {session.role === "owner" && mqtt.configured && (
            <Modal
              title={label}
              trigger={<Button>{label}</Button>}
              render={(close) => (
                <Toggle
                  session={session}
                  enabled={mqtt.enabled}
                  done={() => {
                    close();
                    query.refresh();
                  }}
                />
              )}
            />
          )}
        </div>
        <p className="text-secondary-foreground">
          {t(mqtt.configured ? "configured" : "notConfigured")}
        </p>
        {mqtt.installation_id && (
          <p className="break-all">
            {t("installation")} · {mqtt.installation_id}
          </p>
        )}
        {mqtt.configured && (
          <dl className="grid gap-4 border-t pt-4 sm:grid-cols-2 lg:grid-cols-3">
            {[
              "projected",
              "duplicates",
              "filtered",
              "rejected",
              "dropped",
              "outages",
              "failures",
              "queue_depth",
              "gap_since",
              "last_gap_end",
              "last_loss_at",
              "last_received_at",
              "lag_seconds",
            ].map((key) => {
              const value = mqtt[key];
              return (
                <div key={key}>
                  <dt className="text-secondary-foreground">
                    {t("metrics." + key)}
                  </dt>
                  <dd className="mt-1 font-medium tabular-nums">
                    {typeof value === "number"
                      ? [
                          "gap_since",
                          "last_gap_end",
                          "last_loss_at",
                          "last_received_at",
                        ].includes(key)
                        ? time(value)
                        : value.toLocaleString(i18n.language)
                      : t("unknown")}
                  </dd>
                </div>
              );
            })}
          </dl>
        )}
      </div>
    </div>
  );
}
export function AuditView({ session }: { session: Session }) {
  const { t } = useTranslation();
  const pages = useCursor();
  const query = useRead<Page<Audit>>("audit" + pages.query);
  const time = useTime(session);
  if (!query.data) return <Loading {...query} />;
  return (
    <>
      <p className="mb-4 text-secondary-foreground">
        {t("auditHint")} · {session.organization.timezone}
      </p>
      <div className="rounded-xl border">
        <Table>
          <TableHeader>
            <TableRow>
              {["when", "action", "actor", "target", "branch", "request"].map(
                (key) => (
                  <TableHead key={key} className="text-secondary-foreground">
                    {t(key)}
                  </TableHead>
                ),
              )}
            </TableRow>
          </TableHeader>
          <TableBody>
            {query.data.items.map((row) => (
              <TableRow key={row.seq}>
                <TableCell>{time(row.ts)}</TableCell>
                <TableCell className="font-medium">
                  {t("actions." + row.action, { defaultValue: row.action })}
                </TableCell>
                {[
                  row.actor_name ?? row.actor_id,
                  row.resource_id,
                  row.branch_name ?? row.branch_id,
                  row.request_id,
                ].map((value, i) => (
                  <TableCell className="min-w-32 break-all text-xs" key={i}>
                    {value ?? t("unknown")}
                  </TableCell>
                ))}
              </TableRow>
            ))}
            {!query.data.items.length && (
              <TableRow>
                <TableCell colSpan={6}>{t("empty")}</TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </div>
      <Pager
        pages={pages}
        next={query.data.next_cursor}
        refresh={query.refresh}
      />
    </>
  );
}
