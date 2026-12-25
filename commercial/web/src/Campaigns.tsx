import { useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Bell, PhoneCall, Ticket, UserRound } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@ui/table";
import { api, type Session, useRead, useWrite } from "./api";
import { Loading, ErrorNotice, Modal } from "./Common";
import { type Scope, useMoney } from "./salesApi";
import { useTime } from "./Monitoring";
import { PrivateProfilePanel } from "./PrivateProfile";
import {
  type AwardVoucherSummary,
  badgeClass,
  describeNoticeStatus,
  ManualContactPanel,
  nextActionLabel,
  NoticeDetailPanel,
  NoticeOperationsDeck,
  type ReviewAwardRow,
} from "./RewardNotices";
import { confirmAction } from "./Confirm";
import { ShortId } from "./ShortId";

type Prize = { reward: string; kind: string; threshold: number; cost: number };
type NoticeMode = "local_only" | "manual" | "automatic";
type DeliveryStrategy = "preferred_with_fallback" | "all_authorized_channels";
type Rules = {
  name: string;
  start: string;
  end: string;
  metric: string;
  audience: string;
  sample: number;
  grace: number;
  cap: number;
  budget: number;
  visible: boolean;
  manual: boolean;
  prizes: Prize[];
  notice_mode?: NoticeMode;
  delivery_strategy?: DeliveryStrategy;
};
type Item = {
  id: string;
  state: string;
  version: number;
  rules: Rules;
  program: number;
};
type Data = {
  items: Item[];
  rewards: { id: string; name: string; stock?: number; remaining?: number }[];
  host: string;
  currency: string;
  zone: string;
  held: boolean;
  limits: {
    layers: Record<
      string,
      { version: number; rules: Record<string, boolean | null> }
    >;
    blocked: Record<string, string>;
  };
};
type Plan = {
  remaining: number;
  conflicts: { slot: number; rank: number; size: number }[];
  scores: Record<string, number>;
  ranks: Record<string, number>;
  awards: Record<string, number[]>;
};
type Review = {
  id: string;
  plan?: Plan;
  fixture?: Plan;
  changed?: boolean;
  claims?: string[];
  signals?: { id: string; tickets: number }[];
  receipt?: string;
  voucher_id?: string;
  voucher_code?: string;
  voucher_expires?: number;
  voucher_revoked?: boolean;
  awards?: ReviewAwardRow[];
  events?: { ts: number; action: string; subject?: string; reason?: string }[];
};

type VoucherEvidence =
  "in_person_verified" | "written_request" | "portal_support_ticket";

