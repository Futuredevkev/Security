import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  ClipboardList,
  PhoneCall,
  RefreshCw,
  Send,
  Settings2,
  UserRound,
} from "lucide-react";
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
import { api, code, type Session, useWrite } from "./api";
import { ErrorNotice, Modal } from "./Common";
import { useTime } from "./Monitoring";
import { PrivateProfilePanel } from "./PrivateProfile";
import { confirmAction } from "./Confirm";

export type AwardNoticeSummary = {
  id: string;
  version: number;
  state: string | null;
  reason: string | null;
  notice_mode: string;
  delivery_strategy: string;
  occurrence: number;
  last_channel: string | null;
  last_attempt_ts: number | null;
  portal_read_ts: number | null;
  manual_contacts_count: number;
  next_action: string;
};

export type AwardVoucherSummary = {
  id: string;
  expires: number;
  issued_ts: number;
  evidence_ref: string;
};

export type ReviewAwardRow = {
  id: string;
  slot: number;
  reward_id?: string;
  state: string;
  expires: number;
  receipt?: string | null;
  alias?: string | null;
  voucher?: AwardVoucherSummary | null;
  customer_id?: string | null;
  has_portal_account?: boolean;
  notice?: AwardNoticeSummary | null;
  next_action?: string;
};

type DispatchRow = {
  id: string;
  channel: string;
  priority: number;
  state: string;
  destination_version: number;
  consent_version: number;
  attempt_count: number;
  max_attempts: number;
  next_attempt_ts: number;
  provider_name: string | null;
  provider_ref: string | null;
  rehearsal: boolean;
  last_reason: string | null;
  last_attempt_ts: number | null;
  accepted_ts: number | null;
  confirmed_ts: number | null;
  created_ts: number;
  updated_ts: number;
};

type AttemptRow = {
  id: string;
  dispatch_id: string;
  channel: string;
  attempt_no: number;
  provider_name: string;
  rehearsal: boolean;
  outcome: string;
  reason: string | null;
  provider_ref: string | null;
  http_status: number | null;
  latency_ms: number;
  started_ts: number;
  finished_ts: number;
};

type NoticeEventRow = {
  seq: number;
  ts: number;
  actor_kind: string;
  actor_id: string | null;
  action: string;
  channel: string | null;
  reason: string | null;
};

type ManualContactRow = {
  id: string;
  actor_id: string;
  channel: string;
  outcome: string;
  next_step: string;
  external_data_exit_acknowledged: boolean;
  ts: number;
};

type NoticeDetail = {
  id: string;
  campaign_id: string;
  award_id: string | null;
  customer_id: string | null;
  alias: string | null;
  reward_id: string | null;
  award_state: string | null;
  award_receipt: string | null;
  purpose: string;
  occurrence: number;
  notice_mode: string;
  delivery_strategy: string;
  state: string;
  reason: string | null;
  version: number;
  expires_ts: number;
  approved_by: string | null;
  approved_ts: number | null;
  created_ts: number;
  updated_ts: number;
  portal_notice: {
    id: string;
    status: string;
    read_ts: number | null;
  } | null;
  next_action: string;
  dispatches: DispatchRow[];
  attempts: AttemptRow[];
  events: NoticeEventRow[];
  manual_contacts: ManualContactRow[];
};

type QueueItem = {
  seq: number;
  id: string;
  campaign_id: string;
  award_id: string | null;
  customer_id: string | null;
  alias: string | null;
  reward_id: string | null;
  award_state: string | null;
  purpose: string;
  occurrence: number;
  notice_mode: string;
  delivery_strategy: string;
  state: string;
  reason: string | null;
  version: number;
  expires_ts: number;
  portal_read_ts: number | null;
  manual_contacts_count: number;
  next_action: string;
  created_ts: number;
  updated_ts: number;
};

type PolicyData = {
  organization_id: string;
  version: number;
  dispatcher_enabled: boolean;
  paused: boolean;
  restore_frozen: boolean;
  rehearsal: boolean;
  rehearsal_customers: string[];
  email_enabled: boolean;
  sms_enabled: boolean;
  whatsapp_enabled: boolean;
  push_enabled: boolean;
  quiet_start_hour: number;
  quiet_end_hour: number;
  quiet_expiry_policy:
    "suppress_if_expired" | "send_before_expiry_window" | "defer_to_manual";
  per_customer_daily_cap: number;
  per_org_hourly_cap: number;
  reconnect_ramp_per_tick: number;
  attempt_retention_days: number;
  updated_ts: number;
};

type ChannelMatrixEntry = {
  enabled: boolean;
  configured: boolean;
  maturity:
    "implemented" | "locally_tested" | "provider_tested" | "live_enabled";
  adapter: string | null;
};

type PolicyResponse = {
  policy: PolicyData;
  worker_installed: boolean;
  worker_running: boolean;
  automatic_dispatch_available: boolean;
  channels: Record<string, ChannelMatrixEntry>;
};

type MetricsResponse = {
  by_notice_state: Record<string, number>;
  by_dispatch_state: Record<string, number>;
  attempt_outcomes: Record<string, number>;
  latency_ms: { samples: number; avg: number; p95: number };
  oldest_queue_age_seconds: number;
  failures: number;
  suppressions: number;
  duplicates_avoided: number;
  manual_contacts: number;
  worker_installed: boolean;
  worker_running: boolean;
  automatic_dispatch_available: boolean;
  channels: Record<string, ChannelMatrixEntry>;
  alerts: string[];
};

const READ_PATH = "rewards/notices/read";
const WRITE_PATH = "rewards/notices/write";

