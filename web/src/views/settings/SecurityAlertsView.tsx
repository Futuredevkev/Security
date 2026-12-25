import { useRestart } from "@/api/ws";
import ActivityIndicator from "@/components/indicators/activity-indicator";
import RestartDialog from "@/components/overlay/dialog/RestartDialog";
import { Button } from "@/components/ui/button";
import Heading from "@/components/ui/heading";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { cn } from "@/lib/utils";
import { SettingsPageProps } from "@/views/settings/SingleSectionPage";
import axios from "axios";
import { ReactNode, useEffect, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";
import useSWR from "swr";

type Value = string | number | boolean | null | undefined | Value[] | Item;
type Item = { [key: string]: Value };
type Saved = {
  settings: Item;
  restart_required: boolean;
  running: boolean;
  cameras: { name: string; zones: string[] }[];
};
type Problem = { field: string; message: string };
type Message = { after: number; channel: string; who: string; backup: boolean };
type Outcome = {
  mode: string;
  rules: {
    rule: number;
    severity: string;
    result: "alert" | "grouped" | "zone" | "mode" | "duration";
    messages?: Message[];
    calls?: { after: number; every: number; contacts: string[] } | null;
  }[];
};
type Reply = { problems: Problem[]; outcome: Outcome | null };
type Field = {
  key: string;
  type:
    | "text"
    | "number"
    | "time"
    | "secret"
    | "switch"
    | "select"
    | "list"
    | "numbers"
    | "many";
  /** Choices of a select or many field. An empty choice clears the value. */
  options?: (string | number)[];
  /** Whether the choices are codes to translate rather than names. */
  codes?: boolean;
};

const MODES = ["disarmed", "armed_home", "armed_away"];
const KINDS = ["intrusion", "glass_shatter", "audio_critical"];
const SEVERITIES = ["low", "medium", "high", "critical"];
const DAYS = [0, 1, 2, 3, 4, 5, 6];
const inputClass =
  "h-9 w-full min-w-0 rounded-md border border-input bg-background px-3 text-sm";

const select = (key: string, options: string[], codes = true): Field => ({
  key,
  type: "select",
  options,
  codes,
});
const text = (key: string): Field => ({ key, type: "text" });
const number = (key: string): Field => ({ key, type: "number" });
const secret = (key: string): Field => ({ key, type: "secret" });
const days: Field = { key: "days", type: "many", options: DAYS, codes: true };

// What each channel needs, and how it starts when it is switched on
const CHANNELS: { key: string; fields: Field[]; start: Item }[] = [
  { key: "push", fields: [{ key: "users", type: "list" }], start: {} },
  {
    key: "telegram",
    fields: [
      secret("token"),
      { key: "allowed_chat_ids", type: "numbers" },
      { key: "allowed_user_ids", type: "numbers" },
    ],
    start: {},
  },
  {
    key: "whatsapp",
    fields: [
      text("phone_number_id"),
      secret("token"),
      text("template"),
      text("template_language"),
      { key: "recipients", type: "list" },
    ],
    start: { template_language: "es" },
  },
  {
    key: "sms",
    fields: [
      text("account_sid"),
      secret("token"),
      text("sender"),
      text("messaging_service_sid"),
      { key: "recipients", type: "list" },
    ],
    start: {},
  },
  {
    key: "email",
    fields: [
      text("host"),
      number("port"),
      { key: "implicit_tls", type: "switch" },
      text("sender"),
      text("recipient"),
      secret("password"),
    ],
    start: { port: 587, implicit_tls: false },
  },
  {
    key: "webhook",
    fields: [text("url"), secret("secret"), text("header")],
    start: { header: "X-Security-Signature" },
  },
  {
    key: "voice",
    fields: [
      text("url"),
      secret("secret"),
      { key: "contacts", type: "list" },
      number("fallback_seconds"),
      { key: "immediate_critical", type: "switch" },
    ],
    start: { fallback_seconds: 45, immediate_critical: false },
  },
];

/** Drop the empty fields, which the recorder reads as "not set". */
function clean(value: Value): Value {
  if (Array.isArray(value)) return value.map(clean);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value)
      .filter(([, v]) => v !== null && v !== undefined && v !== "")
      .map(([key, v]) => [key, clean(v)]),
  );
}

