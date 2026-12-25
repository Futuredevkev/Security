import { useState, useEffect, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Actions, Modal, ErrorNotice } from "./Common";
import { type Session, useWrite } from "./api";
import type { Access, Report } from "./Insights";
type Props = {
  session: Session;
  data: Report;
  id: string;
  query: string;
  refresh: () => void;
};
export function Tools(props: Props) {
  const { session, data, id, query, refresh } = props;
  const { t } = useTranslation();
  const [error, fail] = useState("");
  const [busy, setBusy] = useState(false);
  const downloadController = useRef<AbortController | null>(null);
  useEffect(() => () => downloadController.current?.abort(), []);
  async function download() {
    const controller = new AbortController();
    downloadController.current = controller;
    setBusy(true);
    fail("");
    try {
      const response = await fetch("/api/v1/insights/export?" + query, {
        method: "POST",
        mode: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: AbortSignal.any([
          controller.signal,
          AbortSignal.timeout(15000),
        ]),
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf,
        },
        body: "{}",
      });
      if (response.status === 401)
        window.dispatchEvent(new Event("session-expired"));
      if (!response.ok) {
        fail((await response.json()).detail);
        return;
      }
      const link = document.createElement("a");
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      link.href = URL.createObjectURL(blob);
      link.download = "insights.csv";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch {
      fail("unavailable");
    } finally {
      setBusy(false);
    }
  }
  function editor(a?: Access) {
    return (
      <Modal
        title={t("flow.access")}
        trigger={<Button>{a ? t("edit") : t("flow.add")}</Button>}
        render={(close) => (
          <Editor
            {...props}
            access={a}
            done={() => {
              close();
              refresh();
            }}
          />
        )}
      />
    );
  }
  return (
    <div className="space-y-4 print:hidden">
      <div className="flex flex-wrap gap-3">
        <Button onClick={() => window.print()}>{t("flow.print")}</Button>
        {data.export && (
          <Button disabled={busy || !data.total} onClick={download}>
            {t("flow.export")}
          </Button>
        )}
        {session.role === "owner" && data.cameras.length > 0 && (
          <>
            {editor()}
            <Modal
              title={t("flow.anchor")}
              trigger={
                <Button disabled={data.degraded || !data.live}>
                  {t("flow.anchor")}
                </Button>
              }
              render={(close) => (
                <Anchor
                  id={id}
                  csrf={session.csrf}
                  version={data.anchor_version}
                  done={() => {
                    close();
                    refresh();
                  }}
                />
              )}
            />
          </>
        )}
      </div>
      <ErrorNotice error={error} />
      {session.role === "owner" &&
        data.accesses.map((a) => (
          <div
            key={a.access_id}
            className="panel flex flex-wrap items-center justify-between gap-2"
          >
            <div className="min-w-0 break-words">
              <strong>
                {a.name} · v{a.version}
              </strong>
              <p>
                {a.camera} · {a.outside} → {a.inside}
              </p>
              <p>
                {t(
                  !a.enabled || !a.compatible
                    ? "flow.off"
                    : a.calibration
                      ? "flow.calibration"
                      : "flow.normal",
                )}
              </p>
            </div>
            {editor(a)}
          </div>
        ))}
    </div>
  );
}
function Editor({
  session,
  id,
  data,
  access,
  done,
}: Props & { access?: Access; done: () => void }) {
  const { t } = useTranslation();
  const command = useWrite(session.csrf);
  const [original] = useState(access);
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        command.write(
          "insights/access",
          {
            ...Object.fromEntries(form),
            installation_id: id,
            access_id: original?.access_id,
            version: original?.version ?? 0,
            enabled: form.has("enabled"),
            calibration: form.has("calibration"),
          },
          done,
        );
      }}
    >
      <label>
        {t("flow.camera")}
        <select name="camera" defaultValue={original?.camera}>
          {original && !data.cameras.includes(original.camera) && (
            <option>{original.camera}</option>
          )}
          {data.cameras.map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
      {(["name", "outside", "inside"] as const).map((k) => (
        <label key={k}>
          {t(k === "name" ? k : "flow." + k)}
          <Input
            required
            maxLength={96}
            name={k}
            defaultValue={original?.[k]}
          />
        </label>
      ))}
      {(["enabled", "calibration"] as const).map((k) => (
        <label className="flex" key={k}>
          <input
            type="checkbox"
            name={k}
            defaultChecked={original ? !!original[k] : true}
          />
          {t("flow." + k)}
        </label>
      ))}
      <p>{t("flow.hint")}</p>
      <Actions {...command} />
    </form>
  );
}
function Anchor({
  id,
  csrf,
  version,
  done,
}: {
  id: string;
  csrf: string;
  version: number;
  done: () => void;
}) {
  const { t } = useTranslation();
  const command = useWrite(csrf);
  const [original] = useState(version);
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        command.write(
          "insights/anchor",
          {
            installation_id: id,
            version: original,
            people: Number(form.get("people")),
            reason: form.get("reason"),
          },
          done,
        );
      }}
    >
      <label>
        {t("flow.people")}
        <Input type="number" required name="people" min={0} max={1000000} />
      </label>
      <label>
        {t("flow.reason")}
        <select name="reason">
          {["opening", "correction", "recovery"].map((k) => (
            <option value={k} key={k}>
              {t("flow." + k)}
            </option>
          ))}
        </select>
      </label>
      <Actions {...command} />
    </form>
  );
}
