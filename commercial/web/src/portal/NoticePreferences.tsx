import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Bell,
  CheckCircle2,
  ShieldAlert,
  ShieldCheck,
  Smartphone,
} from "lucide-react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  type ContactChannel,
  type ContactPurpose,
  type DestinationType,
  errorDetail,
  PortalError,
  type PortalPrivateProfile,
  type PortalPushConfigResponse,
  request,
  type View,
} from "./api";
import {
  currentNotificationPermission,
  isPushSupported,
  needsHomeScreen,
  subscribeBrowserPush,
  unsubscribeBrowserPush,
} from "./push";

const CONFIGURABLE_PURPOSES: Exclude<ContactPurpose, "promotional">[] = [
  "award_available",
  "award_reminder",
  "final_rank_no_prize",
];
const CHANNELS: ContactChannel[] = [
  "portal",
  "whatsapp",
  "push",
  "sms",
  "email",
];
const OPT_OUT_CHANNELS = [
  "all",
  "portal",
  "whatsapp",
  "push",
  "sms",
  "email",
] as const;

const PASSWORD_MS = 5 * 60 * 1000;

type ConsentDraft = Record<string, boolean>;

function consentKey(purpose: ContactPurpose, channel: ContactChannel): string {
  return `${purpose}:${channel}`;
}

function initialDraft(profile: PortalPrivateProfile): ConsentDraft {
  const draft: ConsentDraft = {};
  for (const purpose of CONFIGURABLE_PURPOSES) {
    for (const channel of CHANNELS) {
      const c = profile.contact.consents[purpose]?.[channel];
      const e = profile.contact.eligibility[purpose]?.[channel];
      if (c?.explicit) {
        draft[consentKey(purpose, channel)] = Boolean(c.granted);
      } else if (purpose === "award_available" && channel === "portal") {
        draft[consentKey(purpose, channel)] = Boolean(e?.eligible);
      } else {
        draft[consentKey(purpose, channel)] = false;
      }
    }
  }
  return draft;
}