const same = (a: Value, b: Value) =>
  JSON.stringify(clean(a)) === JSON.stringify(clean(b));

const items = (value: Value) => (value ?? []) as Item[];

function useText() {
  const { t, i18n } = useTranslation(["views/securityAlerts"]);
  // A missing key would otherwise show its technical name
  const optional = (key: string) =>
    i18n.exists(key, { ns: "views/securityAlerts" }) ? t(key) : "";
  return {
    t,
    optional,
    code: (value: string | number) =>
      t("codes." + value, { defaultValue: String(value) }),
    // Messages come from the recorder in English, one fixed text per mistake
    problem: ({ field, message }: Problem) => {
      const variable = /^Missing or invalid \{(\w+)\}$/.exec(message)?.[1];
      const key = message
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "_")
        .replace(/^_|_$/g, "");
      const description = variable
        ? t("problems.secret", { variable })
        : optional("problems." + key) || message;
      const [section, row] = field.split(".");
      const name = field.split(".").filter((part) => !/^\d+$/.test(part));
      const where = [
        section && optional("sections." + section),
        /^\d+$/.test(row ?? "") && t("row", { number: Number(row) + 1 }),
        name.length > 1 && t("fields." + name[name.length - 1]),
      ].filter(Boolean);
      return where.length
        ? `${where.join(" · ")}: ${description}`
        : description;
    },
  };
}

function ListInput({
  id,
  value,
  numeric,
  onChange,
}: {
  id: string;
  value: Value;
  numeric: boolean;
  onChange: (value: Value) => void;
}) {
  // Typed text keeps its commas while the list changes behind it
  const [typed, setTyped] = useState(() =>
    ((value ?? []) as Value[]).join(", "),
  );
  return (
    <Input
      id={id}
      className={inputClass}
      value={typed}
      onChange={(event) => {
        setTyped(event.target.value);
        onChange(
          event.target.value
            .split(",")
            .map((part) => part.trim())
            .filter(Boolean)
            .map((part) =>
              numeric && /^-?\d{1,15}$/.test(part) ? Number(part) : part,
            ),
        );
      }}
    />
  );
}

function FieldInput({
  field,
  value,
  onChange,
}: {
  field: Field;
  value: Value;
  onChange: (value: Value) => void;
}) {
  const { t, code, optional } = useText();
  const id = useId();
  const label = t("fields." + field.key);
  const hint = optional("hints." + field.key);
  const options = field.options ?? [];
  const name = (option: string | number) =>
    option === ""
      ? t("none." + field.key)
      : field.codes
        ? code(option)
        : String(option);

  if (field.type === "many") {
    const chosen = (value ?? []) as Value[];
    return (
      <fieldset className="min-w-0 sm:col-span-2 lg:col-span-3">
        <legend className="mb-1 text-sm">{label}</legend>
        <div className="flex flex-wrap gap-1">
          {options.map((option) => {
            const on = chosen.includes(option);
            return (
              <Button
                key={option}
                type="button"
                size="sm"
                variant={on ? "select" : "outline"}
                aria-pressed={on}
                onClick={() =>
                  onChange(
                    options.filter((other) =>
                      other === option ? !on : chosen.includes(other),
                    ),
                  )
                }
              >
                {name(option)}
              </Button>
            );
          })}
        </div>
        {hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}
      </fieldset>
    );
  }

  if (field.type === "switch")
    return (
      <div className="flex items-start gap-3 self-center">
        <Switch id={id} checked={!!value} onCheckedChange={onChange} />
        <label htmlFor={id} className="text-sm">
          {label}
          {hint && (
            <span className="block text-xs text-muted-foreground">{hint}</span>
          )}
        </label>
      </div>
    );

  let input: ReactNode;
  if (field.type === "select")
    input = (
      <select
        id={id}
        className={inputClass}
        value={(value as string) ?? ""}
        onChange={(event) => onChange(event.target.value || null)}
      >
        {/* Keep showing a camera or zone that no longer exists */}
        {(options.includes((value as string) ?? "")
          ? options
          : [(value as string) ?? "", ...options]
        ).map((option) => (
          <option key={option} value={option}>
            {option === "" && !options.includes("")
              ? t("choose")
              : name(option)}
          </option>
        ))}
      </select>
    );
  else if (field.type === "list" || field.type === "numbers")
    input = (
      <ListInput
        id={id}
        value={value}
        numeric={field.type === "numbers"}
        onChange={onChange}
      />
    );
  else {
    const isSecret = field.type === "secret";
    const shown = isSecret
      ? ((value as string) ?? "").replace(/^\{|\}$/g, "")
      : ((value as string | number) ?? "");
    input = (
      <Input
        id={id}
        className={inputClass}
        type={isSecret ? "text" : field.type}
        placeholder={isSecret ? "FRIGATE_" : undefined}
        autoComplete="off"
        value={shown}
        onChange={({ target }) => {
          if (field.type === "number")
            onChange(target.value === "" ? null : Number(target.value));
          else if (isSecret)
            onChange(target.value && `{${target.value.toUpperCase()}}`);
          else onChange(target.value);
        }}
      />
    );
  }
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="mb-1 block text-sm">
        {label}
      </label>
      {input}
      {(hint || field.type === "secret") && (
        <p className="mt-1 text-xs text-muted-foreground">
          {hint || t("hints.secretName")}
        </p>
      )}
    </div>
  );
}