export function describeNoticeStatus(
  t: TFunction,
  awardState: string | null | undefined,
  noticeState: string | null | undefined,
  noticeReason: string | null | undefined,
): {
  badge: string;
  detail: string;
  tone: "ok" | "warn" | "danger" | "neutral";
} {
  const reasonText = noticeReason
    ? t(
        [
          "rewardUi.reasons." + noticeReason,
          "privateProfile.reasons." + noticeReason,
        ],
        {
          defaultValue: noticeReason,
        },
      )
    : "";

  if (awardState === "redeemed") {
    return {
      badge: t("rewardUi.status.already_redeemed"),
      detail: reasonText,
      tone: "ok",
    };
  }
  if (awardState === "expired" || noticeState === "expired") {
    return {
      badge: t("rewardUi.status.award_expired"),
      detail: reasonText,
      tone: "neutral",
    };
  }
  if (awardState === "corrected") {
    return {
      badge: t("campaign.corrected"),
      detail: reasonText,
      tone: "neutral",
    };
  }
  if (awardState === "earned") {
    return {
      badge: t("campaign.earned"),
      detail: t("rewardUi.statusHelp.earned"),
      tone: "neutral",
    };
  }
  if (noticeState === "delivery_confirmed") {
    return {
      badge: t("rewardUi.status.delivery_confirmed"),
      detail: reasonText,
      tone: "ok",
    };
  }
  if (noticeState === "provider_accepted") {
    return {
      badge: t("rewardUi.status.provider_accepted"),
      detail: t("rewardUi.statusHelp.provider_accepted"),
      tone: "ok",
    };
  }
  if (noticeState === "unknown_outcome") {
    return {
      badge: t("rewardUi.status.unknown_outcome"),
      detail: reasonText || t("rewardUi.statusHelp.unknown_outcome"),
      tone: "danger",
    };
  }
  if (noticeState === "pending_review") {
    if (noticeReason === "provider_not_configured") {
      return {
        badge: t("rewardUi.status.provider_not_configured"),
        detail: reasonText,
        tone: "warn",
      };
    }
    return {
      badge: t("rewardUi.status.pending_review"),
      detail: reasonText,
      tone: "warn",
    };
  }
  if (
    noticeState === "queued" ||
    noticeState === "sending" ||
    noticeState === "transient_failed"
  ) {
    return {
      badge: t("rewardUi.status.waiting_connection"),
      detail: reasonText || t("rewardUi.noticeStates." + noticeState),
      tone: "warn",
    };
  }
  if (
    noticeReason &&
    [
      "consent_revoked",
      "titular_suppressed",
      "provider_suppressed",
      "consent_missing",
    ].includes(noticeReason)
  ) {
    return {
      badge: t("rewardUi.status.permission_withdrawn"),
      detail: reasonText,
      tone: "warn",
    };
  }
  if (
    noticeReason &&
    [
      "destination_unverified",
      "assisted_pending",
      "revalidation_required",
    ].includes(noticeReason)
  ) {
    return {
      badge: t("rewardUi.status.pending_verification"),
      detail: reasonText,
      tone: "warn",
    };
  }
  if (
    noticeReason &&
    [
      "provider_not_configured",
      "local_only",
      "all_external_channels_disabled",
    ].includes(noticeReason)
  ) {
    return {
      badge: t("rewardUi.status.provider_not_configured"),
      detail: reasonText,
      tone: "neutral",
    };
  }
  if (
    !noticeState ||
    noticeReason === "no_destination" ||
    noticeReason === "no_portal_account"
  ) {
    return {
      badge: t("rewardUi.status.no_contact"),
      detail: reasonText || t("rewardUi.statusHelp.no_contact"),
      tone: "neutral",
    };
  }
  if (noticeState === "permanent_rejected") {
    return {
      badge: t("rewardUi.status.permanent_rejected"),
      detail: reasonText,
      tone: "danger",
    };
  }
  if (noticeState === "cancelled") {
    return {
      badge: t("rewardUi.status.cancelled"),
      detail: reasonText,
      tone: "neutral",
    };
  }
  return {
    badge: t("rewardUi.noticeStates." + noticeState, {
      defaultValue: noticeState,
    }),
    detail: reasonText,
    tone: "neutral",
  };
}

export function nextActionLabel(t: TFunction, nextAction?: string | null) {
  if (!nextAction) return t("rewardUi.nextActions.log_manual_contact");
  return t("rewardUi.nextActions." + nextAction, { defaultValue: nextAction });
}

export function badgeClass(tone: "ok" | "warn" | "danger" | "neutral") {
  if (tone === "ok")
    return "inline-block rounded border border-green-600/40 bg-green-500/10 px-2 py-0.5 text-xs font-medium";
  if (tone === "warn")
    return "inline-block rounded border border-amber-600/40 bg-amber-500/10 px-2 py-0.5 text-xs font-medium";
  if (tone === "danger")
    return "inline-block rounded border border-red-600/40 bg-red-500/10 px-2 py-0.5 text-xs font-medium";
  return "inline-block rounded border px-2 py-0.5 text-xs font-medium";
}