function CounterVoucherPanel({
  session,
  branch_id,
  campaignId,
  campaignVersion,
  awardId,
  alias,
  rewardName,
  hasPortalAccount,
  activeVoucher,
  onChanged,
}: {
  session: Session;
  branch_id: string;
  campaignId: string;
  campaignVersion: number;
  awardId: string;
  alias: string;
  rewardName: string;
  hasPortalAccount?: boolean;
  activeVoucher: AwardVoucherSummary | null | undefined;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const date = useTime(session);
  const op = useWrite(session.csrf);
  const [evidence, setEvidence] =
    useState<VoucherEvidence>("in_person_verified");
  const [verified, setVerified] = useState(false);
  const [withoutDevice, setWithoutDevice] = useState(
    hasPortalAccount === false,
  );
  const [revokeConfirmed, setRevokeConfirmed] = useState(false);
  const [issued, setIssued] = useState<{
    id: string;
    code: string;
    expires: number;
  } | null>(null);
  const [status, setStatus] = useState("");

  useEffect(() => {
    return () => {
      setIssued(null);
    };
  }, []);

  if (issued) {
    return (
      <div className="grid gap-3">
        <p className="text-sm font-medium">
          {alias} · {rewardName}
        </p>
        <div
          role="status"
          className="grid justify-items-center gap-3 rounded-lg border border-amber-500/50 bg-amber-500/10 p-4 text-center"
        >
          <p className="text-sm font-semibold">{t("campaign.voucherIssued")}</p>
          <p className="text-xs text-secondary-foreground">
            {t("campaign.voucherOneTimeWarning")}
          </p>
          <QRCodeSVG
            value={issued.code}
            marginSize={4}
            size={180}
            title={t("campaign.voucherCode")}
          />
          <code className="select-all break-all rounded bg-background px-2 py-1 font-mono text-sm">
            {issued.code}
          </code>
          <p className="text-xs text-secondary-foreground">
            {t("campaign.voucherExpires")}: {date(issued.expires)}
          </p>
          <Button
            type="button"
            variant="secondary"
            onClick={() => setIssued(null)}
          >
            {t("campaign.voucherHide")}
          </Button>
        </div>
      </div>
    );
  }

  return (
    <fieldset
      disabled={op.busy}
      aria-busy={op.busy}
      className="grid gap-4 text-sm"
    >
      <p className="font-medium">
        {alias} · {rewardName}
      </p>
      <p className="text-xs text-secondary-foreground">
        {t("campaign.voucherHelp")}
      </p>
      <ErrorNotice error={op.error} />
      {status && (
        <p role="status" className="rounded border border-selected p-2 text-xs">
          {status}
        </p>
      )}
      {activeVoucher ? (
        <div className="grid gap-3 rounded-lg border p-3">
          <div className="text-xs">
            <p className="font-semibold">{t("campaign.voucherActive")}</p>
            <p className="mt-1 text-secondary-foreground">
              {t("campaign.voucherExpires")}: {date(activeVoucher.expires)}
            </p>
            <p className="text-secondary-foreground">
              {t("privateProfile.requestEvidence")}:{" "}
              {t("privateProfile.evidence." + activeVoucher.evidence_ref)}
            </p>
            <p className="mt-1 text-secondary-foreground">
              {t("campaign.voucherNotRetrievable")}
            </p>
          </div>
          <label className="flex items-start gap-2 text-xs">
            <input
              type="checkbox"
              checked={revokeConfirmed}
              onChange={(e) => setRevokeConfirmed(e.target.checked)}
            />
            {t("campaign.voucherRevokeConfirm")}
          </label>
          <div>
            <Button
              type="button"
              variant="secondary"
              disabled={!revokeConfirmed}
              onClick={() => {
                setStatus("");
                op.write<Review>(
                  path,
                  {
                    branch_id,
                    action: "revoke_voucher",
                    id: campaignId,
                    version: campaignVersion,
                    award: awardId,
                    voucher_id: activeVoucher.id,
                  },
                  () => {
                    setRevokeConfirmed(false);
                    setStatus(t("campaign.voucherRevoked"));
                    onChanged();
                  },
                );
              }}
            >
              {t("campaign.revokeVoucher")}
            </Button>
          </div>
        </div>
      ) : (
        <form
          className="grid gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!verified) return;
            setStatus("");
            op.write<Review>(
              path,
              {
                branch_id,
                action: "issue_voucher",
                id: campaignId,
                version: campaignVersion,
                award: awardId,
                request_evidence: evidence,
                titular_verified_in_person: true,
                without_device: withoutDevice,
              },
              (res) => {
                if (res.voucher_id && res.voucher_code && res.voucher_expires) {
                  setIssued({
                    id: res.voucher_id,
                    code: res.voucher_code,
                    expires: res.voucher_expires,
                  });
                }
                setVerified(false);
                onChanged();
              },
            );
          }}
        >
          {hasPortalAccount === false ? (
            <p className="rounded border border-blue-500/40 bg-blue-500/10 p-2 text-xs">
              {t("campaign.voucherNoPortalNote")}
            </p>
          ) : (
            <p className="rounded border border-amber-500/40 bg-amber-500/10 p-2 text-xs">
              {t("campaign.voucherPortalExistsNote")}
            </p>
          )}
          <label>
            {t("privateProfile.requestEvidence")}
            <select
              value={evidence}
              onChange={(e) => setEvidence(e.target.value as VoucherEvidence)}
            >
              {(
                [
                  "in_person_verified",
                  "written_request",
                  "portal_support_ticket",
                ] as const
              ).map((opt) => (
                <option key={opt} value={opt}>
                  {t("privateProfile.evidence." + opt)}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-start gap-2 text-xs">
            <input
              type="checkbox"
              required
              checked={verified}
              onChange={(e) => setVerified(e.target.checked)}
            />
            {t("campaign.voucherVerifyCheck")}
          </label>
          {hasPortalAccount !== false && (
            <label className="flex items-start gap-2 text-xs">
              <input
                type="checkbox"
                checked={withoutDevice}
                onChange={(e) => setWithoutDevice(e.target.checked)}
              />
              {t("campaign.voucherWithoutDeviceCheck")}
            </label>
          )}
          <div>
            <Button type="submit" variant="select" disabled={!verified}>
              {t("campaign.issueVoucher")}
            </Button>
          </div>
        </form>
      )}
    </fieldset>
  );
}

const path = "sales/campaigns";
const metrics = [
  "spend",
  "days",
  "frequency",
  "average",
  "referrals",
  "streak",
];
const noticeModes: NoticeMode[] = ["manual", "local_only", "automatic"];
const deliveryStrategies: DeliveryStrategy[] = [
  "preferred_with_fallback",
  "all_authorized_channels",
];
const blank: Rules = {
  name: "",
  start: "",
  end: "",
  metric: "spend",
  audience: "all",
  sample: 2,
  grace: 7,
  cap: 1,
  budget: 0,
  visible: false,
  manual: false,
  prizes: [],
  notice_mode: "manual",
  delivery_strategy: "preferred_with_fallback",
};

export default function Campaigns({ session, branch_id }: Scope) {
  const { t } = useTranslation();
  const label = (key: string) => t("campaign." + key);
  const money = useMoney(session);
  const date = useTime(session);
  const owner = session.role === "owner";
  const q = useRead<Data>(path, 0, {
    csrf: session.csrf,
    body: JSON.stringify({ branch_id, action: "list" }),
  });
  const { write, busy, error } = useWrite(session.csrf);
  const [rules, edit] = useState(blank);
  const [review, show] = useState<Review>();
  const [fixture, setFixture] = useState("50,40,30,30,20");
  const [reason, setReason] = useState("claim");

  // Clear review projection whenever branch or active session changes.
  useEffect(() => {
    show(undefined);
  }, [branch_id, session.csrf]);

  const rewardNames = useMemo(() => {
    const map: Record<string, string> = {};
    for (const rew of q.data?.rewards ?? []) map[rew.id] = rew.name;
    return map;
  }, [q.data?.rewards]);

  if (!q.data) return <Loading {...q} />;
  const data = q.data;
  const run = (action: string, item?: Item, extra?: object) =>
    write<Review>(
      path,
      { branch_id, action, id: item?.id, version: item?.version, ...extra },
      (result) => {
        show(result);

        if (action !== "review") q.refresh();
      },
    );
  const refreshReview = (item: Item) => {
    void api<Review>(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: JSON.stringify({
        branch_id,
        action: "review",
        id: item.id,
        version: item.version,
      }),
    })
      .then((result) => show(result))
      .catch(() => undefined);
  };
  const options = (keys: string[]) =>
    keys.map((key) => (
      <option key={key} value={key}>
        {label(key)}
      </option>
    ));
  const plan = (p: Plan) => (
    <div className="grid gap-1">
      <strong>
        {label("remaining")} · {money(p.remaining, data.currency)}
      </strong>
      {p.conflicts.map((c) => (
        <p key={c.slot}>
          {label("shortage")} · {c.slot + 1} / {c.rank} / {c.size}
        </p>
      ))}
      {Object.keys(p.ranks)
        .sort((a, b) => p.ranks[a] - p.ranks[b])
        .slice(0, 100)
        .map((id) => (
          <p key={id} className="break-all">
            {p.ranks[id]} · <ShortId id={id} /> · {p.scores[id]} ·{" "}
            {p.awards[id]?.map((i) => i + 1).join(", ")}
          </p>
        ))}
    </div>
  );
  return (
    <fieldset disabled={busy} aria-busy={busy} className="grid min-w-0 gap-4">
      <h2>{t("pos.campaigns")}</h2>
      <p className="break-all">
        {label("source")} · {data.host} · {data.zone} · {data.currency}
      </p>
      {data.held && <p role="alert">{t("pos.held")}</p>}
      {data.rewards.some(
        (rew) =>
          rew.remaining != null && (rew.stock ?? 0) > 0 && rew.remaining <= 5,
      ) && (
        <section role="alert" className="panel space-y-1 text-sm">
          <strong>{t("pos.stockAlertsTitle")}</strong>
          {data.rewards
            .filter(
              (rew) =>
                rew.remaining != null &&
                (rew.stock ?? 0) > 0 &&
                rew.remaining <= 5,
            )
            .map((rew) => (
              <p key={rew.id}>
                {rew.name} ·{" "}
                {rew.remaining === 0
                  ? t("pos.stockOut")
                  : t("pos.stockLow", {
                      remaining: rew.remaining,
                      total: rew.stock ?? 0,
                    })}
              </p>
            ))}
        </section>
      )}
      <ErrorNotice error={error} />
      {owner && (
        <details className="panel">
          <summary>{label("restrictions")}</summary>
          {Object.entries(data.limits.layers).map(([level, layer]) => (
            <form
              className="grid gap-2 sm:grid-cols-2"
              key={level + layer.version}
              onSubmit={async (e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget);
                const restrictions = Object.fromEntries(
                  Array.from(form.entries()).map(([k, v]) => [
                    k,
                    v === "inherit" ? null : v === "allow",
                  ]),
                );
                if (
                  await confirmAction(
                    label("restrictions") + " · " + label(level),
                  )
                )
                  void run("restrict", undefined, {
                    level,
                    version: layer.version,
                    restrictions,
                  });
              }}
            >
              <h3>
                {label(level)} · {layer.version}
              </h3>
              {["rankings", "challenges", "rewards"].map((k) => (
                <label key={k}>
                  {label(k)}
                  <select
                    name={k}
                    defaultValue={
                      layer.rules[k] == null
                        ? "inherit"
                        : layer.rules[k]
                          ? "allow"
                          : "deny"
                    }
                  >
                    {options(["inherit", "allow", "deny"])}
                  </select>
                </label>
              ))}
              <Button type="submit">{label("restrict")}</Button>
            </form>
          ))}
        </details>
      )}
      {Object.entries(data.limits.blocked).map(([key, level]) => (
        <p key={key}>
          {label(key)} · {label("deny")} · {label(level)}
        </p>
      ))}
      {owner && session.reward_notices && (
        <NoticeOperationsDeck
          session={session}
          branch_id={branch_id}
          rewardNames={rewardNames}
          onChanged={() => {
            const activeItem = data.items.find((i) => i.id === review?.id);
            if (activeItem) refreshReview(activeItem);
          }}
        />
      )}
      {owner && (
        <details className="panel">
          <summary>{label("editor")}</summary>
          <form
            className="grid gap-3 sm:grid-cols-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run("draft", undefined, { rules });
            }}
          >
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              {["week", "month", "year"].map((period) => (
                <Button
                  key={period}
                  type="button"
                  disabled={!rules.start}
                  onClick={() => {
                    const end = new Date(rules.start);
                    if (period === "week") end.setUTCDate(end.getUTCDate() + 6);
                    if (period === "month")
                      end.setUTCMonth(end.getUTCMonth() + 1, 0);
                    if (period === "year") end.setUTCMonth(11, 31);
                    edit({ ...rules, end: end.toISOString().slice(0, 10) });
                  }}
                >
                  {label(period)}
                </Button>
              ))}
            </div>
            {(
              [
                "name",
                "start",
                "end",
                "budget",
                "cap",
                "sample",
                "grace",
              ] as const
            ).map((k) => (
              <label key={k}>
                {label(k)}
                <Input
                  required
                  type={
                    k === "name"
                      ? "text"
                      : k === "start" || k === "end"
                        ? "date"
                        : "number"
                  }
                  value={rules[k]}
                  onChange={(e) =>
                    edit({
                      ...rules,
                      [k]:
                        typeof rules[k] === "number"
                          ? Number(e.target.value)
                          : e.target.value,
                    })
                  }
                />
              </label>
            ))}
            {(["metric", "audience"] as const).map((k) => (
              <label key={k}>
                {label(k)}
                <select
                  value={rules[k]}
                  onChange={(e) => edit({ ...rules, [k]: e.target.value })}
                >
                  {options(
                    k === "metric" ? metrics : ["all", "inactive", "birthday"],
                  )}
                </select>
              </label>
            ))}
            <label>
              {label("noticeMode")}
              <select
                value={rules.notice_mode ?? "manual"}
                onChange={(e) =>
                  edit({
                    ...rules,
                    notice_mode: e.target.value as NoticeMode,
                  })
                }
              >
                {noticeModes.map((mode) => (
                  <option key={mode} value={mode}>
                    {t("campaign.noticeModes." + mode)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {label("deliveryStrategy")}
              <select
                value={rules.delivery_strategy ?? "preferred_with_fallback"}
                onChange={(e) =>
                  edit({
                    ...rules,
                    delivery_strategy: e.target.value as DeliveryStrategy,
                  })
                }
              >
                {deliveryStrategies.map((strategy) => (
                  <option key={strategy} value={strategy}>
                    {t("campaign.strategies." + strategy)}
                  </option>
                ))}
              </select>
            </label>
            {(["visible", "manual"] as const).map((k) => (
              <label key={k}>
                <input
                  type="checkbox"
                  checked={rules[k]}
                  onChange={(e) => edit({ ...rules, [k]: e.target.checked })}
                />{" "}
                {label(k)}
              </label>
            ))}
            <p className="text-xs text-secondary-foreground sm:col-span-2">
              {label("standingsNote")}
            </p>
            <p className="sm:col-span-2">{label("terms")}</p>
            {rules.prizes.map((p, i) => {
              const update = (patch: Partial<Prize>) =>
                edit({
                  ...rules,
                  prizes: rules.prizes.map((v, j) =>
                    i === j ? { ...v, ...patch } : v,
                  ),
                });
              return (
                <div key={i} className="grid gap-2">
                  <label>
                    {label("reward")} {i + 1}
                    <select
                      required
                      value={p.reward}
                      onChange={(e) => update({ reward: e.target.value })}
                    >
                      {data.rewards.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.name}
                          {v.remaining != null && v.stock != null
                            ? ` (${t("pos.stockShort", {
                                remaining: v.remaining,
                                total: v.stock,
                              })})`
                            : ""}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {label("kind")}
                    <select
                      value={p.kind}
                      onChange={(e) => update({ kind: e.target.value })}
                    >
                      {options(["top", "place", "goal", "community"])}
                    </select>
                  </label>
                  {(["threshold", "cost"] as const).map((k) => (
                    <label key={k}>
                      {label(k)}
                      <Input
                        type="number"
                        min={1}
                        required
                        value={p[k]}
                        onChange={(e) =>
                          update({ [k]: Number(e.target.value) })
                        }
                      />
                    </label>
                  ))}
                  <Button
                    type="button"
                    onClick={() =>
                      edit({
                        ...rules,
                        prizes: rules.prizes.filter((_, j) => j !== i),
                      })
                    }
                  >
                    {label("remove")}
                  </Button>
                </div>
              );
            })}
            <Button
              type="button"
              disabled={!data.rewards.length || rules.prizes.length >= 8}
              onClick={() =>
                edit({
                  ...rules,
                  prizes: [
                    ...rules.prizes,
                    {
                      reward: data.rewards[0].id,
                      kind: "top",
                      threshold: 3,
                      cost: 100,
                    },
                  ],
                })
              }
            >
              {label("add")}
            </Button>
            <Button type="submit" variant="select">
              {label("draft")}
            </Button>
          </form>
        </details>
      )}
      {owner && (
        <label>
          {label("fixture")}
          <Input value={fixture} onChange={(e) => setFixture(e.target.value)} />
        </label>
      )}
      <label>
        {label("reason")}
        <select value={reason} onChange={(e) => setReason(e.target.value)}>
          {options([
            "claim",
            "return",
            "duplicate",
            "split",
            "conflict",
            "verified",
          ])}
        </select>
      </label>
      <Button
        onClick={() => {
          show(undefined);
          q.refresh();
        }}
      >
        {t("refresh")}
      </Button>
      {data.items.map((item) => {
        const r = item.rules;
        const current = review?.id === item.id ? review : undefined;
        const actions: Record<string, string[]> = {
          draft: ["simulate"],
          simulated: ["simulate", "approve"],
          active: ["pause", "close"],
          paused: ["resume"],
        };
        const noticeMode = r.notice_mode ?? "manual";
        const deliveryStrategy =
          r.delivery_strategy ?? "preferred_with_fallback";
        return (
          <section
            key={item.id}
            className="panel grid min-w-0 gap-3 break-words"
          >
            <h3 className="font-semibold">
              {r.name} · {label(item.state)} · {item.version}
            </h3>
            <p>
              {r.start} / {r.end} · {label(r.metric)} · {label(r.audience)} ·{" "}
              {money(r.budget, data.currency)} · {label("cap")} {r.cap} ·{" "}
              {label("grace")} {r.grace} · {label("program")} {item.program}
              {r.visible && " · " + label("visible")}
              {r.manual && " · " + label("manual")}
              {r.metric === "average" &&
                " · " + label("sample") + " " + r.sample}
              {" · "}
              {t("campaign.noticeModes." + noticeMode)} ·{" "}
              {t("campaign.strategies." + deliveryStrategy)}
            </p>
            {r.prizes.map((p, i) => (
              <p key={i}>
                {i + 1} · {rewardNames[p.reward] ?? p.reward} · {label(p.kind)}{" "}
                {p.threshold} · {money(p.cost, data.currency)}
              </p>
            ))}
            <div className="flex flex-wrap gap-2">
              {["review", ...(owner ? (actions[item.state] ?? []) : [])].map(
                (action) => (
                  <Button
                    key={action}
                    onClick={async () => {
                      if (
                        ["close", "approve"].includes(action) &&
                        !(await confirmAction(label(action) + " · " + r.name))
                      )
                        return;
                      void run(
                        action,
                        item,
                        action === "simulate"
                          ? {
                              fixture: fixture
                                ? fixture.split(",").map(Number)
                                : [],
                            }
                          : undefined,
                      );
                    }}
                  >
                    {label(action)}
                  </Button>
                ),
              )}
              {owner && (
                <Button
                  onClick={() =>
                    edit({
                      ...r,
                      notice_mode: r.notice_mode ?? "manual",
                      delivery_strategy:
                        r.delivery_strategy ?? "preferred_with_fallback",
                    })
                  }
                >
                  {label("copy")}
                </Button>
              )}
            </div>
            {current && (
              <div
                role="status"
                className="grid min-w-0 gap-3 [overflow-wrap:anywhere]"
              >
                {current.receipt && (
                  <p className="rounded border border-green-600/40 bg-green-500/10 p-2 font-mono text-xs">
                    {label("receipt")}: {current.receipt}
                  </p>
                )}
                {current.claims?.map((claimant) => (
                  <Button
                    key={claimant}
                    className="h-auto whitespace-normal break-all"
                    onClick={() => run("resolve", item, { claimant, reason })}
                  >
                    {label("resolve")} · {claimant}
                  </Button>
                ))}
                {current.signals?.map((s) => (
                  <p key={s.id}>
                    {label("split")} · <ShortId id={s.id} /> · {s.tickets + 1}
                  </p>
                ))}
                {current.changed && <p>{label("changed")}</p>}
                {current.fixture && (
                  <>
                    {label("fixture")}
                    {plan(current.fixture)}
                  </>
                )}
                {current.plan && (
                  <>
                    {label("private")}
                    {r.visible && (
                      <p className="text-xs text-secondary-foreground">
                        {label("standingsNote")}
                      </p>
                    )}
                    {plan(current.plan)}
                  </>
                )}

                {/* Fast awards results table (zero per-row private profile fetches) */}
                {current.awards && current.awards.length > 0 && (
                  <div
                    className="overflow-x-auto rounded-lg border"
                    tabIndex={0}
                  >
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>{t("client.alias")}</TableHead>
                          <TableHead>{label("reward")}</TableHead>
                          <TableHead>{t("rewardUi.awardState")}</TableHead>
                          {owner && (
                            <TableHead>{t("rewardUi.noticeStatus")}</TableHead>
                          )}
                          {owner && (
                            <TableHead>{t("rewardUi.nextStep")}</TableHead>
                          )}
                          <TableHead>{t("action")}</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {current.awards.map((a) => {
                          const rewKey =
                            a.reward_id ?? r.prizes[a.slot]?.reward ?? "";
                          const rewName = rewardNames[rewKey] ?? rewKey;
                          const aliasText =
                            a.alias ?? t("privateProfile.unnamed");
                          const noticeStatus = owner
                            ? describeNoticeStatus(
                                t,
                                a.state,
                                a.notice?.state,
                                a.notice?.reason,
                              )
                            : null;
                          const nextStepText = owner
                            ? nextActionLabel(t, a.next_action)
                            : "";
                          const noticeActionButtonLabel =
                            a.next_action === "reconcile_notice"
                              ? t("rewardUi.reconcileAction")
                              : a.next_action === "dispatch_manual"
                                ? t("rewardUi.sendNowAction")
                                : t("rewardUi.reviewNotice");

                          return (
                            <TableRow key={a.id}>
                              <TableCell className="font-medium">
                                <div>{aliasText}</div>
                                <div className="font-mono text-xs text-secondary-foreground">
                                  {a.id.slice(-8)}
                                </div>
                              </TableCell>
                              <TableCell>{rewName}</TableCell>
                              <TableCell>
                                <div>{label(a.state)}</div>
                                <div className="text-xs text-secondary-foreground">
                                  {date(a.expires)}
                                </div>
                                {a.receipt && (
                                  <div className="font-mono text-xs">
                                    {label("receipt")}: {a.receipt}
                                  </div>
                                )}
                                {a.voucher && a.state === "available" && (
                                  <div className="mt-1 inline-flex items-center rounded-full border border-blue-500/40 bg-blue-500/10 px-2 py-0.5 text-xs">
                                    {label("voucherActiveBadge")} ·{" "}
                                    {date(a.voucher.expires)}
                                  </div>
                                )}
                              </TableCell>
                              {owner && noticeStatus && (
                                <TableCell>
                                  <span
                                    className={badgeClass(noticeStatus.tone)}
                                  >
                                    {noticeStatus.badge}
                                  </span>
                                  {noticeStatus.detail && (
                                    <div className="mt-1 text-xs text-secondary-foreground">
                                      {noticeStatus.detail}
                                    </div>
                                  )}
                                  {a.notice?.last_attempt_ts && (
                                    <div className="mt-1 text-xs text-secondary-foreground">
                                      {date(a.notice.last_attempt_ts)}
                                    </div>
                                  )}
                                  {a.notice?.portal_read_ts && (
                                    <div className="mt-0.5 text-xs text-secondary-foreground">
                                      {t("rewardUi.portalReadAt")}{" "}
                                      {date(a.notice.portal_read_ts)}
                                    </div>
                                  )}
                                </TableCell>
                              )}
                              {owner && (
                                <TableCell className="text-xs font-medium">
                                  {nextStepText}
                                </TableCell>
                              )}
                              <TableCell>
                                <div className="grid gap-2">
                                  <div className="flex flex-wrap gap-1.5">
                                    {owner &&
                                      session.private_profiles &&
                                      a.customer_id && (
                                        <Modal
                                          wide
                                          title={
                                            t("privateProfile.title") +
                                            " · " +
                                            aliasText
                                          }
                                          trigger={
                                            <Button type="button">
                                              <UserRound
                                                size={14}
                                                className="mr-1.5"
                                              />
                                              {t("privateProfile.openButton")}
                                            </Button>
                                          }
                                          render={() => (
                                            <PrivateProfilePanel
                                              session={session}
                                              branch_id={branch_id}
                                              customerId={a.customer_id!}
                                              alias={a.alias}
                                              purpose="award_contact"
                                              awardBanner={
                                                noticeStatus
                                                  ? {
                                                      awardId: a.id,
                                                      rewardName: rewName,
                                                      awardState: a.state,
                                                      expires: a.expires,
                                                      receipt: a.receipt,
                                                      statusLabel:
                                                        noticeStatus.badge,
                                                      reasonText:
                                                        noticeStatus.detail,
                                                      nextStepLabel:
                                                        nextStepText,
                                                      lastChannel:
                                                        a.notice?.last_channel,
                                                      lastAttemptTs:
                                                        a.notice
                                                          ?.last_attempt_ts,
                                                      portalReadTs:
                                                        a.notice
                                                          ?.portal_read_ts,
                                                      manualContactsCount:
                                                        a.notice
                                                          ?.manual_contacts_count,
                                                    }
                                                  : undefined
                                              }
                                              onUpdated={() =>
                                                refreshReview(item)
                                              }
                                            />
                                          )}
                                        />
                                      )}
                                    {owner &&
                                      session.reward_notices &&
                                      a.notice && (
                                        <Modal
                                          wide
                                          title={
                                            t("rewardUi.reviewNoticeTitle") +
                                            " · " +
                                            aliasText
                                          }
                                          trigger={
                                            <Button
                                              type="button"
                                              variant="select"
                                            >
                                              <Bell
                                                size={14}
                                                className="mr-1.5"
                                              />
                                              {noticeActionButtonLabel}
                                            </Button>
                                          }
                                          render={() => (
                                            <NoticeDetailPanel
                                              session={session}
                                              branch_id={branch_id}
                                              noticeId={a.notice!.id}
                                              rewardName={rewName}
                                              onChanged={() =>
                                                refreshReview(item)
                                              }
                                            />
                                          )}
                                        />
                                      )}
                                    {owner &&
                                      session.reward_notices &&
                                      !a.notice &&
                                      a.state === "available" && (
                                        <Modal
                                          wide
                                          title={
                                            t("rewardUi.logManualContact") +
                                            " · " +
                                            aliasText
                                          }
                                          trigger={
                                            <Button type="button">
                                              <PhoneCall
                                                size={14}
                                                className="mr-1.5"
                                              />
                                              {t("rewardUi.logManualContact")}
                                            </Button>
                                          }
                                          render={() => (
                                            <ManualContactPanel
                                              session={session}
                                              branch_id={branch_id}
                                              awardId={a.id}
                                              awardState={a.state}
                                              alias={a.alias}
                                              rewardName={rewName}
                                              onChanged={() =>
                                                refreshReview(item)
                                              }
                                            />
                                          )}
                                        />
                                      )}
                                    {a.state === "earned" && owner && (
                                      <Button
                                        type="button"
                                        variant="select"
                                        onClick={() =>
                                          run("issue", item, { award: a.id })
                                        }
                                      >
                                        {label("issue")}
                                      </Button>
                                    )}
                                    {owner &&
                                      !a.receipt &&
                                      a.state !== "corrected" && (
                                        <Button
                                          type="button"
                                          onClick={async () => {
                                            if (
                                              await confirmAction(
                                                label("correct"),
                                              )
                                            )
                                              void run("correct", item, {
                                                award: a.id,
                                                reason,
                                              });
                                          }}
                                        >
                                          {label("correct")}
                                        </Button>
                                      )}
                                  </div>
                                  {a.state === "available" && (
                                    <div className="grid gap-2">
                                      <div className="flex flex-wrap gap-1.5">
                                        <Modal
                                          title={
                                            label("voucherModalTitle") +
                                            " · " +
                                            aliasText
                                          }
                                          onOpenChange={(open) => {
                                            if (!open) refreshReview(item);
                                          }}
                                          trigger={
                                            <Button
                                              type="button"
                                              variant="secondary"
                                            >
                                              <Ticket
                                                size={14}
                                                className="mr-1.5"
                                              />
                                              {a.voucher
                                                ? label("manageVoucher")
                                                : label("issueVoucherButton")}
                                            </Button>
                                          }
                                          render={() => (
                                            <CounterVoucherPanel
                                              session={session}
                                              branch_id={branch_id}
                                              campaignId={item.id}
                                              campaignVersion={item.version}
                                              awardId={a.id}
                                              alias={aliasText}
                                              rewardName={rewName}
                                              hasPortalAccount={
                                                a.has_portal_account
                                              }
                                              activeVoucher={a.voucher}
                                              onChanged={() =>
                                                refreshReview(item)
                                              }
                                            />
                                          )}
                                        />
                                      </div>
                                      <form
                                        className="flex flex-wrap items-end gap-2"
                                        onSubmit={(e) => {
                                          e.preventDefault();
                                          void run("deliver", item, {
                                            award: a.id,
                                            proof: new FormData(
                                              e.currentTarget,
                                            ).get("proof"),
                                          });
                                        }}
                                      >
                                        <label className="min-w-36 flex-1">
                                          {label("proof")}
                                          <Input
                                            required
                                            name="proof"
                                            autoComplete="off"
                                          />
                                        </label>
                                        <Button type="submit">
                                          {label("deliver")}
                                        </Button>
                                      </form>
                                    </div>
                                  )}
                                </div>
                              </TableCell>
                            </TableRow>
                          );
                        })}
                      </TableBody>
                    </Table>
                  </div>
                )}

                {current.events?.map((e, i) => (
                  <p key={i}>
                    {date(e.ts)} · {label(e.action)} · {e.subject}{" "}
                    {e.reason && label(e.reason)}
                  </p>
                ))}
                {current.events && (
                  <Button onClick={() => run("resolve", item, { reason })}>
                    {label("resolve")}
                  </Button>
                )}
              </div>
            )}
          </section>
        );
      })}
    </fieldset>
  );
}