function Fields({
  fields,
  value,
  onChange,
}: {
  fields: Field[];
  value: Item;
  onChange: (value: Item) => void;
}) {
  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {fields.map((field) => (
        <FieldInput
          key={field.key}
          field={field}
          value={value[field.key]}
          onChange={(next) => onChange({ ...value, [field.key]: next })}
        />
      ))}
    </div>
  );
}

type Advice = { code: string; seconds?: number; [key: string]: unknown };
type RuleQuality = {
  camera: string;
  zone: string | null;
  kind: string;
  min_duration_seconds: number;
  total: number;
  real: number;
  false_alarm: number;
  causes: Record<string, number>;
  advice: Advice[];
};

/** What people answered about each running rule, and what could change. */
function Quality({
  rules,
  onUse,
}: {
  rules: Item[];
  onUse: (index: number, seconds: number) => void;
}) {
  const { t, code } = useText();
  const { data } = useSWR<{
    days: number;
    needed: number;
    rules: RuleQuality[];
  }>("security-alerts/feedback", { revalidateOnFocus: false });
  if (!data?.rules.length) return null;
  return (
    <Section name="quality">
      <ul className="space-y-3">
        {data.rules.map((rule, position) => {
          const index = rules.findIndex(
            (item) =>
              item.camera === rule.camera &&
              (item.zone ?? null) === rule.zone &&
              item.kind === rule.kind &&
              item.min_duration_seconds === rule.min_duration_seconds,
          );
          const answers = rule.real + rule.false_alarm;
          return (
            <li
              key={position}
              className="space-y-1 rounded-md border border-secondary p-3 text-sm"
            >
              <p className="font-medium">
                {code(rule.kind)} · {rule.camera}
                {rule.zone && ` / ${rule.zone}`}
              </p>
              <p>
                {t("quality.counts", {
                  total: rule.total,
                  real: rule.real,
                  false: rule.false_alarm,
                  unanswered: rule.total - answers,
                })}
              </p>
              {Object.keys(rule.causes).length > 0 && (
                <p className="text-muted-foreground">
                  {Object.entries(rule.causes)
                    .map(
                      ([cause, count]) => `${t("causes." + cause)}: ${count}`,
                    )
                    .join(" · ")}
                </p>
              )}
              {answers < data.needed && (
                <p className="text-muted-foreground">
                  {t("quality.few", { needed: data.needed })}
                </p>
              )}
              {rule.advice.map((advice) => (
                <div
                  key={advice.code}
                  className="flex flex-wrap items-center gap-2 border-t border-secondary pt-2"
                >
                  <p className="min-w-0 flex-1">
                    {t("quality." + advice.code, advice)}
                    {advice.code === "duration" &&
                      " " +
                        t(
                          advice.real ? "quality.compared" : "quality.unproven",
                          {
                            real: advice.real,
                          },
                        )}
                  </p>
                  {advice.seconds !== undefined && index >= 0 && (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => onUse(index, advice.seconds as number)}
                    >
                      {t("quality.use", { seconds: advice.seconds })}
                    </Button>
                  )}
                </div>
              ))}
            </li>
          );
        })}
      </ul>
      <p className="text-xs text-muted-foreground">
        {t("quality.about", { days: data.days })}
      </p>
    </Section>
  );
}