function ManualContactForm({
  session,
  branch_id,
  awardId,
  onSaved,
}: {
  session: Session;
  branch_id: string;
  awardId: string;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const op = useWrite(session.csrf);
  const [channel, setChannel] = useState<
    "in_person" | "phone_call" | "external_app"
  >("in_person");
  const [outcome, setOutcome] = useState("reached");
  const [nextStep, setNextStep] = useState("await_pickup");
  const [exitAck, setExitAck] = useState(false);
  const [savedNotice, setSavedNotice] = useState("");
  const needsExitAck = channel === "phone_call" || channel === "external_app";

  return (
    <form
      className="grid gap-3 rounded-lg border p-3"
      onSubmit={(e) => {
        e.preventDefault();
        if (needsExitAck && !exitAck) return;
        setSavedNotice("");
        op.write(
          WRITE_PATH,
          {
            action: "log_manual_contact",
            branch_id,
            award_id: awardId,
            channel,
            outcome,
            next_step: nextStep,
            external_data_exit_acknowledged: needsExitAck ? exitAck : false,
          },
          () => {
            setExitAck(false);
            setSavedNotice(t("rewardUi.manualContactSaved"));
            onSaved();
          },
        );
      }}
    >
      <h4 className="flex items-center gap-1.5 font-semibold">
        <PhoneCall size={15} aria-hidden="true" />
        {t("rewardUi.logManualContact")}
      </h4>
      <p className="text-xs text-secondary-foreground">
        {t("rewardUi.manualContactHint")}
      </p>
      {savedNotice && (
        <p role="status" className="text-xs font-medium">
          {savedNotice}
        </p>
      )}
      <ErrorNotice error={op.error} />
      <div className="grid gap-2.5 sm:grid-cols-3">
        <label>
          {t("rewardUi.manualChannel")}
          <select
            value={channel}
            onChange={(e) => {
              setChannel(
                e.target.value as "in_person" | "phone_call" | "external_app",
              );
              setExitAck(false);
            }}
          >
            {(["in_person", "phone_call", "external_app"] as const).map(
              (ch) => (
                <option key={ch} value={ch}>
                  {t("rewardUi.manualChannels." + ch)}
                </option>
              ),
            )}
          </select>
        </label>
        <label>
          {t("rewardUi.manualOutcome")}
          <select value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            {[
              "reached",
              "left_message",
              "no_answer",
              "wrong_contact",
              "declined",
              "delivered_guidance",
            ].map((o) => (
              <option key={o} value={o}>
                {t("rewardUi.manualOutcomes." + o)}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t("rewardUi.manualNextStep")}
          <select
            value={nextStep}
            onChange={(e) => setNextStep(e.target.value)}
          >
            {[
              "await_pickup",
              "retry_later",
              "verify_in_person",
              "record_opt_out",
              "closed",
            ].map((s) => (
              <option key={s} value={s}>
                {t("rewardUi.manualSteps." + s)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {needsExitAck && (
        <label className="flex items-start gap-2 rounded border border-amber-600/40 bg-amber-500/10 p-2.5 text-xs font-normal">
          <input
            type="checkbox"
            checked={exitAck}
            onChange={(e) => setExitAck(e.target.checked)}
          />
          <span>{t("rewardUi.externalDataExitWarning")}</span>
        </label>
      )}
      <Button
        type="submit"
        variant="select"
        disabled={op.busy || (needsExitAck && !exitAck)}
      >
        {t("rewardUi.saveManualContact")}
      </Button>
    </form>
  );
}

export function ManualContactPanel({
  session,
  branch_id,
  awardId,
  awardState,
  alias,
  rewardName,
  onChanged,
}: {
  session: Session;
  branch_id: string;
  awardId: string;
  awardState: string;
  alias?: string | null;
  rewardName: string;
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const rem = useWrite(session.csrf);
  const [remConfirm, setRemConfirm] = useState(false);
  const [remMsg, setRemMsg] = useState("");

  return (
    <div className="grid min-w-0 gap-4 [overflow-wrap:anywhere]">
      <p className="text-xs text-secondary-foreground">
        {alias ?? t("privateProfile.unnamed")} · {rewardName} ·{" "}
        {t("campaign." + awardState)}
      </p>
      <ManualContactForm
        session={session}
        branch_id={branch_id}
        awardId={awardId}
        onSaved={() => onChanged?.()}
      />
      {awardState === "available" && (
        <form
          className="grid gap-2.5 rounded-lg border p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!remConfirm) return;
            setRemMsg("");
            rem.write(
              WRITE_PATH,
              {
                action: "schedule_reminder",
                branch_id,
                award_id: awardId,
                confirmed: true,
              },
              () => {
                setRemConfirm(false);
                setRemMsg(t("rewardUi.reminderScheduled"));
                onChanged?.();
              },
            );
          }}
        >
          <h4 className="font-semibold">{t("rewardUi.scheduleReminder")}</h4>
          <p className="text-xs text-secondary-foreground">
            {t("rewardUi.reminderHelp")}
          </p>
          {remMsg && (
            <p role="status" className="text-xs font-medium">
              {remMsg}
            </p>
          )}
          <ErrorNotice error={rem.error} />
          <label className="flex items-start gap-2 font-normal">
            <input
              type="checkbox"
              checked={remConfirm}
              onChange={(e) => setRemConfirm(e.target.checked)}
            />
            <span>{t("rewardUi.reminderConfirm")}</span>
          </label>
          <Button type="submit" disabled={rem.busy || !remConfirm}>
            {t("rewardUi.scheduleReminder")}
          </Button>
        </form>
      )}
    </div>
  );
}

export function NoticeDetailPanel({
  session,
  branch_id,
  noticeId,
  rewardName,
  onChanged,
}: {
  session: Session;
  branch_id: string;
  noticeId: string;
  rewardName?: string;
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const time = useTime(session);
  const op = useWrite(session.csrf);
  const [detail, setDetail] = useState<NoticeDetail | null>(null);
  const [loadError, setLoadError] = useState("");
  const [loading, setLoading] = useState(true);
  const [statusMsg, setStatusMsg] = useState("");
  const [revision, setRevision] = useState(0);

  const [cancelReason, setCancelReason] = useState<
    "owner_cancelled" | "customer_in_person" | "superseded"
  >("owner_cancelled");
  const [cancelConfirm, setCancelConfirm] = useState(false);

  const [resendReason, setResendReason] = useState<
    "customer_requested" | "destination_updated" | "previous_failed"
  >("customer_requested");
  const [resendChannel, setResendChannel] = useState<string>("");
  const [resendConfirm, setResendConfirm] = useState(false);

  const [remConfirm, setRemConfirm] = useState(false);
  const [resolveChoice, setResolveChoice] = useState<
    Record<string, "confirmed_external" | "cancel_no_resend">
  >({});
  const [resolveConfirm, setResolveConfirm] = useState<Record<string, boolean>>(
    {},
  );

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError("");
    api<NoticeDetail>(READ_PATH, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
      },
      body: JSON.stringify({
        action: "detail",
        branch_id,
        notice_id: noticeId,
      }),
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setDetail(data);
          setLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setLoadError(code(err));
          setLoading(false);
        }
      });
    return () => controller.abort();
  }, [branch_id, noticeId, session.csrf, revision]);

  function reload() {
    setRevision((n) => n + 1);
    onChanged?.();
  }

  if (loading && !detail) return <p role="status">{t("loading")}</p>;
  if (loadError && !detail) {
    return (
      <div className="grid gap-3">
        <ErrorNotice error={loadError} />
        <Button type="button" onClick={() => setRevision((n) => n + 1)}>
          {t("retry")}
        </Button>
      </div>
    );
  }
  if (!detail) return null;

  const summaryStatus = describeNoticeStatus(
    t,
    detail.award_state,
    detail.state,
    detail.reason,
  );
  const canApprove =
    detail.award_state === "available" &&
    (detail.state === "pending_review" ||
      (detail.state === "portal_only" &&
        detail.reason === "provider_not_configured"));
  const canDispatchNow =
    detail.award_state === "available" &&
    (canApprove ||
      detail.state === "queued" ||
      detail.state === "transient_failed");
  const canCancel = !["cancelled", "expired", "delivery_confirmed"].includes(
    detail.state,
  );
  const canResend =
    detail.award_state === "available" &&
    detail.award_id !== null &&
    !["queued", "sending", "unknown_outcome"].includes(detail.state);

  return (
    <fieldset
      disabled={op.busy}
      aria-busy={op.busy}
      className="grid min-w-0 gap-4 [overflow-wrap:anywhere]"
    >
      {statusMsg && (
        <p
          role="status"
          className="rounded-md border border-selected/40 bg-selected/10 p-2.5 text-sm font-medium"
        >
          {statusMsg}
        </p>
      )}
      <ErrorNotice error={op.error || loadError} />

      {/* Top status summary */}
      <section className="grid gap-2 rounded-lg border p-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h4 className="font-semibold">
              {detail.alias ?? t("privateProfile.unnamed")} ·{" "}
              {rewardName ?? detail.reward_id ?? detail.purpose}
            </h4>
            <p className="text-xs text-secondary-foreground">
              {t("rewardUi.purpose." + detail.purpose, {
                defaultValue: detail.purpose,
              })}{" "}
              · #{detail.occurrence} ·{" "}
              {t("campaign.noticeModes." + detail.notice_mode, {
                defaultValue: detail.notice_mode,
              })}{" "}
              ·{" "}
              {t("campaign.strategies." + detail.delivery_strategy, {
                defaultValue: detail.delivery_strategy,
              })}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className={badgeClass(summaryStatus.tone)}>
              {summaryStatus.badge}
            </span>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={t("refresh")}
              onClick={() => setRevision((n) => n + 1)}
            >
              <RefreshCw size={15} />
            </Button>
          </div>
        </div>
        {summaryStatus.detail && (
          <p className="text-xs text-secondary-foreground">
            {summaryStatus.detail}
          </p>
        )}
        <p className="text-xs font-medium">
          {t("rewardUi.nextStep")}: {nextActionLabel(t, detail.next_action)}
        </p>
        <p className="text-xs text-secondary-foreground">
          {t("ask.f_expires")}: {time(detail.expires_ts)}
          {" · "}
          {detail.portal_notice
            ? detail.portal_notice.read_ts
              ? t("rewardUi.portalReadAt") +
                " " +
                time(detail.portal_notice.read_ts)
              : t("rewardUi.portalUnread")
            : t("rewardUi.noPortalNotice")}
          {detail.award_receipt
            ? " · " + t("campaign.receipt") + ": " + detail.award_receipt
            : ""}
        </p>
        <p className="rounded bg-muted/40 p-2 text-xs text-secondary-foreground">
          {t("rewardUi.safePreviewNote")}
        </p>
      </section>

      {/* Direct primary actions (only rendered when valid, never inert) */}
      {(canApprove || canDispatchNow) && (
        <section className="flex flex-wrap gap-2">
          {canApprove && (
            <Button
              type="button"
              onClick={() => {
                setStatusMsg("");
                op.write(
                  WRITE_PATH,
                  {
                    action: "approve",
                    branch_id,
                    notice_id: detail.id,
                    version: detail.version,
                  },
                  () => {
                    setStatusMsg(t("rewardUi.approvedNotice"));
                    reload();
                  },
                );
              }}
            >
              <CheckCircle2 size={15} className="mr-1.5" />
              {t("rewardUi.approveQueue")}
            </Button>
          )}
          {canDispatchNow && (
            <Button
              type="button"
              variant="select"
              onClick={() => {
                setStatusMsg("");
                op.write<{ state: string; dispatched: number }>(
                  WRITE_PATH,
                  {
                    action: "dispatch_now",
                    branch_id,
                    notice_id: detail.id,
                    version: detail.version,
                  },
                  (res) => {
                    setStatusMsg(
                      t("rewardUi.dispatchedNow") +
                        " · " +
                        t("rewardUi.noticeStates." + res.state, {
                          defaultValue: res.state,
                        }),
                    );
                    reload();
                  },
                );
              }}
            >
              <Send size={15} className="mr-1.5" />
              {t("rewardUi.dispatchNow")}
            </Button>
          )}
        </section>
      )}

      {/* Channel dispatches & unknown outcome reconciliation */}
      <section className="grid gap-2 rounded-lg border p-3">
        <h4 className="font-semibold">{t("rewardUi.dispatchesTitle")}</h4>
        {detail.dispatches.length === 0 ? (
          <p className="text-xs text-secondary-foreground">
            {t("rewardUi.noExternalDispatches")}
          </p>
        ) : (
          <div className="grid gap-2">
            {detail.dispatches.map((d) => {
              const chosen = resolveChoice[d.id] ?? "cancel_no_resend";
              const confirmed = Boolean(resolveConfirm[d.id]);
              return (
                <div
                  key={d.id}
                  className="grid gap-1.5 rounded border p-2.5 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <strong>
                      {t("privateProfile.channels." + d.channel, {
                        defaultValue: d.channel,
                      })}
                      {d.rehearsal ? " · " + t("rewardUi.rehearsalBadge") : ""}
                    </strong>
                    <span>
                      {t("rewardUi.noticeStates." + d.state, {
                        defaultValue: d.state,
                      })}
                    </span>
                  </div>
                  <p className="text-secondary-foreground">
                    {t("rewardUi.attemptsLabel")}: {d.attempt_count}/
                    {d.max_attempts}
                    {d.provider_name ? " · " + d.provider_name : ""}
                    {d.provider_ref ? " · " + d.provider_ref : ""}
                    {d.last_attempt_ts ? " · " + time(d.last_attempt_ts) : ""}
                  </p>
                  {d.last_reason && (
                    <p className="text-secondary-foreground">
                      {t("flow.reason")}:{" "}
                      {t(
                        [
                          "rewardUi.reasons." + d.last_reason,
                          "privateProfile.reasons." + d.last_reason,
                        ],
                        { defaultValue: d.last_reason },
                      )}
                    </p>
                  )}
                  {d.state === "unknown_outcome" && (
                    <form
                      className="mt-1 grid gap-2 rounded border border-red-600/40 bg-red-500/5 p-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (!confirmed) return;
                        setStatusMsg("");
                        op.write(
                          WRITE_PATH,
                          {
                            action: "resolve_unknown",
                            branch_id,
                            dispatch_id: d.id,
                            resolution: chosen,
                            confirmed: true,
                          },
                          () => {
                            setStatusMsg(t("rewardUi.unknownResolved"));
                            reload();
                          },
                        );
                      }}
                    >
                      <strong>{t("rewardUi.reconcileUnknownTitle")}</strong>
                      <p className="text-secondary-foreground">
                        {t("rewardUi.reconcileUnknownHelp")}
                      </p>
                      <select
                        value={chosen}
                        onChange={(e) =>
                          setResolveChoice((prev) => ({
                            ...prev,
                            [d.id]: e.target.value as
                              "confirmed_external" | "cancel_no_resend",
                          }))
                        }
                      >
                        <option value="cancel_no_resend">
                          {t("rewardUi.resolutions.cancel_no_resend")}
                        </option>
                        <option value="confirmed_external">
                          {t("rewardUi.resolutions.confirmed_external")}
                        </option>
                      </select>
                      <label className="flex items-start gap-2 font-normal">
                        <input
                          type="checkbox"
                          checked={confirmed}
                          onChange={(e) =>
                            setResolveConfirm((prev) => ({
                              ...prev,
                              [d.id]: e.target.checked,
                            }))
                          }
                        />
                        <span>{t("rewardUi.reconcileConfirm")}</span>
                      </label>
                      <Button type="submit" disabled={!confirmed}>
                        {t("rewardUi.applyReconciliation")}
                      </Button>
                    </form>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Manual contact log */}
      {detail.award_id && (
        <ManualContactForm
          session={session}
          branch_id={branch_id}
          awardId={detail.award_id}
          onSaved={reload}
        />
      )}

      {detail.manual_contacts.length > 0 && (
        <section className="grid gap-1.5 rounded-lg border p-3 text-xs">
          <h4 className="font-semibold">{t("rewardUi.manualContactLog")}</h4>
          {detail.manual_contacts.map((mc) => (
            <p key={mc.id}>
              {time(mc.ts)} · {t("rewardUi.manualChannels." + mc.channel)} ·{" "}
              {t("rewardUi.manualOutcomes." + mc.outcome)} ·{" "}
              {t("rewardUi.manualSteps." + mc.next_step)}
            </p>
          ))}
        </section>
      )}

      {/* Controlled secondary actions: resend, reminder, cancel */}
      {(canResend || canCancel) && (
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer font-semibold">
            {t("rewardUi.moreNoticeActions")}
          </summary>
          <div className="mt-3 grid gap-4">
            {canResend && detail.award_id && (
              <form
                className="grid gap-2.5 border-b pb-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!resendConfirm || !detail.award_id) return;
                  setStatusMsg("");
                  op.write(
                    WRITE_PATH,
                    {
                      action: "resend",
                      branch_id,
                      award_id: detail.award_id,
                      reason: resendReason,
                      channel: resendChannel || null,
                      confirmed: true,
                    },
                    () => {
                      setResendConfirm(false);
                      setStatusMsg(t("rewardUi.resendCreated"));
                      reload();
                    },
                  );
                }}
              >
                <h5 className="text-sm font-semibold">
                  {t("rewardUi.resendTitle")}
                </h5>
                <p className="text-xs text-secondary-foreground">
                  {t("rewardUi.resendHelp")}
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label>
                    {t("flow.reason")}
                    <select
                      value={resendReason}
                      onChange={(e) =>
                        setResendReason(
                          e.target.value as
                            | "customer_requested"
                            | "destination_updated"
                            | "previous_failed",
                        )
                      }
                    >
                      {(
                        [
                          "customer_requested",
                          "destination_updated",
                          "previous_failed",
                        ] as const
                      ).map((r) => (
                        <option key={r} value={r}>
                          {t("rewardUi.resendReasons." + r)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {t("rewardUi.channelOptional")}
                    <select
                      value={resendChannel}
                      onChange={(e) => setResendChannel(e.target.value)}
                    >
                      <option value="">{t("rewardUi.useStrategy")}</option>
                      {["whatsapp", "push", "sms", "email"].map((ch) => (
                        <option key={ch} value={ch}>
                          {t("privateProfile.channels." + ch)}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="flex items-start gap-2 font-normal">
                  <input
                    type="checkbox"
                    checked={resendConfirm}
                    onChange={(e) => setResendConfirm(e.target.checked)}
                  />
                  <span>{t("rewardUi.resendConfirm")}</span>
                </label>
                <Button type="submit" disabled={!resendConfirm}>
                  {t("rewardUi.resendAction")}
                </Button>
              </form>
            )}

            {detail.award_state === "available" && detail.award_id && (
              <form
                className="grid gap-2.5 border-b pb-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!remConfirm || !detail.award_id) return;
                  setStatusMsg("");
                  op.write(
                    WRITE_PATH,
                    {
                      action: "schedule_reminder",
                      branch_id,
                      award_id: detail.award_id,
                      confirmed: true,
                    },
                    () => {
                      setRemConfirm(false);
                      setStatusMsg(t("rewardUi.reminderScheduled"));
                      reload();
                    },
                  );
                }}
              >
                <h5 className="text-sm font-semibold">
                  {t("rewardUi.scheduleReminder")}
                </h5>
                <p className="text-xs text-secondary-foreground">
                  {t("rewardUi.reminderHelp")}
                </p>
                <label className="flex items-start gap-2 font-normal">
                  <input
                    type="checkbox"
                    checked={remConfirm}
                    onChange={(e) => setRemConfirm(e.target.checked)}
                  />
                  <span>{t("rewardUi.reminderConfirm")}</span>
                </label>
                <Button type="submit" disabled={!remConfirm}>
                  {t("rewardUi.scheduleReminder")}
                </Button>
              </form>
            )}

            {canCancel && (
              <form
                className="grid gap-2.5"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!cancelConfirm) return;
                  setStatusMsg("");
                  op.write(
                    WRITE_PATH,
                    {
                      action: "cancel",
                      branch_id,
                      notice_id: detail.id,
                      version: detail.version,
                      reason: cancelReason,
                      confirmed: true,
                    },
                    () => {
                      setCancelConfirm(false);
                      setStatusMsg(t("rewardUi.cancelledNotice"));
                      reload();
                    },
                  );
                }}
              >
                <h5 className="text-sm font-semibold">
                  {t("rewardUi.cancelNoticeTitle")}
                </h5>
                <p className="text-xs text-secondary-foreground">
                  {t("rewardUi.cancelNoticeHelp")}
                </p>
                <label>
                  {t("flow.reason")}
                  <select
                    value={cancelReason}
                    onChange={(e) =>
                      setCancelReason(
                        e.target.value as
                          | "owner_cancelled"
                          | "customer_in_person"
                          | "superseded",
                      )
                    }
                  >
                    {(
                      [
                        "owner_cancelled",
                        "customer_in_person",
                        "superseded",
                      ] as const
                    ).map((r) => (
                      <option key={r} value={r}>
                        {t("rewardUi.cancelReasons." + r)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex items-start gap-2 font-normal">
                  <input
                    type="checkbox"
                    checked={cancelConfirm}
                    onChange={(e) => setCancelConfirm(e.target.checked)}
                  />
                  <span>{t("rewardUi.cancelNoticeConfirm")}</span>
                </label>
                <Button type="submit" disabled={!cancelConfirm}>
                  {t("rewardUi.cancelNoticeAction")}
                </Button>
              </form>
            )}
          </div>
        </details>
      )}

      {/* Sanitized attempts & event log */}
      <details className="rounded-lg border p-3">
        <summary className="cursor-pointer font-semibold">
          {t("rewardUi.attemptsAndEvents")}
        </summary>
        <div className="mt-2 grid gap-3 text-xs">
          <div>
            <strong>{t("rewardUi.attemptsLabel")}</strong>
            {detail.attempts.length === 0 ? (
              <p className="text-secondary-foreground">{t("empty")}</p>
            ) : (
              <ul className="mt-1 space-y-1">
                {detail.attempts.map((a) => (
                  <li key={a.id}>
                    {time(a.finished_ts)} · #{a.attempt_no} ·{" "}
                    {t("privateProfile.channels." + a.channel)} ·{" "}
                    {a.provider_name} ·{" "}
                    {t("rewardUi.noticeStates." + a.outcome, {
                      defaultValue: a.outcome,
                    })}{" "}
                    · {a.latency_ms} ms
                    {a.rehearsal
                      ? " (" + t("rewardUi.rehearsalBadge") + ")"
                      : ""}
                    {a.reason ? " · " + a.reason : ""}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div>
            <strong>{t("rewardUi.eventsLabel")}</strong>
            {detail.events.length === 0 ? (
              <p className="text-secondary-foreground">{t("empty")}</p>
            ) : (
              <ul className="mt-1 space-y-1">
                {detail.events.map((ev) => (
                  <li key={ev.seq}>
                    {time(ev.ts)} · {ev.action} · {ev.actor_kind}
                    {ev.channel
                      ? " · " + t("privateProfile.channels." + ev.channel)
                      : ""}
                    {ev.reason ? " · " + ev.reason : ""}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </details>
    </fieldset>
  );
}

export function NoticeOperationsDeck({
  session,
  branch_id,
  rewardNames,
  onChanged,
}: {
  session: Session;
  branch_id: string;
  rewardNames: Record<string, string>;
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const time = useTime(session);
  const op = useWrite(session.csrf);

  // Lazy-open flags so Campaigns initial load stays fast.
  const [queueOpen, setQueueOpen] = useState(false);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [metricsOpen, setMetricsOpen] = useState(false);

  // Queue state
  const [queueStateFilter, setQueueStateFilter] = useState("");
  const [queueItems, setQueueItems] = useState<QueueItem[]>([]);
  const [queueNext, setQueueNext] = useState<number | null>(null);
  const [queueBefore, setQueueBefore] = useState<number | undefined>();
  const [queueLoading, setQueueLoading] = useState(false);
  const [queueError, setQueueError] = useState("");
  const [queueRev, setQueueRev] = useState(0);

  // Policy state
  const [policyRes, setPolicyRes] = useState<PolicyResponse | null>(null);
  const [policyLoading, setPolicyLoading] = useState(false);
  const [policyError, setPolicyError] = useState("");
  const [policyRev, setPolicyRev] = useState(0);
  const [policyStatus, setPolicyStatus] = useState("");
  const [reconcileConfirm, setReconcileConfirm] = useState(false);

  // Policy editor form state
  const [draftPolicy, setDraftPolicy] = useState<{
    dispatcher_enabled: boolean;
    paused: boolean;
    rehearsal: boolean;
    rehearsal_customers_text: string;
    email_enabled: boolean;
    sms_enabled: boolean;
    whatsapp_enabled: boolean;
    push_enabled: boolean;
    quiet_start_hour: number;
    quiet_end_hour: number;
    quiet_expiry_policy: PolicyData["quiet_expiry_policy"];
    per_customer_daily_cap: number;
    per_org_hourly_cap: number;
    reconnect_ramp_per_tick: number;
    attempt_retention_days: number;
  } | null>(null);

  // Metrics state
  const [metrics, setMetrics] = useState<MetricsResponse | null>(null);
  const [metricsLoading, setMetricsLoading] = useState(false);
  const [metricsError, setMetricsError] = useState("");
  const [metricsRev, setMetricsRev] = useState(0);
  const [metricsMsg, setMetricsMsg] = useState("");

  useEffect(() => {
    if (!queueOpen) return;
    const controller = new AbortController();
    setQueueLoading(true);
    setQueueError("");
    api<{ items: QueueItem[]; next: number | null }>(READ_PATH, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
      },
      body: JSON.stringify({
        action: "queue",
        branch_id,
        state: queueStateFilter || null,
        before: queueBefore ?? null,
      }),
    })
      .then((res) => {
        if (!controller.signal.aborted) {
          setQueueItems(res.items);
          setQueueNext(res.next);
          setQueueLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setQueueError(code(err));
          setQueueLoading(false);
        }
      });
    return () => controller.abort();
  }, [
    queueOpen,
    branch_id,
    session.csrf,
    queueStateFilter,
    queueBefore,
    queueRev,
  ]);

  useEffect(() => {
    if (!policyOpen) return;
    const controller = new AbortController();
    setPolicyLoading(true);
    setPolicyError("");
    api<PolicyResponse>(READ_PATH, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
      },
      body: JSON.stringify({ action: "policy", branch_id }),
    })
      .then((res) => {
        if (!controller.signal.aborted) {
          setPolicyRes(res);
          const p = res.policy;
          setDraftPolicy({
            dispatcher_enabled: p.dispatcher_enabled,
            paused: p.paused,
            rehearsal: p.rehearsal,
            rehearsal_customers_text: p.rehearsal_customers.join(", "),
            email_enabled: p.email_enabled,
            sms_enabled: p.sms_enabled,
            whatsapp_enabled: p.whatsapp_enabled,
            push_enabled: p.push_enabled,
            quiet_start_hour: p.quiet_start_hour,
            quiet_end_hour: p.quiet_end_hour,
            quiet_expiry_policy: p.quiet_expiry_policy,
            per_customer_daily_cap: p.per_customer_daily_cap,
            per_org_hourly_cap: p.per_org_hourly_cap,
            reconnect_ramp_per_tick: p.reconnect_ramp_per_tick,
            attempt_retention_days: p.attempt_retention_days,
          });
          setPolicyLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setPolicyError(code(err));
          setPolicyLoading(false);
        }
      });
    return () => controller.abort();
  }, [policyOpen, branch_id, session.csrf, policyRev]);

  useEffect(() => {
    if (!metricsOpen) return;
    const controller = new AbortController();
    setMetricsLoading(true);
    setMetricsError("");
    api<MetricsResponse>(READ_PATH, {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": session.csrf,
      },
      body: JSON.stringify({ action: "metrics", branch_id }),
    })
      .then((res) => {
        if (!controller.signal.aborted) {
          setMetrics(res);
          setMetricsLoading(false);
        }
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setMetricsError(code(err));
          setMetricsLoading(false);
        }
      });
    return () => controller.abort();
  }, [metricsOpen, branch_id, session.csrf, metricsRev]);

  function notifyAll() {
    setQueueRev((n) => n + 1);
    setPolicyRev((n) => n + 1);
    setMetricsRev((n) => n + 1);
    onChanged?.();
  }

  return (
    <div className="grid min-w-0 gap-3">
      {/* 1. Manual Review Queue */}
      <details
        className="panel"
        open={queueOpen}
        onToggle={(e) => setQueueOpen(e.currentTarget.open)}
      >
        <summary className="flex cursor-pointer items-center gap-2 font-semibold">
          <ClipboardList size={16} aria-hidden="true" />
          {t("rewardUi.queueTitle")}
        </summary>
        {queueOpen && (
          <div className="mt-4 grid gap-3">
            <div className="flex flex-wrap items-end gap-3">
              <label className="min-w-44 flex-1">
                {t("rewardUi.filterState")}
                <select
                  value={queueStateFilter}
                  onChange={(e) => {
                    setQueueStateFilter(e.target.value);
                    setQueueBefore(undefined);
                  }}
                >
                  <option value="">{t("rewardUi.allStates")}</option>
                  {[
                    "pending_review",
                    "unknown_outcome",
                    "transient_failed",
                    "queued",
                    "portal_only",
                    "suppressed",
                    "provider_accepted",
                    "delivery_confirmed",
                    "permanent_rejected",
                    "cancelled",
                    "expired",
                  ].map((st) => (
                    <option key={st} value={st}>
                      {t("rewardUi.noticeStates." + st)}
                    </option>
                  ))}
                </select>
              </label>
              <Button
                type="button"
                onClick={() => {
                  setQueueBefore(undefined);
                  setQueueRev((n) => n + 1);
                }}
              >
                <RefreshCw size={15} className="mr-1.5" />
                {t("refresh")}
              </Button>
            </div>
            <ErrorNotice error={queueError} />
            {queueLoading ? (
              <p role="status">{t("loading")}</p>
            ) : queueItems.length === 0 ? (
              <p className="text-secondary-foreground">{t("empty")}</p>
            ) : (
              <div className="overflow-x-auto rounded-lg border" tabIndex={0}>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("client.alias")}</TableHead>
                      <TableHead>{t("campaign.reward")}</TableHead>
                      <TableHead>{t("rewardUi.noticeStatus")}</TableHead>
                      <TableHead>{t("rewardUi.nextStep")}</TableHead>
                      <TableHead>{t("action")}</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {queueItems.map((item) => {
                      const st = describeNoticeStatus(
                        t,
                        item.award_state,
                        item.state,
                        item.reason,
                      );
                      const rewName =
                        (item.reward_id && rewardNames[item.reward_id]) ||
                        item.reward_id ||
                        item.purpose;
                      return (
                        <TableRow key={item.id}>
                          <TableCell className="font-medium">
                            {item.alias ?? t("privateProfile.unnamed")}
                            <div className="text-xs text-secondary-foreground">
                              {time(item.created_ts)}
                            </div>
                          </TableCell>
                          <TableCell>
                            {rewName}
                            <div className="text-xs text-secondary-foreground">
                              {t("rewardUi.purpose." + item.purpose, {
                                defaultValue: item.purpose,
                              })}{" "}
                              #{item.occurrence}
                            </div>
                          </TableCell>
                          <TableCell>
                            <span className={badgeClass(st.tone)}>
                              {st.badge}
                            </span>
                            {st.detail && (
                              <div className="mt-1 text-xs text-secondary-foreground">
                                {st.detail}
                              </div>
                            )}
                          </TableCell>
                          <TableCell className="text-xs font-medium">
                            {nextActionLabel(t, item.next_action)}
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-wrap gap-1.5">
                              <Modal
                                wide
                                title={
                                  t("rewardUi.reviewNoticeTitle") +
                                  " · " +
                                  (item.alias ?? t("privateProfile.unnamed"))
                                }
                                trigger={
                                  <Button type="button" variant="select">
                                    {t("rewardUi.reviewNotice")}
                                  </Button>
                                }
                                render={() => (
                                  <NoticeDetailPanel
                                    session={session}
                                    branch_id={branch_id}
                                    noticeId={item.id}
                                    rewardName={rewName}
                                    onChanged={notifyAll}
                                  />
                                )}
                              />
                              {session.private_profiles && item.customer_id && (
                                <Modal
                                  wide
                                  title={
                                    t("privateProfile.title") +
                                    " · " +
                                    (item.alias ?? t("privateProfile.unnamed"))
                                  }
                                  trigger={
                                    <Button type="button">
                                      <UserRound size={14} className="mr-1.5" />
                                      {t("privateProfile.openButton")}
                                    </Button>
                                  }
                                  render={() => (
                                    <PrivateProfilePanel
                                      session={session}
                                      branch_id={branch_id}
                                      customerId={item.customer_id!}
                                      alias={item.alias}
                                      purpose="award_contact"
                                      onUpdated={notifyAll}
                                    />
                                  )}
                                />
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
            <div className="flex flex-wrap gap-2">
              {queueBefore && (
                <Button type="button" onClick={() => setQueueBefore(undefined)}>
                  {t("first")}
                </Button>
              )}
              {queueNext && (
                <Button type="button" onClick={() => setQueueBefore(queueNext)}>
                  {t("next")}
                </Button>
              )}
            </div>
          </div>
        )}
      </details>

      {/* 2. Dispatch Policy, Channel Maturity & Post-Restore Reconciliation */}
      <details
        className="panel"
        open={policyOpen}
        onToggle={(e) => setPolicyOpen(e.currentTarget.open)}
      >
        <summary className="flex cursor-pointer items-center gap-2 font-semibold">
          <Settings2 size={16} aria-hidden="true" />
          {t("rewardUi.policyTitle")}
        </summary>
        {policyOpen && (
          <div className="mt-4 grid gap-4">
            {policyStatus && (
              <p
                role="status"
                className="rounded border border-selected/40 bg-selected/10 p-2.5 text-sm font-medium"
              >
                {policyStatus}
              </p>
            )}
            <ErrorNotice error={policyError || op.error} />
            {policyLoading || !policyRes || !draftPolicy ? (
              <p role="status">{t("loading")}</p>
            ) : (
              <>
                <div className="grid gap-2 rounded-lg border p-3 text-xs">
                  <p className="font-medium">
                    {policyRes.worker_installed
                      ? policyRes.automatic_dispatch_available
                        ? t("rewardUi.workerAutomaticActive")
                        : t("rewardUi.workerInstalledPaused")
                      : t("rewardUi.workerDisabledManualOnly")}
                  </p>
                  <p className="text-secondary-foreground">
                    {t("rewardUi.maturityLegend")}
                  </p>
                </div>

                {/* Restore freeze banner */}
                {policyRes.policy.restore_frozen && (
                  <form
                    className="grid gap-2.5 rounded-lg border border-red-600/40 bg-red-500/10 p-3"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (!reconcileConfirm) return;
                      setPolicyStatus("");
                      op.write(
                        WRITE_PATH,
                        {
                          action: "reconcile_restore",
                          branch_id,
                          version: policyRes.policy.version,
                          confirmed: true,
                        },
                        () => {
                          setReconcileConfirm(false);
                          setPolicyStatus(t("rewardUi.restoreReconciled"));
                          notifyAll();
                        },
                      );
                    }}
                  >
                    <strong className="flex items-center gap-1.5">
                      <AlertTriangle size={16} aria-hidden="true" />
                      {t("rewardUi.restoreFrozenTitle")}
                    </strong>
                    <p className="text-xs">{t("rewardUi.restoreFrozenHelp")}</p>
                    <label className="flex items-start gap-2 font-normal">
                      <input
                        type="checkbox"
                        checked={reconcileConfirm}
                        onChange={(e) => setReconcileConfirm(e.target.checked)}
                      />
                      <span>{t("rewardUi.restoreReconcileConfirm")}</span>
                    </label>
                    <Button
                      type="submit"
                      disabled={op.busy || !reconcileConfirm}
                    >
                      {t("rewardUi.restoreReconcileAction")}
                    </Button>
                  </form>
                )}

                {/* Channel readiness & maturity matrix */}
                <div className="overflow-x-auto rounded-lg border" tabIndex={0}>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>{t("privateProfile.channel")}</TableHead>
                        <TableHead>{t("rewardUi.policySwitch")}</TableHead>
                        <TableHead>{t("rewardUi.adapterStatus")}</TableHead>
                        <TableHead>{t("rewardUi.maturityLevel")}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {Object.entries(policyRes.channels).map(([ch, info]) => (
                        <TableRow key={ch}>
                          <TableCell className="font-medium">
                            {t("privateProfile.channels." + ch, {
                              defaultValue: ch,
                            })}
                          </TableCell>
                          <TableCell>
                            {t(info.enabled ? "active" : "inactive")}
                          </TableCell>
                          <TableCell className="text-xs">
                            {info.configured
                              ? (info.adapter ?? t("active"))
                              : t("rewardUi.status.provider_not_configured")}
                          </TableCell>
                          <TableCell>
                            <span className="rounded border px-2 py-0.5 text-xs">
                              {t("rewardUi.maturity." + info.maturity, {
                                defaultValue: info.maturity,
                              })}
                            </span>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>

                {/* Policy configuration form */}
                <form
                  className="grid gap-3 rounded-lg border p-3 sm:grid-cols-2"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (
                      !draftPolicy.rehearsal &&
                      !(await confirmAction(t("rewardUi.liveModeConfirm")))
                    )
                      return;
                    setPolicyStatus("");
                    const allowlist = draftPolicy.rehearsal_customers_text
                      .split(/[\s,]+/)
                      .map((v) => v.trim())
                      .filter(Boolean);
                    op.write(
                      WRITE_PATH,
                      {
                        action: "configure_policy",
                        branch_id,
                        version: policyRes.policy.version,
                        dispatcher_enabled: draftPolicy.dispatcher_enabled,
                        paused: draftPolicy.paused,
                        rehearsal: draftPolicy.rehearsal,
                        rehearsal_customers: allowlist,
                        email_enabled: draftPolicy.email_enabled,
                        sms_enabled: draftPolicy.sms_enabled,
                        whatsapp_enabled: draftPolicy.whatsapp_enabled,
                        push_enabled: draftPolicy.push_enabled,
                        quiet_start_hour: draftPolicy.quiet_start_hour,
                        quiet_end_hour: draftPolicy.quiet_end_hour,
                        quiet_expiry_policy: draftPolicy.quiet_expiry_policy,
                        per_customer_daily_cap:
                          draftPolicy.per_customer_daily_cap,
                        per_org_hourly_cap: draftPolicy.per_org_hourly_cap,
                        reconnect_ramp_per_tick:
                          draftPolicy.reconnect_ramp_per_tick,
                        attempt_retention_days:
                          draftPolicy.attempt_retention_days,
                      },
                      () => {
                        setPolicyStatus(t("saved"));
                        notifyAll();
                      },
                    );
                  }}
                >
                  <label className="flex items-start gap-2 font-normal">
                    <input
                      type="checkbox"
                      checked={draftPolicy.rehearsal}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          rehearsal: e.target.checked,
                        })
                      }
                    />
                    <span>{t("rewardUi.rehearsalMode")}</span>
                  </label>
                  <label className="flex items-start gap-2 font-normal">
                    <input
                      type="checkbox"
                      checked={draftPolicy.paused}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          paused: e.target.checked,
                        })
                      }
                    />
                    <span>{t("rewardUi.pauseAllDispatch")}</span>
                  </label>
                  <label className="flex items-start gap-2 font-normal sm:col-span-2">
                    <input
                      type="checkbox"
                      checked={draftPolicy.dispatcher_enabled}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          dispatcher_enabled: e.target.checked,
                        })
                      }
                    />
                    <span>{t("rewardUi.enableAutoDispatcher")}</span>
                  </label>
                  {(
                    [
                      ["whatsapp_enabled", "whatsapp"],
                      ["push_enabled", "push"],
                      ["sms_enabled", "sms"],
                      ["email_enabled", "email"],
                    ] as const
                  ).map(([field, ch]) => (
                    <label
                      key={field}
                      className="flex items-start gap-2 font-normal"
                    >
                      <input
                        type="checkbox"
                        checked={draftPolicy[field]}
                        onChange={(e) =>
                          setDraftPolicy({
                            ...draftPolicy,
                            [field]: e.target.checked,
                          })
                        }
                      />
                      <span>
                        {t("rewardUi.enableChannel")}:{" "}
                        {t("privateProfile.channels." + ch)}
                      </span>
                    </label>
                  ))}
                  <label className="sm:col-span-2">
                    {t("rewardUi.rehearsalAllowlist")}
                    <Input
                      value={draftPolicy.rehearsal_customers_text}
                      placeholder="32-hex customer IDs"
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          rehearsal_customers_text: e.target.value,
                        })
                      }
                    />
                  </label>
                  <label>
                    {t("rewardUi.quietStartHour")}
                    <Input
                      type="number"
                      min={0}
                      max={23}
                      value={draftPolicy.quiet_start_hour}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          quiet_start_hour: Number(e.target.value),
                        })
                      }
                    />
                  </label>
                  <label>
                    {t("rewardUi.quietEndHour")}
                    <Input
                      type="number"
                      min={0}
                      max={23}
                      value={draftPolicy.quiet_end_hour}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          quiet_end_hour: Number(e.target.value),
                        })
                      }
                    />
                  </label>
                  <label className="sm:col-span-2">
                    {t("rewardUi.quietExpiryPolicy")}
                    <select
                      value={draftPolicy.quiet_expiry_policy}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          quiet_expiry_policy: e.target
                            .value as PolicyData["quiet_expiry_policy"],
                        })
                      }
                    >
                      {(
                        [
                          "suppress_if_expired",
                          "defer_to_manual",
                          "send_before_expiry_window",
                        ] as const
                      ).map((opt) => (
                        <option key={opt} value={opt}>
                          {t("rewardUi.quietPolicies." + opt)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    {t("rewardUi.perCustomerDailyCap")}
                    <Input
                      type="number"
                      min={1}
                      max={20}
                      value={draftPolicy.per_customer_daily_cap}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          per_customer_daily_cap: Number(e.target.value),
                        })
                      }
                    />
                  </label>
                  <label>
                    {t("rewardUi.perOrgHourlyCap")}
                    <Input
                      type="number"
                      min={1}
                      max={1000}
                      value={draftPolicy.per_org_hourly_cap}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          per_org_hourly_cap: Number(e.target.value),
                        })
                      }
                    />
                  </label>
                  <label>
                    {t("rewardUi.reconnectRamp")}
                    <Input
                      type="number"
                      min={1}
                      max={25}
                      value={draftPolicy.reconnect_ramp_per_tick}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          reconnect_ramp_per_tick: Number(e.target.value),
                        })
                      }
                    />
                  </label>
                  <label>
                    {t("rewardUi.attemptRetentionDays")}
                    <Input
                      type="number"
                      min={7}
                      max={365}
                      value={draftPolicy.attempt_retention_days}
                      onChange={(e) =>
                        setDraftPolicy({
                          ...draftPolicy,
                          attempt_retention_days: Number(e.target.value),
                        })
                      }
                    />
                  </label>
                  <Button
                    type="submit"
                    variant="select"
                    disabled={op.busy}
                    className="sm:col-span-2"
                  >
                    {t("rewardUi.savePolicy")}
                  </Button>
                </form>
              </>
            )}
          </div>
        )}
      </details>

      {/* 3. Aggregate Metrics & Health */}
      <details
        className="panel"
        open={metricsOpen}
        onToggle={(e) => setMetricsOpen(e.currentTarget.open)}
      >
        <summary className="flex cursor-pointer items-center gap-2 font-semibold">
          <Bell size={16} aria-hidden="true" />
          {t("rewardUi.metricsTitle")}
        </summary>
        {metricsOpen && (
          <div className="mt-4 grid gap-3">
            {metricsMsg && (
              <p role="status" className="text-xs font-medium">
                {metricsMsg}
              </p>
            )}
            <ErrorNotice error={metricsError || op.error} />
            {metricsLoading || !metrics ? (
              <p role="status">{t("loading")}</p>
            ) : (
              <>
                {metrics.alerts.length > 0 && (
                  <div className="grid gap-1 rounded-lg border border-amber-600/40 bg-amber-500/10 p-3 text-xs">
                    <strong>{t("rewardUi.activeAlerts")}</strong>
                    {metrics.alerts.map((al) => (
                      <p key={al}>
                        {t("rewardUi.alerts." + al, { defaultValue: al })}
                      </p>
                    ))}
                  </div>
                )}
                <dl className="grid gap-3 rounded-lg border p-3 text-xs sm:grid-cols-3">
                  <div>
                    <dt className="text-secondary-foreground">
                      {t("rewardUi.oldestQueueAge")}
                    </dt>
                    <dd className="font-semibold">
                      {metrics.oldest_queue_age_seconds} s
                    </dd>
                  </div>
                  <div>
                    <dt className="text-secondary-foreground">
                      {t("rewardUi.latencyAvgP95")}
                    </dt>
                    <dd className="font-semibold">
                      {metrics.latency_ms.avg} / {metrics.latency_ms.p95} ms (
                      {metrics.latency_ms.samples})
                    </dd>
                  </div>
                  <div>
                    <dt className="text-secondary-foreground">
                      {t("rewardUi.failuresCount")}
                    </dt>
                    <dd className="font-semibold">{metrics.failures}</dd>
                  </div>
                  <div>
                    <dt className="text-secondary-foreground">
                      {t("rewardUi.suppressionsCount")}
                    </dt>
                    <dd className="font-semibold">{metrics.suppressions}</dd>
                  </div>
                  <div>
                    <dt className="text-secondary-foreground">
                      {t("rewardUi.duplicatesAvoided")}
                    </dt>
                    <dd className="font-semibold">
                      {metrics.duplicates_avoided}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-secondary-foreground">
                      {t("rewardUi.manualContactsCount")}
                    </dt>
                    <dd className="font-semibold">{metrics.manual_contacts}</dd>
                  </div>
                </dl>
                {Object.keys(metrics.by_notice_state).length > 0 && (
                  <div className="flex flex-wrap gap-2 text-xs">
                    {Object.entries(metrics.by_notice_state).map(([st, n]) => (
                      <span key={st} className="rounded border px-2 py-0.5">
                        {t("rewardUi.noticeStates." + st, { defaultValue: st })}
                        : {n}
                      </span>
                    ))}
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    onClick={() => setMetricsRev((n) => n + 1)}
                  >
                    <RefreshCw size={15} className="mr-1.5" />
                    {t("refresh")}
                  </Button>
                  <Button
                    type="button"
                    disabled={op.busy}
                    onClick={() => {
                      setMetricsMsg("");
                      op.write<{ pruned: number }>(
                        WRITE_PATH,
                        { action: "prune_attempts", branch_id },
                        (res) => {
                          setMetricsMsg(
                            t("rewardUi.prunedAttempts") + ": " + res.pruned,
                          );
                          setMetricsRev((n) => n + 1);
                        },
                      );
                    }}
                  >
                    {t("rewardUi.pruneAttempts")}
                  </Button>
                </div>
              </>
            )}
          </div>
        )}
      </details>
    </div>
  );
}
