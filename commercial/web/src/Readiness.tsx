import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { CheckCircle2, CircleDashed } from "lucide-react";
import { type Session, useRead, useWrite } from "./api";
import { Actions, ErrorNotice, Loading, Modal } from "./Common";
import { confirmAction } from "./Confirm";
import { useTime } from "./Monitoring";

interface Condition {
  name: string;
  met: boolean;
  /** Null for a check that the application does by itself. */
  review: null | { username?: string; ts?: number; note?: string };
}
interface Item {
  feature: string;
  state: "off" | "rehearsal" | "ready";
  conditions: Condition[];
}
interface State {
  items: Item[];
  can_review: boolean;
}
const LIST = JSON.stringify({ action: "list" });

/** Remind the people who use a feature that its owner has not cleared it yet. */
export function RehearsalNotice({
  session,
  feature,
}: {
  session: Session;
  feature: "team" | "incentives";
}) {
  const { t } = useTranslation();
  if (!session.rehearsal?.includes(feature)) return null;
  return (
    <p className="rounded-lg border border-amber-500/50 bg-amber-500/10 p-3">
      {t("readiness.notice")}
    </p>
  );
}

function Review({
  session,
  feature,
  condition,
  done,
}: {
  session: Session;
  feature: string;
  condition: Condition;
  done: () => void;
}) {
  const { t } = useTranslation();
  const save = useWrite(session.csrf);
  const name = t("readiness.condition." + condition.name);
  const target = { feature, review: condition.name };
  if (condition.met)
    return (
      <>
        <ErrorNotice error={save.error} />
        <Button
          disabled={save.busy}
          onClick={async () => {
            if (await confirmAction(t("readiness.withdrawConfirm", { name })))
              void save.write(
                "readiness",
                { action: "withdraw", ...target },
                done,
              );
          }}
        >
          {t("readiness.withdraw")}
        </Button>
      </>
    );
  return (
    <Modal
      title={name}
      trigger={<Button>{t("readiness.record")}</Button>}
      render={(close) => (
        <form
          className="grid gap-5"
          onSubmit={(e) => {
            e.preventDefault();
            const note = String(
              new FormData(e.currentTarget).get("note") ?? "",
            ).trim();
            void save.write(
              "readiness",
              { action: "approve", ...target, note },
              () => {
                close();
                done();
              },
            );
          }}
        >
          <p>{t("readiness.recordHint")}</p>
          <label>
            {t("readiness.note")}
            <Input
              name="note"
              required
              minLength={3}
              maxLength={200}
              pattern=".*\S.*\S.*\S.*"
            />
          </label>
          <Actions {...save} label="readiness.record" />
        </form>
      )}
    />
  );
}

export default function Readiness({ session }: { session: Session }) {
  const { t } = useTranslation();
  const time = useTime(session);
  const query = useRead<State>("readiness", 0, {
    body: LIST,
    csrf: session.csrf,
  });
  if (!query.data) return <Loading {...query} />;
  const { items, can_review } = query.data;
  const on = items.filter((item) => item.state !== "off");
  const off = items.filter((item) => item.state === "off");
  return (
    <div className="grid gap-4">
      <p>{t("readiness.hint")}</p>
      <div className="grid items-start gap-4 md:grid-cols-2">
        {on.map((item) => (
          <section
            key={item.feature}
            className="panel grid gap-3"
            aria-label={t("readiness.feature." + item.feature)}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="font-semibold">
                {t("readiness.feature." + item.feature)}
              </h2>
              <span
                className={
                  "rounded-full border px-2.5 py-0.5 text-xs font-medium " +
                  (item.state === "ready"
                    ? "border-green-700 text-green-800 dark:text-green-300"
                    : "border-amber-600 text-amber-800 dark:text-amber-300")
                }
              >
                {t("readiness.state." + item.state)}
              </span>
            </div>
            <ul className="grid gap-3">
              {item.conditions.map((condition) => (
                <li
                  key={condition.name}
                  className="flex flex-wrap items-start justify-between gap-2 border-t pt-3"
                >
                  <div className="flex min-w-0 flex-1 basis-48 gap-2">
                    {condition.met ? (
                      <CheckCircle2
                        size={18}
                        className="mt-0.5 shrink-0 text-green-700 dark:text-green-400"
                      />
                    ) : (
                      <CircleDashed
                        size={18}
                        className="mt-0.5 shrink-0 text-secondary-foreground"
                      />
                    )}
                    <div className="min-w-0 [overflow-wrap:anywhere]">
                      <p>
                        <span className="sr-only">
                          {t(
                            condition.met
                              ? "readiness.done"
                              : "readiness.missing",
                          )}
                          :{" "}
                        </span>
                        {t("readiness.condition." + condition.name)}
                      </p>
                      {condition.review?.ts && (
                        <p className="text-sm text-secondary-foreground">
                          {condition.review.username} ·{" "}
                          {time(condition.review.ts)}
                          <br />
                          {condition.review.note}
                        </p>
                      )}
                    </div>
                  </div>
                  {condition.review && can_review && (
                    <Review
                      session={session}
                      feature={item.feature}
                      condition={condition}
                      done={query.refresh}
                    />
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {off.length > 0 && (
        <p className="text-secondary-foreground">
          {t("readiness.off")}{" "}
          {off.map((item) => t("readiness.feature." + item.feature)).join(", ")}
        </p>
      )}
    </div>
  );
}
