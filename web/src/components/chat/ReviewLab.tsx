import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import axios from "axios";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

type Review = {
  sequence: string;
  decision: string;
  label: string;
  stamp: number;
  origin: string;
};
const states = ["closed", "open", "unknown"] as const;
type StateLabel = (typeof states)[number];
type Score = {
  matrix?: Record<StateLabel, Record<StateLabel, number>>;
  by_class?: Record<
    StateLabel,
    { precision: number | null; sensitivity: number | null }
  >;
  correct: number;
  samples: number;
  unsafe: number;
  coverage: number;
};
type Candidate = {
  version: string;
  status: string;
  reference: Score;
  score: Score;
  cutoff: number;
  train_end: number;
  validation_end: number;
  monitor?: { status: string; coverage_drop?: number };
};
type Snapshot = {
  camera: string;
  view: string;
  revision: number;
  ready: boolean;
  paused: boolean;
  samples: boolean;
  capture?: boolean;
  plans: boolean;
  image?: {
    status: string;
    at: number;
    prediction?: string | null;
    light: string;
    position: string;
    frozen: boolean;
  };
  projection?: {
    area: string;
    proposed: string;
    eligible: number;
    before: number;
    after: number;
    gain: number;
    singleLoss: number;
    insetCoverage: number;
    required: number;
    cost: number | null;
  };
  habit?: {
    fromReviews: boolean;
    minimum: number;
    intensity?: number;
    source: string;
    zone: string;
    revision: number;
    stamp: number;
    samples: number;
    status: string;
    observed: number | null;
    expected?: number;
    lower?: number;
    upper?: number;
    until: number | null;
  };
  synthetic: boolean;
  bytes: number;
  limit: number;
  days: number;
  previous: string | null;
  active: string | null;
  history: { ts: number; action: string; revision: number | null }[];
  cases: { id: string; created: number; state: string }[];
  trials?: {
    label: string;
    model: string;
    baseline: number;
    retained: number;
    lost: number;
    rejected: number;
    positives: number;
  }[];
  reviews: Review[];
  models: Candidate[];
};

