import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { api, code } from "./api";
import { ErrorNotice } from "./Common";
import { type Scope, useMoney } from "./salesApi";
import { confirmAction } from "./Confirm";
import { ShortId } from "./ShortId";

type Batch = {
  id: string;
  token: string;
  revision: number;
  status: string;
  kind: string;
  currency: string;
  posted: number;
  count: number;
  amount: number;
  total: number;
  attempts: number;
  errors: number[];
  mapping: string[];
  conflict_reference?: string;
  excluded_references?: string[];
  rows: {
    reference: string;
    amount: number;
    currency: string;
    channel: string;
  }[];
};

export default function Imports({ session, branch_id, register_id }: Scope) {
  const { t } = useTranslation();
  const money = useMoney(session);
  const [kind, choose] = useState("csv");
  const [payload, edit] = useState("");
  const picker = useRef<HTMLInputElement>(null);
  const [file, select] = useState<File>();
  const [batch, show] = useState<Batch>();
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [reviewed, review] = useState(false);
  useEffect(() => {
    if (!register_id) return;
    const controller = new AbortController();
    wait(true);
    fail("");
    void api<Batch>("sales/import", {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
      },
      body: JSON.stringify({
        action: "status",
        branch_id,
        register_id,
      }),
    })
      .then((result) => {
        if (!controller.signal.aborted) show(result);
      })
      .catch((e) => {
        if (!controller.signal.aborted) fail(code(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) wait(false);
      });
    return () => controller.abort();
  }, [branch_id, register_id, session.csrf]);
  function reset() {
    review(false);
    show(undefined);
    fail("");
  }
  async function send(action: string) {
    wait(true);
    fail("");
    try {
      let source;
      if (action === "preview" || action === "approve") {
        if (file && file.size > (kind === "xlsx" ? 5550 : 7400))
          throw new Error("invalid_input");
        const content = file
          ? kind === "xlsx"
            ? btoa(
                String.fromCharCode(
                  ...new Uint8Array(await file.arrayBuffer()),
                ),
              )
            : await file.text()
          : payload;
        source = { kind, payload: content };
      }
      const result = await api<Batch>("sales/import", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf,
        },
        body: JSON.stringify({
          action,
          branch_id,
          register_id,
          source,
          token: batch?.token,
          revision: batch?.revision,
        }),
      });
      show(result);
      review(false);
      if (action !== "preview") {
        edit("");
        select(undefined);
        if (picker.current) picker.current.value = "";
      }
    } catch (e) {
      fail(code(e));
      review(false);
    } finally {
      wait(false);
    }
  }
  return (
    <fieldset
      disabled={busy}
      aria-busy={busy}
      className="panel grid min-w-0 gap-3"
    >
      <legend>{t("imports.title")}</legend>
      <p>{t("imports.help")}</p>
      <Button onClick={() => send("status")}>{t("imports.status")}</Button>
      <label>
        {t("imports.format")}
        <select
          value={kind}
          onChange={(e) => {
            choose(e.target.value);
            edit("");
            select(undefined);
            if (picker.current) picker.current.value = "";
            reset();
          }}
        >
          {["csv", "xlsx", "ocr", "pos-v1"].map((k) => (
            <option key={k} value={k}>
              {t("imports." + k)}
            </option>
          ))}
        </select>
      </label>
      {(kind === "xlsx" || kind === "csv") && (
        <input
          key={kind}
          ref={picker}
          aria-label={t("imports.file")}
          type="file"
          accept={"." + kind}
          onChange={(e) => {
            select(e.target.files?.[0]);
            edit("");
            reset();
          }}
        />
      )}
      {file && <p className="break-all">{file.name}</p>}
      {kind !== "xlsx" && (
        <label>
          {t("imports.input")}
          <textarea
            rows={5}
            maxLength={7400}
            value={payload}
            placeholder={t("imports.sample_" + kind)}
            onChange={(e) => {
              select(undefined);
              if (picker.current) picker.current.value = "";
              edit(e.target.value);
              reset();
            }}
          />
        </label>
      )}
      <Button disabled={!file && !payload} onClick={() => send("preview")}>
        {t("imports.preview")}
      </Button>
      {error.startsWith("invalid_row_") ? (
        <p role="alert">
          {t("imports.invalid")} {error.split("_").pop()}
        </p>
      ) : (
        <ErrorNotice error={error} />
      )}
      {batch && !batch.id && <p role="status">{t("imports.empty")}</p>}
      {batch?.id && (
        <>
          <p role="status" className="break-all">
            {t("imports." + batch.status)} · {t("imports." + batch.kind)} ·{" "}
            <ShortId id={batch.id} />
          </p>
          {batch.status === "conflict" && batch.conflict_reference && (
            <p role="alert" className="break-all font-medium">
              {t("imports.conflictReference", {
                reference: batch.conflict_reference,
              })}
            </p>
          )}
          {batch.status === "excluded" &&
            (batch.excluded_references?.length ?? 0) > 0 && (
              <p role="status" className="break-all text-sm">
                {t("imports.excludedReferences", {
                  references: batch.excluded_references?.join(", "),
                })}
              </p>
            )}
          <p>
            {t("imports.progress")} {batch.posted}/{batch.count} ·{" "}
            {money(batch.amount, batch.currency)} /{" "}
            {money(batch.total, batch.currency)} · {t("imports.attempts")}{" "}
            {batch.attempts}/3
          </p>
          <p>{batch.mapping.join(" → ")}</p>
          {batch.errors.length > 0 && (
            <p role="alert">
              {t("imports.errors")} {batch.errors.join(", ")}
            </p>
          )}
          <ol className="list-inside list-decimal break-all">
            {batch.rows.map((row, i) => (
              <li key={i}>
                {row.reference} · {money(row.amount, row.currency)} ·{" "}
                {t("imports." + row.channel)}
              </li>
            ))}
          </ol>
          {batch.status === "preview" && !batch.errors.length && (
            <>
              <label>
                <input
                  type="checkbox"
                  checked={reviewed}
                  onChange={(e) => review(e.target.checked)}
                />
                {t("imports.review")}
              </label>
              <Button disabled={!reviewed} onClick={() => send("approve")}>
                {t("imports.approve")}
              </Button>
            </>
          )}
          {batch.status === "pending" && (
            <>
              <Button onClick={() => send("sync")}>{t("imports.sync")}</Button>
              <Button onClick={() => send("offline")}>
                {t("imports.offline")}
              </Button>
            </>
          )}
          {batch.status === "paused" && (
            <Button onClick={() => send("retry")}>{t("imports.retry")}</Button>
          )}
          {session.role !== "cashier" &&
            ["paused", "pending", "conflict"].includes(batch.status) && (
              <Button
                onClick={async () => {
                  if (await confirmAction(t("imports.confirm")))
                    void send("resolve");
                }}
              >
                {t("imports.resolve")}
              </Button>
            )}
        </>
      )}
    </fieldset>
  );
}