export function NoticePreferences({
  view,
  csrf,
  date,
  onSessionExpired,
  onGoToData,
}: {
  view: View;
  csrf: string;
  date: (ts: number) => string;
  onSessionExpired: () => void;
  onGoToData: () => void;
}) {
  const { t } = useTranslation();
  const [profile, setProfile] = useState<PortalPrivateProfile | null>(null);
  const [pushConfig, setPushConfig] = useState<PortalPushConfigResponse | null>(
    null,
  );
  const [pushSupported] = useState<boolean>(() => isPushSupported());
  const [pushPermission, setPushPermission] = useState<
    NotificationPermission | "unsupported"
  >(() => currentNotificationPermission());
  const [pushDeviceLabel, setPushDeviceLabel] = useState("");
  const [unlinkConfirmId, setUnlinkConfirmId] = useState<string | null>(null);
  const [unlinkAllConfirm, setUnlinkAllConfirm] = useState(false);
  const [loading, setLoading] = useState(
    Boolean(view.profile.private_profiles),
  );
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [errorCode, setErrorCode] = useState("");

  // Verification forms state
  const [phoneVerifyChannel, setPhoneVerifyChannel] = useState<
    "sms" | "whatsapp"
  >("sms");
  const [phoneCode, setPhoneCode] = useState("");
  const [phoneChallengeId, setPhoneChallengeId] = useState<string | null>(null);

  const [emailCode, setEmailCode] = useState("");
  const [emailChallengeId, setEmailChallengeId] = useState<string | null>(null);

  // Granular consent matrix draft
  const [baseline, setBaseline] = useState<ConsentDraft>({});
  const [draft, setDraft] = useState<ConsentDraft>({});
  const [liftSelfOptOut, setLiftSelfOptOut] = useState(false);

  // Immediate opt-out state
  const [optOutChannel, setOptOutChannel] =
    useState<(typeof OPT_OUT_CHANNELS)[number]>("all");
  const [optOutConfirmed, setOptOutConfirmed] = useState(false);

  // One password covers this screen for a few minutes, then it is forgotten
  const [password, setPassword] = useState("");
  const [passwordKept, setPasswordKept] = useState(false);

  const activeAbort = useRef<AbortController | null>(null);

  function forgetPassword() {
    setPassword("");
    setPasswordKept(false);
  }
  useEffect(() => {
    if (!passwordKept) return;
    const timer = window.setTimeout(forgetPassword, PASSWORD_MS);
    return () => window.clearTimeout(timer);
  }, [passwordKept]);

  const errorText = (code: string) =>
    t("portalErrors." + code, { defaultValue: t("error") });

  const load = useCallback(async () => {
    if (!view.profile.private_profiles) {
      setLoading(false);
      return;
    }
    activeAbort.current?.abort();
    const controller = new AbortController();
    activeAbort.current = controller;
    setLoading(true);
    setErrorCode("");
    try {
      const [data, pushData] = await Promise.all([
        request<PortalPrivateProfile>(
          "account",
          { action: "private_view" },
          csrf,
          controller.signal,
        ),
        request<PortalPushConfigResponse>(
          "account",
          { action: "push_config" },
          csrf,
          controller.signal,
        ),
      ]);
      if (!controller.signal.aborted) {
        setProfile(data);
        setPushConfig(pushData);
        setPushPermission(currentNotificationPermission());
        const init = initialDraft(data);
        setBaseline(init);
        setDraft(init);
        setPhoneChallengeId(
          data.contact.verification.phone?.pending_challenge?.challenge_id ??
            null,
        );
        setEmailChallengeId(
          data.contact.verification.email?.pending_challenge?.challenge_id ??
            null,
        );
        if (!data.whatsapp_available) {
          setPhoneVerifyChannel("sms");
        }
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [csrf, onSessionExpired, view.profile.private_profiles]);

  useEffect(() => {
    void load();
    return () => {
      activeAbort.current?.abort();
      setProfile(null);
      setPushConfig(null);
      setPushDeviceLabel("");
      setUnlinkConfirmId(null);
      setUnlinkAllConfirm(false);
      setPhoneCode("");
      setEmailCode("");
    };
  }, [load]);

  if (!view.profile.private_profiles) {
    return (
      <section className="panel grid gap-3">
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <Bell size={20} />
          {t("noticePrefs.title")}
        </h2>
        <p className="text-sm text-secondary-foreground">
          {t("noticePrefs.disabledNote")}
        </p>
      </section>
    );
  }

  async function requestVerification(
    destType: DestinationType,
    channel: "sms" | "whatsapp" | "email",
  ) {
    if (busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      const res = await request<{
        challenge_id: string;
        expires_ts: number;
      }>(
        "account",
        {
          action: "contact_verify_request",
          password,
          destination_type: destType,
          channel,
        },
        csrf,
      );
      setPasswordKept(true);
      if (destType === "phone") {
        setPhoneChallengeId(res.challenge_id);
      } else {
        setEmailChallengeId(res.challenge_id);
      }
      setStatus(
        t("noticePrefs.verifyRequested", { date: date(res.expires_ts) }),
      );
      await load();
    } catch (err) {
      setPasswordKept(false);
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function confirmVerification(
    destType: DestinationType,
    challengeId: string | null,
    code: string,
  ) {
    if (!challengeId || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "contact_verify_confirm",
          challenge_id: challengeId,
          code: code.trim(),
        },
        csrf,
      );
      if (destType === "phone") {
        setPhoneCode("");
        setPhoneChallengeId(null);
      } else {
        setEmailCode("");
        setEmailChallengeId(null);
      }
      setStatus(t("noticePrefs.verifyConfirmed"));
      await load();
    } catch (err) {
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveConsents(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || busy) return;
    const decisions = [];
    for (const purpose of CONFIGURABLE_PURPOSES) {
      for (const channel of CHANNELS) {
        const key = consentKey(purpose, channel);
        if (draft[key] !== baseline[key]) {
          const current = profile.contact.consents[purpose]?.[channel];
          decisions.push({
            purpose,
            channel,
            granted: Boolean(draft[key]),
            notice_version: profile.contact.notice_versions[purpose],
            expected_version: current?.version ?? 0,
          });
        }
      }
    }
    if (!decisions.length) {
      setStatus(t("noticePrefs.noConsentChanges"));
      return;
    }
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "contact_consent_set",
          password,
          decisions,
          lift_self_opt_out: liftSelfOptOut,
        },
        csrf,
      );
      setPasswordKept(true);
      setLiftSelfOptOut(false);
      setStatus(t("noticePrefs.consentsSaved"));
      await load();
    } catch (err) {
      setPasswordKept(false);
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function submitOptOut(e: React.FormEvent) {
    e.preventDefault();
    if (!optOutConfirmed || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "contact_opt_out",
          password,
          channel: optOutChannel,
          confirmed: true,
        },
        csrf,
      );
      setPasswordKept(true);
      if (optOutChannel === "all" || optOutChannel === "push") {
        await unsubscribeBrowserPush();
      }
      setOptOutConfirmed(false);
      setStatus(t("noticePrefs.optOutDone"));
      await load();
    } catch (err) {
      setPasswordKept(false);
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function linkCurrentPushDevice(e: React.FormEvent) {
    e.preventDefault();
    if (!pushConfig?.vapid_public_key || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      const subData = await subscribeBrowserPush(pushConfig.vapid_public_key);
      await request(
        "account",
        {
          action: "push_subscribe",
          password,
          endpoint: subData.endpoint,
          p256dh: subData.p256dh,
          auth: subData.auth,
          device_label: pushDeviceLabel.trim() || undefined,
        },
        csrf,
      );
      setPasswordKept(true);
      setPushDeviceLabel("");
      setPushPermission(currentNotificationPermission());
      setStatus(t("noticePrefs.pushLinkedSuccess"));
      await load();
    } catch (err) {
      setPasswordKept(false);
      setPushPermission(currentNotificationPermission());
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      const code = errorDetail(err);
      setErrorCode(code && code !== "error" ? code : "push_subscribe_failed");
    } finally {
      setBusy(false);
    }
  }

  async function unlinkPushDevice(
    subscriptionId: string,
    isCurrentSession: boolean,
  ) {
    if (busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "push_unsubscribe",
          subscription_id: subscriptionId,
          confirmed: true,
        },
        csrf,
      );
      if (isCurrentSession) {
        await unsubscribeBrowserPush();
      }
      setUnlinkConfirmId(null);
      setStatus(t("noticePrefs.pushUnlinkedSuccess"));
      await load();
    } catch (err) {
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  async function unlinkAllPushDevices(e: React.FormEvent) {
    e.preventDefault();
    if (!unlinkAllConfirm || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "push_unsubscribe",
          all_devices: true,
          confirmed: true,
        },
        csrf,
      );
      await unsubscribeBrowserPush();
      setUnlinkAllConfirm(false);
      setUnlinkConfirmId(null);
      setStatus(t("noticePrefs.pushUnlinkedSuccess"));
      await load();
    } catch (err) {
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusy(false);
    }
  }

  const passwordField = !passwordKept && (
    <label>
      {t("myData.reauthPassword")}
      <Input
        type="password"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        required
        minLength={12}
        maxLength={128}
        autoComplete="current-password"
      />
    </label>
  );
  const pushReady = Boolean(
    pushConfig?.enabled && pushConfig.configured && pushConfig.vapid_public_key,
  );
  /** Say what a channel still needs, or nothing when notices can reach it. */
  function missing(channel: ContactChannel): string | undefined {
    if (!profile || channel === "portal") return undefined;
    if (channel === "push")
      return pushConfig?.subscriptions.length
        ? undefined
        : pushReady
          ? "push_not_subscribed"
          : "store_disabled";
    const email = channel === "email";
    if (!(email ? profile.email : profile.phone)) return "no_destination";
    if (channel === "whatsapp" && !profile.whatsapp_available)
      return "whatsapp_unavailable";
    return profile.contact.verification[email ? "email" : "phone"].verified
      ? undefined
      : "destination_unverified";
  }
  // A permission given before stays visible, so it can always be withdrawn
  const usable = CHANNELS.filter(
    (channel) =>
      !missing(channel) ||
      CONFIGURABLE_PURPOSES.some((p) => baseline[consentKey(p, channel)]),
  );
  const unavailable = CHANNELS.filter((channel) => !usable.includes(channel));
  const hasChanges = CONFIGURABLE_PURPOSES.some((p) =>
    CHANNELS.some(
      (ch) => draft[consentKey(p, ch)] !== baseline[consentKey(p, ch)],
    ),
  );
  const allSuppressions = profile
    ? [
        ...(profile.contact.suppressions.phone ?? []),
        ...(profile.contact.suppressions.email ?? []),
      ]
    : [];
  const hasSelfSuppression = allSuppressions.some((s) => !s.provider_managed);
  const profileBlocked = Boolean(
    profile && (profile.assisted_pending || profile.revalidation_required),
  );

  return (
    <fieldset
      disabled={busy}
      aria-busy={busy || loading}
      className="grid min-w-0 gap-4"
    >
      <section className="panel grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Bell size={20} />
            {t("noticePrefs.title")}
          </h2>
          <Button type="button" variant="secondary" onClick={onGoToData}>
            {t("nav.data")}
          </Button>
        </div>
        <p className="text-sm text-secondary-foreground">
          {t("noticePrefs.intro")}
        </p>
        {passwordKept && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <span>{t("noticePrefs.passwordKept")}</span>
            <Button type="button" variant="secondary" onClick={forgetPassword}>
              {t("noticePrefs.passwordForget")}
            </Button>
          </div>
        )}
        {loading && <p role="status">{t("loading")}</p>}
        {status && (
          <p role="status" className="rounded-lg border border-selected p-3">
            {status}
          </p>
        )}
        {errorCode && (
          <p
            role="alert"
            className="rounded-lg border border-red-500/50 bg-red-500/10 p-3 text-sm"
          >
            {errorText(errorCode)}
          </p>
        )}
      </section>

      {profile && (
        <section className="panel grid gap-4">
          <h3 className="flex items-center gap-2 font-semibold">
            <ShieldCheck size={18} />
            {t("noticePrefs.verificationTitle")}
          </h3>
          <p className="text-xs text-secondary-foreground">
            {t("noticePrefs.verificationNote")}
          </p>
          {profileBlocked && (
            <div className="rounded-lg border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
              <p>{t("noticePrefs.confirmProfileFirst")}</p>
              <Button
                type="button"
                variant="secondary"
                className="mt-2"
                onClick={onGoToData}
              >
                {t("nav.data")}
              </Button>
            </div>
          )}

          {/* Phone verification */}
          <div className="grid gap-3 rounded-lg border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <strong>{t("myData.phone")}</strong>
                <p className="text-sm text-secondary-foreground">
                  {profile.phone_local ??
                    profile.phone ??
                    t("noticePrefs.notSet")}
                </p>
              </div>
              <span className="rounded-full border px-2.5 py-0.5 text-xs font-medium">
                {!profile.phone
                  ? t("noticePrefs.status.missing")
                  : profile.contact.verification.phone.verified
                    ? t("noticePrefs.status.verified")
                    : profile.contact.verification.phone.revalidation_required
                      ? t("noticePrefs.status.revalidation")
                      : t("noticePrefs.status.unverified")}
              </span>
            </div>
            {profile.contact.verification.phone.verified &&
              profile.contact.verification.phone.verified_ts && (
                <p className="flex items-center gap-1.5 text-xs text-green-700 dark:text-green-400">
                  <CheckCircle2 size={14} />
                  {t("noticePrefs.verifiedOn", {
                    date: date(profile.contact.verification.phone.verified_ts),
                  })}
                </p>
              )}
            {profile.phone &&
              !profile.contact.verification.phone.verified &&
              !profileBlocked && (
                <div className="grid gap-3 border-t pt-3">
                  <form
                    className="grid gap-2 sm:grid-cols-2"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void requestVerification("phone", phoneVerifyChannel);
                    }}
                  >
                    <label>
                      {t("noticePrefs.verifyChannel")}
                      <select
                        value={phoneVerifyChannel}
                        onChange={(e) =>
                          setPhoneVerifyChannel(
                            e.target.value as "sms" | "whatsapp",
                          )
                        }
                      >
                        <option value="sms">
                          {t("noticePrefs.channels.sms")}
                        </option>
                        {profile.whatsapp_available && (
                          <option value="whatsapp">
                            {t("noticePrefs.channels.whatsapp")}
                          </option>
                        )}
                      </select>
                    </label>
                    {passwordField}
                    <div className="sm:col-span-2">
                      <Button
                        type="submit"
                        variant="secondary"
                        disabled={password.length < 12}
                      >
                        {t("noticePrefs.requestPhoneCode")}
                      </Button>
                    </div>
                  </form>

                  {phoneChallengeId && (
                    <form
                      className="grid gap-2 rounded-lg bg-muted/40 p-3 sm:grid-cols-[1fr_auto] sm:items-end"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void confirmVerification(
                          "phone",
                          phoneChallengeId,
                          phoneCode,
                        );
                      }}
                    >
                      <label>
                        {t("noticePrefs.enterPhoneCode")}
                        <Input
                          value={phoneCode}
                          onChange={(e) => setPhoneCode(e.target.value)}
                          inputMode="numeric"
                          pattern="[0-9]{6}"
                          maxLength={6}
                          required
                          autoComplete="one-time-code"
                          placeholder="123456"
                        />
                      </label>
                      <Button
                        type="submit"
                        variant="select"
                        disabled={phoneCode.trim().length !== 6}
                      >
                        {t("noticePrefs.confirmCode")}
                      </Button>
                    </form>
                  )}
                </div>
              )}
          </div>

          {/* Email verification */}
          <div className="grid gap-3 rounded-lg border p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <strong>{t("myData.email")}</strong>
                <p className="text-sm text-secondary-foreground">
                  {profile.email ?? t("noticePrefs.notSet")}
                </p>
              </div>
              <span className="rounded-full border px-2.5 py-0.5 text-xs font-medium">
                {!profile.email
                  ? t("noticePrefs.status.missing")
                  : profile.contact.verification.email.verified
                    ? t("noticePrefs.status.verified")
                    : profile.contact.verification.email.revalidation_required
                      ? t("noticePrefs.status.revalidation")
                      : t("noticePrefs.status.unverified")}
              </span>
            </div>
            {profile.contact.verification.email.verified &&
              profile.contact.verification.email.verified_ts && (
                <p className="flex items-center gap-1.5 text-xs text-green-700 dark:text-green-400">
                  <CheckCircle2 size={14} />
                  {t("noticePrefs.verifiedOn", {
                    date: date(profile.contact.verification.email.verified_ts),
                  })}
                </p>
              )}
            {profile.email &&
              !profile.contact.verification.email.verified &&
              !profileBlocked && (
                <div className="grid gap-3 border-t pt-3">
                  <form
                    className="grid gap-2 sm:grid-cols-[1fr_auto] sm:items-end"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void requestVerification("email", "email");
                    }}
                  >
                    {passwordField}
                    <Button
                      type="submit"
                      variant="secondary"
                      disabled={password.length < 12}
                    >
                      {t("noticePrefs.requestEmailCode")}
                    </Button>
                  </form>

                  {emailChallengeId && (
                    <form
                      className="grid gap-2 rounded-lg bg-muted/40 p-3 sm:grid-cols-[1fr_auto] sm:items-end"
                      onSubmit={(e) => {
                        e.preventDefault();
                        void confirmVerification(
                          "email",
                          emailChallengeId,
                          emailCode,
                        );
                      }}
                    >
                      <label>
                        {t("noticePrefs.enterEmailCode")}
                        <Input
                          value={emailCode}
                          onChange={(e) => setEmailCode(e.target.value)}
                          inputMode="numeric"
                          pattern="[0-9]{6}"
                          maxLength={6}
                          required
                          autoComplete="one-time-code"
                          placeholder="123456"
                        />
                      </label>
                      <Button
                        type="submit"
                        variant="select"
                        disabled={emailCode.trim().length !== 6}
                      >
                        {t("noticePrefs.confirmCode")}
                      </Button>
                    </form>
                  )}
                </div>
              )}
          </div>
        </section>
      )}

      {profile &&
        pushConfig &&
        (pushReady || pushConfig.subscriptions.length > 0) && (
          <section className="panel grid gap-4">
            <h3 className="flex items-center gap-2 font-semibold">
              <Smartphone size={18} />
              {t("noticePrefs.pushTitle")}
            </h3>
            <p className="text-xs text-secondary-foreground">
              {t("noticePrefs.pushIntro")}
            </p>
            <p className="rounded border p-2 text-xs text-secondary-foreground">
              {t("noticePrefs.pushSharedDeviceHint")}
            </p>

            {!pushConfig.enabled ||
            !pushConfig.configured ||
            !pushConfig.vapid_public_key ? (
              <p className="text-sm text-secondary-foreground">
                {t("noticePrefs.pushStoreDisabled")}
              </p>
            ) : !pushSupported ? (
              <p className="text-sm text-secondary-foreground">
                {t(
                  needsHomeScreen()
                    ? "noticePrefs.pushHomeScreen"
                    : "noticePrefs.pushUnsupported",
                )}
              </p>
            ) : pushPermission === "denied" ? (
              <p className="rounded-lg border border-amber-500/50 bg-amber-500/10 p-3 text-sm">
                {t("noticePrefs.pushPermissionBlocked")}
              </p>
            ) : (
              <form
                className="grid gap-3 rounded-lg border p-3"
                onSubmit={linkCurrentPushDevice}
              >
                <p className="text-xs text-secondary-foreground">
                  {t("noticePrefs.pushConsentNote")}
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  <label>
                    {t("noticePrefs.pushDeviceLabel")}
                    <Input
                      value={pushDeviceLabel}
                      onChange={(e) => setPushDeviceLabel(e.target.value)}
                      maxLength={64}
                      placeholder={t("noticePrefs.pushDevicePlaceholder")}
                    />
                  </label>
                  {passwordField}
                </div>
                <div>
                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={password.length < 12}
                  >
                    {t("noticePrefs.pushLinkButton")}
                  </Button>
                </div>
              </form>
            )}

            <div className="grid gap-2">
              {pushConfig.subscriptions.length === 0 ? (
                <p className="text-sm text-secondary-foreground">
                  {t("noticePrefs.pushNoDevices")}
                </p>
              ) : (
                pushConfig.subscriptions.map((sub) => (
                  <div
                    key={sub.id}
                    className="grid gap-2 rounded-lg border p-3 text-sm"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <strong>{sub.device_label}</strong>
                        <p className="text-xs text-secondary-foreground">
                          {t("noticePrefs.pushLinkedAt", {
                            date: date(sub.created_ts),
                          })}
                          {sub.last_used_ts
                            ? " · " +
                              t("noticePrefs.pushLastUsed", {
                                date: date(sub.last_used_ts),
                              })
                            : ""}
                        </p>
                      </div>
                      {sub.current_session && (
                        <span className="rounded-full border px-2.5 py-0.5 text-xs font-medium">
                          {t("noticePrefs.pushCurrentSession")}
                        </span>
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-3">
                      <label className="flex items-center gap-2 text-xs">
                        <input
                          type="checkbox"
                          className="size-4 shrink-0 accent-selected"
                          checked={unlinkConfirmId === sub.id}
                          onChange={(e) =>
                            setUnlinkConfirmId(e.target.checked ? sub.id : null)
                          }
                        />
                        {t("noticePrefs.pushUnlinkConfirm")}
                      </label>
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={unlinkConfirmId !== sub.id}
                        onClick={() =>
                          void unlinkPushDevice(sub.id, sub.current_session)
                        }
                      >
                        {t("noticePrefs.pushUnlinkButton")}
                      </Button>
                    </div>
                  </div>
                ))
              )}
            </div>

            {pushConfig.subscriptions.length > 0 && (
              <details className="rounded-lg border p-3">
                <summary className="cursor-pointer text-sm font-medium">
                  {t("noticePrefs.pushUnlinkAllSummary")}
                </summary>
                <form
                  className="mt-3 grid gap-3"
                  onSubmit={unlinkAllPushDevices}
                >
                  <label className="flex items-start gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="mt-0.5 size-4 shrink-0 accent-selected"
                      checked={unlinkAllConfirm}
                      onChange={(e) => setUnlinkAllConfirm(e.target.checked)}
                      required
                    />
                    {t("noticePrefs.pushUnlinkAllConfirm")}
                  </label>
                  <div>
                    <Button
                      type="submit"
                      variant="secondary"
                      disabled={!unlinkAllConfirm}
                    >
                      {t("noticePrefs.pushUnlinkAllButton")}
                    </Button>
                  </div>
                </form>
              </details>
            )}
          </section>
        )}

      {profile && (
        <section className="panel grid gap-4">
          <h3 className="font-semibold">{t("noticePrefs.matrixTitle")}</h3>
          <p className="text-xs text-secondary-foreground">
            {t("noticePrefs.matrixNote")}
          </p>
          <p className="rounded border p-2 text-xs text-secondary-foreground">
            {t("noticePrefs.noPromoNote")}
          </p>

          <form className="grid gap-4" onSubmit={saveConsents}>
            {CONFIGURABLE_PURPOSES.map((purpose) => (
              <div key={purpose} className="grid gap-2 rounded-lg border p-3">
                <div>
                  <strong className="text-sm">
                    {t("noticePrefs.purposes." + purpose)}
                  </strong>
                  <p className="text-xs text-secondary-foreground">
                    {t("noticePrefs.purposeHelp." + purpose)}
                  </p>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {usable.map((channel) => {
                    const key = consentKey(purpose, channel);
                    const elig =
                      profile.contact.eligibility[purpose]?.[channel];
                    const providerSuppressed =
                      elig?.reason === "provider_suppressed";
                    return (
                      <label
                        key={channel}
                        className="flex items-start justify-between gap-2 rounded border p-2 text-sm"
                      >
                        <span className="flex items-start gap-2">
                          <input
                            type="checkbox"
                            className="mt-0.5 size-4 shrink-0 accent-selected"
                            disabled={providerSuppressed}
                            checked={Boolean(draft[key])}
                            onChange={(e) =>
                              setDraft((prev) => ({
                                ...prev,
                                [key]: e.target.checked,
                              }))
                            }
                          />
                          <span>{t("noticePrefs.channels." + channel)}</span>
                        </span>
                        <span className="text-right text-xs text-secondary-foreground">
                          {elig?.eligible
                            ? t("noticePrefs.reasons.eligible")
                            : t(
                                "noticePrefs.reasons." +
                                  (elig?.reason ?? "unknown"),
                                {
                                  defaultValue: elig?.reason ?? "",
                                },
                              )}
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            ))}

            {unavailable.length > 0 && (
              <div className="text-sm text-secondary-foreground">
                <p>{t("noticePrefs.unavailableTitle")}</p>
                <ul className="list-disc pl-5">
                  {unavailable.map((channel) => (
                    <li key={channel}>
                      {t("noticePrefs.channels." + channel)}:{" "}
                      {t("noticePrefs.reasons." + missing(channel))}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {hasSelfSuppression && (
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 shrink-0 accent-selected"
                  checked={liftSelfOptOut}
                  onChange={(e) => setLiftSelfOptOut(e.target.checked)}
                />
                {t("noticePrefs.liftSelfOptOut")}
              </label>
            )}

            {passwordField}
            <div>
              <Button
                type="submit"
                variant="select"
                disabled={!hasChanges || password.length < 12}
              >
                {t("noticePrefs.saveConsents")}
              </Button>
            </div>
          </form>
        </section>
      )}

      {profile && (
        <section className="panel grid gap-3">
          <h3 className="flex items-center gap-2 font-semibold">
            <ShieldAlert size={18} />
            {t("noticePrefs.optOutTitle")}
          </h3>
          <p className="text-xs text-secondary-foreground">
            {t("noticePrefs.optOutReassurance")}
          </p>
          <form className="grid gap-3" onSubmit={submitOptOut}>
            <label>
              {t("noticePrefs.optOutChannelLabel")}
              <select
                value={optOutChannel}
                onChange={(e) =>
                  setOptOutChannel(
                    e.target.value as (typeof OPT_OUT_CHANNELS)[number],
                  )
                }
              >
                {OPT_OUT_CHANNELS.map((ch) => (
                  <option key={ch} value={ch}>
                    {t("noticePrefs.channels." + ch)}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-start gap-2 text-sm">
              <input
                type="checkbox"
                className="mt-0.5 size-4 shrink-0 accent-selected"
                checked={optOutConfirmed}
                onChange={(e) => setOptOutConfirmed(e.target.checked)}
                required
              />
              {t("noticePrefs.optOutConfirm")}
            </label>
            {passwordField}
            <div>
              <Button
                type="submit"
                variant="secondary"
                disabled={!optOutConfirmed || password.length < 12}
              >
                {t("noticePrefs.optOutButton")}
              </Button>
            </div>
          </form>
        </section>
      )}
    </fieldset>
  );
}