export default function ReviewLab({
  cameras,
  session,
}: {
  cameras: string[];
  session: string;
}) {
  const { t, i18n } = useTranslation(["views/securityChat"]);
  const label = (key: string) => t("lab." + key);
  const [camera, select] = useState(cameras[0]);
  const [state, set] = useState<Snapshot>();
  const [busy, working] = useState(false);
  const [error, warn] = useState("");
  const [sequence, choose] = useState("");
  const [decision, decide] = useState("omission");
  const [outcome, mark] = useState("unknown");
  const [light, illuminate] = useState("day");
  const [position, locate] = useState("fixed");
  const [exceptionReason, note] = useState("");
  const [reason, explain] = useState("");
  const [when, date] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  const stamp = (time: number) =>
    new Date(time * 1000).toLocaleString(i18n.language);
  function reset() {
    choose("");
    decide("omission");
    mark("unknown");
    date("");
    explain("");
    note("");
  }
  async function send(action: string, version?: string) {
    if (active.current) return;
    const confirmed = [
      "exception",
      "calibrate",
      "sample",
      "examples",
      "activate",
      "approve",
      "rollback",
      "purge",
      "retire",
    ].includes(action);
    if (
      confirmed &&
      !window.confirm(
        t("lab.confirm", {
          action: label(action),
          camera,
          version: version ?? "",
        }),
      )
    )
      return;
    const controller = new AbortController();
    active.current = controller;
    working(true);
    warn("");
    try {
      const { data } = await axios.post<Snapshot>(
        "security-alerts/learning",
        {
          action,
          camera,
          session,
          revision: state?.revision ?? 0,
          version,
          confirmed,
          ...(action === "inspect" || action === "calibrate"
            ? { position, light }
            : {}),
          ...(action === "exception" ? { reason: exceptionReason } : {}),
          ...(action === "sample"
            ? { position, light, decision, label: outcome, reason }
            : {}),
          ...(action === "review"
            ? {
                sequence: sequence || undefined,
                decision,
                label: outcome,
                reason,
                stamp: when ? Math.floor(Date.parse(when) / 1000) : 0,
              }
            : {}),
        },
        { signal: controller.signal, timeout: 10000 },
      );
      if (data.camera !== camera || controller.signal.aborted) return;
      set(data);
      reset();
    } catch (e) {
      set(undefined);
      const status = axios.isAxiosError(e) ? e.response?.status : undefined;
      warn(
        status === 403
          ? "denied"
          : status === 423
            ? "pressure"
            : status === 507
              ? "quota"
              : status === 409
                ? "conflict"
                : "failed",
      );
    } finally {
      active.current = null;
      working(false);
    }
  }
  function percent(n: number | null | undefined) {
    return n == null
      ? t("unknown")
      : n.toLocaleString(i18n.language, {
          style: "percent",
          maximumFractionDigits: 1,
        });
  }
  const reviewed = new Set(state?.reviews.map((r) => r.sequence));
  return (
    <details className="rounded-lg border p-3">
      <summary className="cursor-pointer font-semibold">
        {label("title")}
      </summary>
      <p>{label("scope")}</p>
      <p role="status">
        {busy
          ? t("working")
          : error
            ? label(error)
            : state
              ? t("lab.version", { number: state.revision, view: state.view })
              : ""}
      </p>
      {busy && (
        <Button onClick={() => active.current?.abort()}>{t("cancel")}</Button>
      )}
      <fieldset disabled={busy} className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <label>
            {t("field.camera")}{" "}
            <select
              className="max-w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
              value={camera}
              onChange={(e) => {
                select(e.target.value);
                reset();
                set(undefined);
                warn("");
              }}
            >
              {cameras.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <Button onClick={() => send("read")}>{label("read")}</Button>
        </div>
        {state && (
          <>
            {state.trials?.map((trial) => (
              <div key={JSON.stringify([trial.model, trial.label])}>
                <p>{t("lab.trial", { ...trial })}</p>
                <p>
                  {label(
                    trial.lost || !trial.rejected ? "keepGate" : "studyGate",
                  )}
                </p>
              </div>
            ))}
            {state.habit && (
              <fieldset className="space-y-2">
                <legend className="font-semibold">{label("habit")}</legend>
                <p>
                  {label(state.habit.source)} · {state.habit.zone} ·{" "}
                  {stamp(state.habit.stamp)} · {label(state.habit.status)}
                </p>
                <p>
                  {t("lab.comparison", {
                    ...state.habit,
                    observed: state.habit.observed ?? t("unknown"),
                    expected: state.habit.expected ?? t("unknown"),
                    lower: state.habit.lower ?? t("unknown"),
                    upper: state.habit.upper ?? t("unknown"),
                  })}
                </p>
                {state.habit.fromReviews && <p>{label("fromReviews")}</p>}
                {state.habit.status === "learning" && (
                  <p>
                    {t("lab.minimumHistory", { minimum: state.habit.minimum })}
                  </p>
                )}
                {state.habit.intensity !== undefined && (
                  <p>
                    {t("lab.intensity", {
                      ratio: state.habit.intensity.toFixed(2),
                    })}
                  </p>
                )}
                {state.habit.status === "exception" && state.habit.until && (
                  <p>{stamp(state.habit.until)}</p>
                )}
                {state.habit.status === "anomaly" && (
                  <>
                    <label>
                      {label("reason")}
                      <Input
                        maxLength={120}
                        value={exceptionReason}
                        onChange={(e) => note(e.target.value)}
                      />
                    </label>
                    <Button
                      disabled={!exceptionReason.trim()}
                      onClick={() => send("exception")}
                    >
                      {label("exception")}
                    </Button>
                  </>
                )}
              </fieldset>
            )}
            {state.samples && (
              <fieldset className="min-w-0 space-y-2">
                <legend className="font-semibold">{label("image")}</legend>
                <p>{label("privacy")}</p>
                <label>
                  {label("position")}
                  <Input
                    maxLength={64}
                    value={position}
                    onChange={(e) => locate(e.target.value)}
                  />
                </label>
                <label>
                  {label("light")}{" "}
                  <select
                    className="max-w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                    value={light}
                    onChange={(e) => illuminate(e.target.value)}
                  >
                    {["day", "night", "infrared"].map((v) => (
                      <option key={v} value={v}>
                        {label(v)}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="flex flex-wrap gap-2">
                  {["calibrate", "inspect"].map((action) => (
                    <Button key={action} onClick={() => send(action)}>
                      {label(action)}
                    </Button>
                  ))}
                </div>
                {state.image && (
                  <p role="status">
                    {label(state.image.status)} · {stamp(state.image.at)} ·{" "}
                    {state.image.position} · {label(state.image.light)}{" "}
                    {state.image.frozen && label("freeze")}
                    {state.image.prediction &&
                      t("lab.prediction", {
                        state: t("code." + state.image.prediction),
                      })}
                  </p>
                )}
              </fieldset>
            )}
            {state.plans && (
              <div>
                <Button onClick={() => send("project")}>
                  {label("project")}
                </Button>
                {state.projection && (
                  <p role="status">
                    {t("lab.gain", {
                      ...state.projection,
                      cost: state.projection.cost ?? t("unknown"),
                    })}
                  </p>
                )}
              </div>
            )}
            {state.bytes > state.limit && (
              <p role="alert">{label("quotaHold")}</p>
            )}
            <p>
              {t("lab.usage", {
                bytes: state.bytes,
                limit: state.limit,
                days: state.days,
              })}{" "}
              ·{" "}
              {label(
                state.paused ? "paused" : state.ready ? "ready" : "pressure",
              )}
            </p>
            <div className="flex flex-wrap gap-2">
              {[
                "pause",
                "resume",
                "examples",
                "train",
                "monitor",
                "retire",
                "purge",
              ]
                .filter((k) =>
                  k === "examples"
                    ? state.synthetic &&
                      (!state.reviews.length ||
                        (!!state.active &&
                          state.reviews.length === 18 &&
                          state.reviews.every((r) =>
                            r.sequence.startsWith("fixture_"),
                          )))
                    : k === "pause"
                      ? !state.paused
                      : k === "resume"
                        ? state.paused
                        : ["monitor", "retire"].includes(k)
                          ? !!state.active
                          : true,
                )
                .map((k) => (
                  <Button
                    key={k}
                    variant="outline"
                    disabled={
                      ["train", "examples", "monitor"].includes(k) &&
                      (state.paused || !state.ready)
                    }
                    onClick={() => send(k)}
                  >
                    {label(k)}
                  </Button>
                ))}
            </div>
            <details>
              <summary>{label("history")}</summary>
              <ol>
                {state.history.map((h, i) => (
                  <li key={i}>
                    {stamp(h.ts)} ·{" "}
                    {label(
                      h.action
                        .replace(/^state_/, "")
                        .replace("habit_exception", "exception"),
                    )}{" "}
                    · {h.revision ?? t("unknown")}
                  </li>
                ))}
              </ol>
            </details>
            <h2 className="font-semibold">{label("queue")}</h2>
            <label className="block">
              {label("case")}
              <select
                className="block w-full max-w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                value={sequence}
                onChange={(e) => {
                  const id = e.target.value;
                  reset();
                  choose(id);
                  const row = state.reviews.find((r) => r.sequence === id);
                  decide(row?.decision ?? (id ? "uncertain" : "omission"));
                  mark(row?.label ?? "unknown");
                }}
              >
                <option value="">{label("omission")}</option>
                {state.cases
                  .filter((c) => !reviewed.has(c.id))
                  .map((c) => (
                    <option key={c.id} value={c.id}>
                      {stamp(c.created)} · {c.id}
                    </option>
                  ))}
                {state.reviews.map((r) => (
                  <option key={r.sequence} value={r.sequence}>
                    {stamp(r.stamp)} · {label(r.decision)} · {r.sequence}
                  </option>
                ))}
              </select>
            </label>
            {!sequence && (
              <label>
                {label("time")}
                <Input
                  type="datetime-local"
                  value={when}
                  onChange={(e) => date(e.target.value)}
                />
              </label>
            )}
            <div className="flex flex-wrap gap-2">
              <label>
                {label("decision")}{" "}
                <select
                  className="max-w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                  disabled={!sequence}
                  value={decision}
                  onChange={(e) => decide(e.target.value)}
                >
                  {[
                    "correct",
                    "false_positive",
                    "omission",
                    "wrong_label",
                    "uncertain",
                    "sensor_failure",
                    "insufficient",
                    "revoked",
                  ].map((d) => (
                    <option key={d} value={d}>
                      {label(d)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {label("state")}{" "}
                <select
                  className="max-w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                  value={outcome}
                  onChange={(e) => mark(e.target.value)}
                >
                  {["unknown", "open", "closed"].map((d) => (
                    <option key={d} value={d}>
                      {t("code." + d)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <label>
              {label("reason")}
              <Input
                maxLength={120}
                value={reason}
                onChange={(e) => explain(e.target.value)}
              />
            </label>
            <Button
              disabled={!reason.trim() || (!sequence && !when)}
              onClick={() => send("review")}
            >
              {label("review")}
            </Button>
            {state.capture && !sequence && (
              <div>
                <p>{label("sampleNote")}</p>
                <Button
                  disabled={
                    !reason.trim() ||
                    state.paused ||
                    !state.ready ||
                    ![
                      "correct",
                      "omission",
                      "wrong_label",
                      "false_positive",
                    ].includes(decision)
                  }
                  onClick={() => send("sample")}
                >
                  {label("sample")}
                </Button>
              </div>
            )}
            <h2 className="font-semibold">{label("models")}</h2>
            {state.models.map((m) => (
              <section className="space-y-2 border-t py-2" key={m.version}>
                <h3 className="break-all">
                  {label(m.status)} · {m.version}
                </h3>
                <p>
                  {t("field.end")} {stamp(m.cutoff)}
                </p>
                {(["reference", "score"] as const).map((k) => (
                  <div key={k}>
                    <p>
                      {label(k)} ·{" "}
                      {t("lab.metrics", {
                        ...m[k],
                        coverage: Math.round(100 * m[k].coverage),
                      })}
                    </p>
                    {m[k].matrix && m[k].by_class && (
                      <details className="min-w-0">
                        <summary className="cursor-pointer">
                          {label("breakdown")} · {label(k)}
                        </summary>
                        <p>
                          {t("lab.cuts", {
                            train: stamp(m.train_end),
                            validate: stamp(m.validation_end),
                          })}
                        </p>
                        <div
                          className="overflow-x-auto"
                          tabIndex={0}
                          role="region"
                          aria-label={label(k)}
                        >
                          <table className="w-full text-left">
                            <caption>{label("matrix")}</caption>
                            <thead>
                              <tr>
                                <th scope="col">{label("state")}</th>
                                {states.map((prediction) => (
                                  <th
                                    key={prediction}
                                    scope="col"
                                    className="p-1"
                                  >
                                    {t("code." + prediction)}
                                  </th>
                                ))}
                                <th scope="col" className="p-1">
                                  {label("precision")}
                                </th>
                                <th scope="col" className="p-1">
                                  {label("sensitivity")}
                                </th>
                              </tr>
                            </thead>
                            <tbody>
                              {states.map((actual) => (
                                <tr key={actual}>
                                  <th scope="row">{t("code." + actual)}</th>
                                  {states.map((prediction) => (
                                    <td key={prediction} className="p-1">
                                      {m[k].matrix?.[actual][prediction]}
                                    </td>
                                  ))}
                                  <td className="p-1">
                                    {percent(m[k].by_class?.[actual].precision)}
                                  </td>
                                  <td className="p-1">
                                    {percent(
                                      m[k].by_class?.[actual].sensitivity,
                                    )}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </details>
                    )}
                  </div>
                ))}
                {m.monitor && <p>{label(m.monitor.status)}</p>}
                {m.status === "shadow" && (
                  <Button
                    disabled={state.paused}
                    onClick={() => send("approve", m.version)}
                  >
                    {label("approve")}
                  </Button>
                )}
                {m.status === "approved" && (
                  <Button
                    disabled={state.paused || !state.ready}
                    onClick={() => send("activate", m.version)}
                  >
                    {label("activate")}
                  </Button>
                )}
                {state.previous === m.version && (
                  <Button onClick={() => send("rollback", m.version)}>
                    {label("rollback")}
                  </Button>
                )}
              </section>
            ))}
          </>
        )}
      </fieldset>
    </details>
  );
}