/** A part that is off until someone switches it on. */
function Optional({
  name,
  fields,
  start,
  value,
  onChange,
}: {
  name: string;
  fields: Field[];
  start: Item;
  value: Item | null | undefined;
  onChange: (value: Item | null) => void;
}) {
  const { t } = useText();
  return (
    <div
      role="group"
      aria-label={t("sections." + name)}
      className="space-y-3 rounded-md border border-secondary p-3"
    >
      <div className="flex items-start gap-3">
        <Switch
          id={"channel-" + name}
          checked={!!value}
          onCheckedChange={(on) => onChange(on ? start : null)}
        />
        <label htmlFor={"channel-" + name} className="text-sm">
          {t("sections." + name)}
          <span className="block text-xs text-muted-foreground">
            {t("sectionHints." + name)}
          </span>
        </label>
      </div>
      {value && <Fields fields={fields} value={value} onChange={onChange} />}
    </div>
  );
}

function Section({ name, children }: { name: string; children: ReactNode }) {
  const { t, optional } = useText();
  const hint = optional("sectionHints." + name);
  const id = "security-" + name;
  return (
    <section
      aria-labelledby={id}
      className="space-y-4 rounded-lg border border-secondary bg-background_alt p-4"
    >
      <div>
        <h3 id={id} className="font-semibold">
          {t("sections." + name)}
        </h3>
        {hint && <p className="text-sm text-muted-foreground">{hint}</p>}
      </div>
      {children}
    </section>
  );
}

function Rows({
  name,
  value,
  blank,
  fields,
  onChange,
}: {
  name: string;
  value: Item[];
  blank: Item;
  fields: (item: Item) => Field[];
  onChange: (value: Item[]) => void;
}) {
  const { t } = useText();
  // Removing a row must not hand its typed text to the next one
  const [keys, setKeys] = useState(() => value.map((_, index) => index));
  return (
    <div className="space-y-3">
      {value.map((item, index) => (
        <div
          key={keys[index]}
          role="group"
          aria-label={`${t("sections." + name)} ${index + 1}`}
          className="space-y-3 rounded-md border border-secondary p-3"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-medium">
              {t("row", { number: index + 1 })}
            </span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              aria-label={t("removeRow", { number: index + 1 })}
              onClick={() => {
                setKeys(keys.filter((_, other) => other !== index));
                onChange(value.filter((_, other) => other !== index));
              }}
            >
              {t("remove")}
            </Button>
          </div>
          <Fields
            fields={fields(item)}
            value={item}
            onChange={(next) =>
              onChange(
                value.map((other, place) => (place === index ? next : other)),
              )
            }
          />
        </div>
      ))}
      <Button
        type="button"
        size="sm"
        variant="outline"
        onClick={() => {
          setKeys([...keys, Math.max(-1, ...keys) + 1]);
          onChange([...value, blank]);
        }}
      >
        {t("add." + name)}
      </Button>
    </div>
  );
}

function Simulation({
  draft,
  cameras,
}: {
  draft: Item;
  cameras: Saved["cameras"];
}) {
  const { t, code, problem } = useText();
  const [situation, setSituation] = useState<Item>(() => {
    const now = new Date();
    now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
    return {
      camera: cameras[0]?.name,
      kind: "intrusion",
      seconds: 10,
      at: now.toISOString().slice(0, 16),
    };
  });
  const [reply, setReply] = useState<Reply>();
  const [busy, setBusy] = useState(false);
  const at = useId();
  useEffect(() => setReply(undefined), [draft, situation]);

  const run = async () => {
    setBusy(true);
    try {
      const { data } = await axios.post<Reply>("security-alerts/simulate", {
        settings: clean(draft),
        case: clean(situation),
      });
      setReply(data);
    } catch {
      toast.error(t("simulation.failed"), { position: "top-center" });
    } finally {
      setBusy(false);
    }
  };
  const zones =
    cameras.find(({ name }) => name === situation.camera)?.zones ?? [];
  const outcome = reply?.outcome;
  return (
    <Section name="simulation">
      <Fields
        fields={[
          select(
            "camera",
            cameras.map(({ name }) => name),
            false,
          ),
          select("kind", KINDS),
          ...(situation.kind === "intrusion"
            ? [select("zone", ["", ...zones], false), number("seconds")]
            : []),
        ]}
        value={situation}
        onChange={(next) =>
          setSituation({
            ...next,
            zone:
              next.camera === situation.camera && next.kind === "intrusion"
                ? next.zone
                : null,
          })
        }
      />
      <div className="max-w-xs">
        <label htmlFor={at} className="mb-1 block text-sm">
          {t("fields.at")}
        </label>
        <Input
          id={at}
          type="datetime-local"
          className={inputClass}
          value={situation.at as string}
          onChange={(event) =>
            setSituation({ ...situation, at: event.target.value })
          }
        />
      </div>
      <Button
        variant="select"
        disabled={busy || !situation.camera || !situation.at}
        onClick={run}
      >
        {t("simulation.run")}
      </Button>
      <div aria-live="polite" className="space-y-3 text-sm">
        {!!reply?.problems.length && (
          <div role="alert" className="space-y-1 text-danger">
            <p className="font-medium">{t("simulation.problems")}</p>
            <ul className="list-disc pl-5">
              {reply.problems.map((item, index) => (
                <li key={index}>{problem(item)}</li>
              ))}
            </ul>
          </div>
        )}
        {outcome && (
          <>
            <p>{t("simulation.mode", { mode: code(outcome.mode) })}</p>
            {!outcome.rules.length && (
              <p className="font-medium">{t("simulation.noRule")}</p>
            )}
            <ul className="space-y-3">
              {outcome.rules.map((rule) => (
                <li key={rule.rule} className="space-y-1">
                  <p className={cn(rule.result === "alert" && "font-medium")}>
                    {t("simulation.rule", { number: rule.rule + 1 })}{" "}
                    {t("simulation.results." + rule.result)}
                  </p>
                  {rule.result === "alert" &&
                    !rule.messages?.length &&
                    !rule.calls && (
                      <p className="text-danger">{t("simulation.nobody")}</p>
                    )}
                  {!!rule.messages?.length && (
                    <ul className="list-disc pl-5">
                      {rule.messages.map((item, index) => (
                        <li key={index}>
                          {t(
                            item.backup
                              ? "simulation.backup"
                              : "simulation.message",
                            {
                              seconds: item.after,
                              channel: t("sections." + item.channel),
                              who: item.who || t("simulation.usual"),
                            },
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                  {rule.calls && (
                    <p>
                      {t("simulation.calls", {
                        seconds: rule.calls.after,
                        contacts: rule.calls.contacts.join(", "),
                      })}
                    </p>
                  )}
                </li>
              ))}
            </ul>
            {!!draft.dry_run && (
              <p className="text-muted-foreground">{t("simulation.dryRun")}</p>
            )}
            {!draft.enabled && (
              <p className="text-muted-foreground">
                {t("simulation.disabled")}
              </p>
            )}
          </>
        )}
      </div>
    </Section>
  );
}

function Editor({
  saved,
  onSaved,
  setUnsavedChanges,
}: {
  saved: Saved;
  onSaved: () => Promise<unknown>;
  setUnsavedChanges?: (dirty: boolean) => void;
}) {
  const { t, problem } = useText();
  const [draft, setDraft] = useState(saved.settings);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [restarting, setRestarting] = useState(false);
  const { send: sendRestart } = useRestart();

  const changed = useMemo(
    () =>
      Object.keys(draft).filter(
        (key) => !same(draft[key], saved.settings[key]),
      ),
    [draft, saved.settings],
  );
  const dirty = changed.length > 0;
  useEffect(() => {
    setUnsavedChanges?.(dirty);
    return () => setUnsavedChanges?.(false);
  }, [dirty, setUnsavedChanges]);

  const set = (key: string) => (value: Value) =>
    setDraft((current) => ({ ...current, [key]: value }));
  const names = items(draft.responders)
    .map(({ name }) => name as string)
    .filter(Boolean);
  const cameras = saved.cameras.map(({ name }) => name);

  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const values = clean(draft) as Item;
      // Only what changed is written, so hand-made settings stay untouched
      await axios.put("config/set", {
        requires_restart: 1,
        config_data: {
          security_alerts: Object.fromEntries(
            ["enabled", ...changed]
              .filter((key) => key in values)
              .map((key) => [key, values[key]]),
          ),
        },
        replace_paths: changed.map((key) => "security_alerts." + key),
      });
      toast.success(t("saved"), { position: "top-center" });
      await onSaved();
    } catch (reason) {
      const message =
        axios.isAxiosError(reason) && reason.response?.data?.message;
      setError(
        problem({
          field: "",
          message: String(message || t("saveFailed")).replace(
            /^Error saving config: /,
            "",
          ),
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  const sendTest = async () => {
    setBusy(true);
    try {
      await axios.post("security-alerts/test-notification");
      toast.success(t("test.sent"), { position: "top-center" });
    } catch {
      toast.error(t("test.failed"), { position: "top-center" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-5xl space-y-4">
      {saved.restart_required && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning p-4 text-sm"
        >
          <span>{t("restart.needed")}</span>
          <Button size="sm" onClick={() => setRestarting(true)}>
            {t("restart.now")}
          </Button>
        </div>
      )}
      <Section name="general">
        <Fields
          fields={[
            { key: "enabled", type: "switch" },
            { key: "dry_run", type: "switch" },
            select("base_mode", MODES),
            text("timezone"),
            select("language", ["es", "en"]),
            text("public_url"),
          ]}
          value={draft}
          onChange={setDraft}
        />
      </Section>
      <Section name="schedules">
        <Rows
          name="schedules"
          value={items(draft.schedules)}
          blank={{
            days: DAYS,
            start: "20:00",
            end: "08:00",
            mode: "armed_away",
          }}
          fields={() => [
            days,
            { key: "start", type: "time" },
            { key: "end", type: "time" },
            select("mode", MODES),
          ]}
          onChange={set("schedules")}
        />
      </Section>
      <Section name="rules">
        <Rows
          name="rules"
          value={items(draft.rules)}
          blank={{
            camera: cameras[0],
            kind: "intrusion",
            modes: ["armed_home", "armed_away"],
            severity: "high",
            min_duration_seconds: 0,
            correlation_seconds: 0,
            verify: true,
          }}
          fields={(rule) => {
            const zones =
              saved.cameras.find(({ name }) => name === rule.camera)?.zones ??
              [];
            return [
              select("camera", cameras, false),
              select("kind", KINDS),
              ...(rule.kind === "intrusion"
                ? [
                    select("zone", ["", ...zones], false),
                    number("min_duration_seconds"),
                  ]
                : [number("correlation_seconds")]),
              select("severity", SEVERITIES),
              { key: "modes", type: "many", options: MODES, codes: true },
            ];
          }}
          onChange={(next) => {
            const before = items(draft.rules);
            set("rules")(
              next.map((rule, index) => {
                const intrusion = rule.kind === "intrusion";
                const moved =
                  next.length === before.length &&
                  rule.camera !== before[index].camera;
                return {
                  ...rule,
                  zone: intrusion && !moved ? rule.zone : null,
                  min_duration_seconds: intrusion
                    ? rule.min_duration_seconds
                    : 0,
                  correlation_seconds: intrusion ? 0 : rule.correlation_seconds,
                };
              }),
            );
          }}
        />
      </Section>
      {saved.running && (
        <Quality
          rules={items(draft.rules)}
          onUse={(index, seconds) =>
            set("rules")(
              items(draft.rules).map((rule, position) =>
                position === index
                  ? { ...rule, min_duration_seconds: seconds }
                  : rule,
              ),
            )
          }
        />
      )}
      <Section name="equipment">
        <Optional
          name="tamper"
          fields={[
            { key: "cameras", type: "many", options: cameras },
            { key: "night_vision", type: "many", options: cameras },
            select("severity", SEVERITIES),
            number("interval_seconds"),
            number("confirm_seconds"),
          ]}
          start={
            (saved.settings.tamper as Item) ?? {
              cameras: [],
              night_vision: [],
              severity: "high",
              interval_seconds: 30,
              confirm_seconds: 120,
            }
          }
          value={draft.tamper as Item | null | undefined}
          onChange={set("tamper")}
        />
      </Section>
      <Section name="channels">
        {CHANNELS.map(({ key, fields, start }) => (
          <Optional
            key={key}
            name={key}
            fields={fields}
            start={(saved.settings[key] as Item) ?? start}
            value={draft[key] as Item | null | undefined}
            onChange={set(key)}
          />
        ))}
        {saved.running && (
          <div className="space-y-1">
            <Button variant="outline" disabled={busy} onClick={sendTest}>
              {t("test.send")}
            </Button>
            <p className="text-xs text-muted-foreground">{t("test.hint")}</p>
          </div>
        )}
        <Optional
          name="summary"
          fields={[
            { key: "time", type: "time" },
            ...(draft.telegram ? [number("telegram")] : []),
            ...(draft.email ? [{ key: "email", type: "switch" } as Field] : []),
          ]}
          start={(saved.settings.summary as Item) ?? { time: "08:00" }}
          value={draft.summary as Item | null | undefined}
          onChange={set("summary")}
        />
      </Section>
      <Section name="responders">
        <Rows
          name="responders"
          value={items(draft.responders)}
          blank={{ push: false }}
          fields={() => [
            text("name"),
            text("user"),
            ...(draft.push ? [{ key: "push", type: "switch" } as Field] : []),
            ...(draft.telegram ? [number("telegram_chat_id")] : []),
            ...(draft.whatsapp ? [text("whatsapp")] : []),
            ...(draft.sms ? [text("sms")] : []),
            ...(draft.email ? [text("email")] : []),
            ...(draft.voice ? [text("voice_contact")] : []),
          ]}
          onChange={set("responders")}
        />
      </Section>
      <Section name="shifts">
        {names.length ? (
          <Rows
            name="shifts"
            value={items(draft.shifts)}
            blank={{
              days: DAYS,
              start: "20:00",
              end: "08:00",
              cameras: [],
              primary: [],
              backup: [],
            }}
            fields={() => [
              days,
              { key: "start", type: "time" },
              { key: "end", type: "time" },
              { key: "cameras", type: "many", options: cameras },
              { key: "primary", type: "many", options: names },
              { key: "backup", type: "many", options: names },
            ]}
            onChange={set("shifts")}
          />
        ) : (
          <p className="text-sm">{t("needResponders")}</p>
        )}
        <Fields
          fields={[
            number("backup_after_seconds"),
            number("ack_timeout_seconds"),
            number("cooldown_seconds"),
          ]}
          value={draft}
          onChange={setDraft}
        />
      </Section>
      <Simulation draft={draft} cameras={saved.cameras} />
      <div className="sticky bottom-0 flex flex-wrap items-center gap-2 border-t border-secondary bg-background py-3">
        <Button variant="select" disabled={!dirty || busy} onClick={save}>
          {t("save")}
        </Button>
        <Button
          variant="outline"
          disabled={!dirty || busy}
          onClick={() => void onSaved()}
        >
          {t("undo")}
        </Button>
        {error && (
          <p role="alert" className="text-sm text-danger">
            {error}
          </p>
        )}
      </div>
      <RestartDialog
        isOpen={restarting}
        onClose={() => setRestarting(false)}
        onRestart={() => sendRestart("restart")}
      />
    </div>
  );
}

export default function SecurityAlertsView({
  setUnsavedChanges,
}: SettingsPageProps) {
  const { t } = useText();
  const { data, error, mutate } = useSWR<Saved>("security-alerts/settings", {
    revalidateOnFocus: false,
    revalidateOnReconnect: false,
    shouldRetryOnError: false,
  });
  // A fresh editor drops the draft and the text typed in its lists
  const [version, setVersion] = useState(0);
  return (
    <div className="scrollbar-container flex flex-col md:size-full md:overflow-y-auto md:px-2 md:pr-3">
      <Heading as="h4" className="mb-1 mt-2">
        {t("title")}
      </Heading>
      <p className="mb-4 max-w-5xl text-sm text-muted-foreground">
        {t("description")}
      </p>
      {data ? (
        <Editor
          key={version}
          saved={data}
          onSaved={async () => {
            await mutate();
            setVersion((current) => current + 1);
          }}
          setUnsavedChanges={setUnsavedChanges}
        />
      ) : error ? (
        <p role="alert" className="text-sm">
          {t("unavailable")}
        </p>
      ) : (
        <ActivityIndicator />
      )}
    </div>
  );
}
