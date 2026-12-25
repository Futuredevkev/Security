import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Copy,
  Eye,
  EyeOff,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Upload,
  UserRound,
} from "lucide-react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  api,
  code,
  type Session,
  uploadBinary,
  useRead,
  useWrite,
} from "./api";
import { ErrorNotice, Loading } from "./Common";
import { useTime } from "./Monitoring";
import { confirmAction } from "./Confirm";

export type ReadPurpose = "award_contact" | "customer_request";
type Channel = "portal" | "whatsapp" | "push" | "sms" | "email";
type PreferredChannel = Channel | "in_person";
type RequestEvidence =
  "in_person_verified" | "written_request" | "portal_support_ticket";

type VerificationEntry = {
  has_destination: boolean;
  destination_version: number;
  verified: boolean;
  method: string | null;
  verified_ts: number | null;
  revalidation_required: boolean;
  key_unavailable: boolean;
};

type ConsentEntry = {
  granted: boolean;
  explicit: boolean;
  notice_version: string | null;
  version: number;
  revalidation_required: boolean;
  source: string | null;
  updated_ts: number | null;
};

type EligibilityEntry = {
  eligible: boolean;
  reason: string;
  external: boolean;
  destination_type: "phone" | "email" | null;
  destination_version: number;
  consent_version: number;
};

type SuppressionEntry = {
  channel: string;
  source: string;
  reason: string;
  provider_managed: boolean;
  created_ts: number;
};

type PrivateSummary = {
  exists: boolean;
  profile_ref: string | null;
  version: number;
  active: boolean;
  language: string;
  greeting_name: string | null;
  given_name: string | null;
  family_name: string | null;
  has_phone: boolean;
  phone_masked: string | null;
  phone_version: number;
  whatsapp_available: boolean;
  has_email: boolean;
  email_masked: string | null;
  email_version: number;
  timezone: string | null;
  preferred_channel: PreferredChannel | null;
  revalidation_required: boolean;
  assisted_pending: boolean;
  updated_ts: number | null;
  has_photo: boolean;
  photo_id: string | null;
  photo_version: number;
  photo_content_type: string | null;
  photo_width: number | null;
  photo_height: number | null;
  photo_updated_ts: number | null;
  photo_assisted_pending: boolean;
  photo_revalidation_required: boolean;
  contact: {
    verification: Record<"phone" | "email", VerificationEntry>;
    consents: Record<string, Record<Channel, ConsentEntry>>;
    suppressions: Record<"phone" | "email", SuppressionEntry[]>;
    eligibility: Record<string, Record<Channel, EligibilityEntry>>;
  };
};

type RevealedContact = {
  phone?: string | null;
  phone_local?: string | null;
  email?: string | null;
};

type ProfileEvent = {
  seq: number;
  ts: number;
  actor_kind: string;
  action: string;
  purpose: string;
  evidence_ref: string | null;
  fields?: string[];
};

type PhotoEvent = {
  seq: number;
  ts: number;
  actor_kind: string;
  action: string;
  purpose: string;
  evidence_ref: string | null;
};

type ContactHistoryResponse = {
  consent_events?: {
    seq: number;
    ts: number;
    purpose: string;
    channel: string;
    action: string;
    decision: number;
    actor_kind: string;
    source: string;
    reason: string | null;
  }[];
  contact_events?: {
    seq: number;
    ts: number;
    destination_type: string | null;
    channel: string | null;
    action: string;
    actor_kind: string;
    reason: string | null;
  }[];
};

export type AwardProfileBanner = {
  awardId: string;
  rewardName: string;
  awardState: string;
  expires: number;
  receipt?: string | null;
  statusLabel: string;
  reasonText?: string;
  nextStepLabel: string;
  lastChannel?: string | null;
  lastAttemptTs?: number | null;
  portalReadTs?: number | null;
  manualContactsCount?: number;
};

const CHANNELS: Channel[] = ["portal", "whatsapp", "push", "sms", "email"];
const COUNTRIES = [
  { code: "UY", label: "UY (+598)" },
  { code: "AR", label: "AR (+54)" },
  { code: "BR", label: "BR (+55)" },
  { code: "CL", label: "CL (+56)" },
  { code: "PY", label: "PY (+595)" },
  { code: "ES", label: "ES (+34)" },
  { code: "MX", label: "MX (+52)" },
  { code: "US", label: "US (+1)" },
];
const MAX_UPLOAD_BYTES = 2 * 1024 * 1024;
const ALLOWED_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);

export function PrivateProfilePanel({
  session,
  branch_id,
  customerId,
  alias,
  purpose,
  awardBanner,
  onUpdated,
}: {
  session: Session;
  branch_id: string;
  customerId: string;
  alias?: string | null;
  purpose: ReadPurpose;
  awardBanner?: AwardProfileBanner;
  onUpdated?: () => void;
}) {
  const { t } = useTranslation();
  const time = useTime(session);
  const summaryQuery = useRead<PrivateSummary>("customers/private/read", 0, {
    csrf: session.csrf,
    body: JSON.stringify({
      action: "summary",
      branch_id,
      customer_id: customerId,
      purpose,
    }),
  });
  const [cachedSummary, setCachedSummary] = useState<PrivateSummary>();
  const op = useWrite(session.csrf);
  const [revealed, setRevealed] = useState<RevealedContact>({});
  const [statusMessage, setStatusMessage] = useState("");
  const [photoError, setPhotoError] = useState(false);
  const [uploadBusy, setUploadBusy] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [previewDataUrl, setPreviewDataUrl] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [photoEvidence, setPhotoEvidence] =
    useState<RequestEvidence>("in_person_verified");
  const [photoVerified, setPhotoVerified] = useState(false);
  const [photoAuthorized, setPhotoAuthorized] = useState(false);

  // Assisted upsert controlled fields
  const [greetingName, setGreetingName] = useState("");
  const [givenName, setGivenName] = useState("");
  const [familyName, setFamilyName] = useState("");
  const [phoneInput, setPhoneInput] = useState("");
  const [phoneCountry, setPhoneCountry] = useState("UY");
  const [whatsappAvailable, setWhatsappAvailable] = useState(false);
  const [emailInput, setEmailInput] = useState("");
  const [timezoneInput, setTimezoneInput] = useState(
    session.organization.timezone,
  );
  const [preferredChannel, setPreferredChannel] = useState<string>("");
  const [editEvidence, setEditEvidence] =
    useState<RequestEvidence>("in_person_verified");
  const [editVerified, setEditVerified] = useState(false);
  const [editSeeded, setEditSeeded] = useState(false);

  // Restrictive controls state
  const [optOutChannel, setOptOutChannel] = useState("all");
  const [optOutEvidence, setOptOutEvidence] =
    useState<RequestEvidence>("in_person_verified");
  const [optOutConfirmed, setOptOutConfirmed] = useState(false);

  const [supDestType, setSupDestType] = useState<"phone" | "email">("phone");
  const [supChannel, setSupChannel] = useState("sms");
  const [supSource, setSupSource] = useState("provider_opt_out");
  const [supReason, setSupReason] = useState("sms_stop");
  const [supRef, setSupRef] = useState("");
  const [supConfirmed, setSupConfirmed] = useState(false);

  const [clearPurpose, setClearPurpose] = useState<
    "customer_request" | "closure"
  >("customer_request");
  const [clearConfirmed, setClearConfirmed] = useState(false);

  const [revalEvidence, setRevalEvidence] =
    useState<RequestEvidence>("in_person_verified");
  const [revalVerified, setRevalVerified] = useState(false);

  const [historyTab, setHistoryTab] = useState<
    "" | "history" | "photo_history" | "contact_history"
  >("");
  const [historyData, setHistoryData] = useState<
    ProfileEvent[] | PhotoEvent[] | ContactHistoryResponse | null
  >(null);
  const [historyBusy, setHistoryBusy] = useState(false);
  const [historyError, setHistoryError] = useState("");

  const uploadAbort = useRef<AbortController | null>(null);

  // Wipe all sensitive in-memory state when customer, branch, or session changes or unmounts.
  useEffect(() => {
    setCachedSummary(undefined);
    setRevealed({});
    setStatusMessage("");
    setPhotoError(false);
    setPreviewDataUrl(null);
    setSelectedFile(null);
    setUploadError("");
    setEditSeeded(false);
    setHistoryTab("");
    setHistoryData(null);
    return () => {
      uploadAbort.current?.abort();
      setRevealed({});
      setPreviewDataUrl(null);
      setSelectedFile(null);
    };
  }, [branch_id, customerId, session.csrf]);

  useEffect(() => {
    if (summaryQuery.data) setCachedSummary(summaryQuery.data);
  }, [summaryQuery.data]);

  const summary = summaryQuery.data ?? cachedSummary;

  useEffect(() => {
    if (!summary || editSeeded) return;
    setGreetingName(summary.greeting_name ?? "");
    setGivenName(summary.given_name ?? "");
    setFamilyName(summary.family_name ?? "");
    setWhatsappAvailable(summary.whatsapp_available);
    setTimezoneInput(summary.timezone ?? session.organization.timezone);
    setPreferredChannel(summary.preferred_channel ?? "");
    setEditSeeded(true);
  }, [summary, editSeeded, session.organization.timezone]);

  useEffect(() => {
    setPhotoError(false);
  }, [summary?.photo_id]);

  useEffect(() => {
    if (!summary) return;
    if (!summary.has_phone && summary.has_email) {
      setSupDestType("email");
      setSupChannel("email");
      setSupReason("email_unsubscribe");
    } else if (summary.has_phone && !summary.has_email) {
      setSupDestType("phone");
      setSupChannel("sms");
      setSupReason("sms_stop");
    }
  }, [summary]);

  if (!summary) return <Loading {...summaryQuery} />;

  const reasonLabel = (codeName: string) =>
    t(["privateProfile.reasons." + codeName, "errors." + codeName], {
      defaultValue: codeName,
    });

  const channelLabel = (ch: string) =>
    t("privateProfile.channels." + ch, { defaultValue: ch });

  function refreshAll() {
    setRevealed({});
    setEditSeeded(false);
    summaryQuery.refresh();
    onUpdated?.();
  }

  async function revealFields(
    fields: ("phone" | "email")[],
    populateEdit = false,
  ) {
    if (!(await confirmAction(t("privateProfile.revealConfirm")))) return;
    setStatusMessage("");
    op.write<RevealedContact>(
      "customers/private/read",
      {
        action: "reveal",
        branch_id,
        customer_id: customerId,
        purpose,
        fields,
        confirmed: true,
      },
      (data) => {
        setRevealed((prev) => ({ ...prev, ...data }));
        if (populateEdit) {
          if (typeof data.phone === "string") setPhoneInput(data.phone);
          if (typeof data.email === "string") setEmailInput(data.email);
        }
        setStatusMessage(t("privateProfile.revealedNotice"));
      },
    );
  }

  async function copyRevealed(field: "phone" | "email", value: string) {
    setStatusMessage("");
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(value);
      } else {
        throw new Error("clipboard");
      }
    } catch {
      setStatusMessage(t("privateProfile.copyManual"));
    }
    await op.write(
      "customers/private/write",
      {
        action: "log_copy",
        branch_id,
        customer_id: customerId,
        purpose,
        field,
      },
      () => {
        setStatusMessage(t("privateProfile.copiedAudited"));
      },
    );
  }

  function handleFilePick(file: File | null) {
    setUploadError("");
    setSelectedFile(null);
    setPreviewDataUrl(null);
    if (!file) return;
    if (!ALLOWED_TYPES.has(file.type)) {
      setUploadError("invalid_image");
      return;
    }
    if (file.size <= 0 || file.size > MAX_UPLOAD_BYTES) {
      setUploadError("invalid_input");
      return;
    }
    setSelectedFile(file);
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") setPreviewDataUrl(reader.result);
    };
    reader.readAsDataURL(file);
  }

  async function submitPhotoUpload(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedFile || !summary || !photoVerified || !photoAuthorized) return;
    if (uploadBusy) return;
    setUploadBusy(true);
    setUploadError("");
    setStatusMessage("");
    const controller = new AbortController();
    uploadAbort.current = controller;
    try {
      const grant = await api<{ upload_token: string }>(
        "customers/private/photo/prepare",
        {
          method: "POST",
          signal: controller.signal,
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": session.csrf,
          },
          body: JSON.stringify({
            branch_id,
            customer_id: customerId,
            version: summary.photo_version,
            request_evidence: photoEvidence,
            titular_verified_in_person: true,
            photo_authorized: true,
          }),
        },
      );
      if (controller.signal.aborted) return;
      await uploadBinary(
        "customers/private/photo",
        selectedFile,
        selectedFile.type,
        {
          "X-CSRF-Token": session.csrf,
          "Idempotency-Key": crypto.randomUUID(),
          "X-Photo-Upload-Token": grant.upload_token,
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setSelectedFile(null);
      setPreviewDataUrl(null);
      setPhotoVerified(false);
      setPhotoAuthorized(false);
      setStatusMessage(t("privateProfile.photoSaved"));
      refreshAll();
    } catch (err) {
      if (!controller.signal.aborted) setUploadError(code(err));
    } finally {
      uploadAbort.current = null;
      setUploadBusy(false);
    }
  }

  async function loadHistory(
    tab: "history" | "photo_history" | "contact_history",
  ) {
    setHistoryTab(tab);
    setHistoryBusy(true);
    setHistoryError("");
    setHistoryData(null);
    try {
      const data = await api<{
        items?: ProfileEvent[] | PhotoEvent[];
        consent_events?: ContactHistoryResponse["consent_events"];
        contact_events?: ContactHistoryResponse["contact_events"];
      }>("customers/private/read", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf,
        },
        body: JSON.stringify({
          action: tab,
          branch_id,
          customer_id: customerId,
          purpose,
        }),
      });
      if (tab === "contact_history") {
        setHistoryData({
          consent_events: data.consent_events ?? [],
          contact_events: data.contact_events ?? [],
        });
      } else {
        setHistoryData(data.items ?? []);
      }
    } catch (err) {
      setHistoryError(code(err));
    } finally {
      setHistoryBusy(false);
    }
  }

  async function exportPrivateRights() {
    if (!(await confirmAction(t("privateProfile.exportConfirm")))) return;
    op.write<Record<string, unknown>>(
      "customers/private/read",
      {
        action: "export",
        branch_id,
        customer_id: customerId,
        purpose: "rights_export",
      },
      (data) => {
        const link = document.createElement("a");
        link.href = URL.createObjectURL(
          new Blob([JSON.stringify(data, null, 2)], {
            type: "application/json",
          }),
        );
        link.download = "private-profile-" + customerId.slice(-8) + ".json";
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        setStatusMessage(t("privateProfile.exported"));
      },
    );
  }

  const supChannelOptions =
    supDestType === "email" ? ["email", "all"] : ["sms", "whatsapp", "all"];
  const supReasonOptions =
    supDestType === "email"
      ? ["email_unsubscribe", "hard_bounce", "spam_complaint"]
      : supChannel === "sms"
        ? ["sms_stop", "spam_complaint"]
        : supChannel === "whatsapp"
          ? ["whatsapp_stop", "spam_complaint"]
          : ["sms_stop", "whatsapp_stop", "spam_complaint"];

  const phoneVer = summary.contact.verification.phone;
  const emailVer = summary.contact.verification.email;
  const awardElig = summary.contact.eligibility.award_available;
  const reminderElig = summary.contact.eligibility.award_reminder;
  const allSuppressions = [
    ...(summary.contact.suppressions.phone ?? []).map((s) => ({
      ...s,
      dest: "phone" as const,
    })),
    ...(summary.contact.suppressions.email ?? []).map((s) => ({
      ...s,
      dest: "email" as const,
    })),
  ];

  const displayName =
    summary.greeting_name ||
    [summary.given_name, summary.family_name].filter(Boolean).join(" ") ||
    alias ||
    t("privateProfile.unnamed");

  return (
    <fieldset
      disabled={op.busy || uploadBusy}
      aria-busy={op.busy || uploadBusy}
      className="grid min-w-0 gap-4 [overflow-wrap:anywhere]"
    >
      <p className="rounded-md border bg-muted/40 p-2.5 text-xs text-secondary-foreground">
        {t("privateProfile.ownerOnlyNote")}
      </p>

      {statusMessage && (
        <p
          role="status"
          className="rounded-md border border-selected/40 bg-selected/10 p-2.5 text-sm font-medium"
        >
          {statusMessage}
        </p>
      )}
      <ErrorNotice error={op.error || uploadError} />

      {awardBanner && (
        <section className="grid gap-1.5 rounded-lg border bg-background_alt p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <strong>{awardBanner.rewardName}</strong>
            <span className="rounded border px-2 py-0.5 text-xs font-medium">
              {awardBanner.statusLabel}
            </span>
          </div>
          <p className="text-xs text-secondary-foreground">
            {t("campaign." + awardBanner.awardState)} · {t("ask.f_expires")}:{" "}
            {time(awardBanner.expires)}
            {awardBanner.receipt
              ? " · " + t("campaign.receipt") + ": " + awardBanner.receipt
              : ""}
          </p>
          {awardBanner.reasonText && (
            <p className="text-xs text-secondary-foreground">
              {awardBanner.reasonText}
            </p>
          )}
          <p className="text-xs font-medium">
            {t("rewardUi.nextStep")}: {awardBanner.nextStepLabel}
          </p>
          <p className="text-xs text-secondary-foreground">
            {awardBanner.lastAttemptTs
              ? t("rewardUi.lastAttempt") +
                ": " +
                time(awardBanner.lastAttemptTs) +
                (awardBanner.lastChannel
                  ? " (" + channelLabel(awardBanner.lastChannel) + ")"
                  : "")
              : t("rewardUi.noExternalAttempt")}
            {" · "}
            {awardBanner.portalReadTs
              ? t("rewardUi.portalReadAt") +
                " " +
                time(awardBanner.portalReadTs)
              : t("rewardUi.portalNotRead")}
            {awardBanner.manualContactsCount
              ? " · " +
                t("rewardUi.manualContactsCount") +
                ": " +
                awardBanner.manualContactsCount
              : ""}
          </p>
        </section>
      )}

      {/* Identity + photo card */}
      <section className="flex flex-wrap items-start gap-4 rounded-lg border p-3">
        <div className="flex shrink-0 flex-col items-center gap-1">
          {summary.has_photo && summary.photo_id && !photoError ? (
            <img
              src={
                "/api/v1/customers/private/photo/" +
                summary.photo_id +
                "?purpose=" +
                purpose
              }
              alt={t("privateProfile.photoAlt")}
              className="size-20 rounded-full border object-cover"
              onError={() => setPhotoError(true)}
            />
          ) : (
            <div
              className="flex size-20 items-center justify-center rounded-full border bg-muted text-secondary-foreground"
              role="img"
              aria-label={t("privateProfile.avatarAlt")}
            >
              <UserRound size={36} aria-hidden="true" />
            </div>
          )}
          <span className="max-w-24 text-center text-[11px] text-secondary-foreground">
            {summary.photo_revalidation_required
              ? t("privateProfile.photoRevalidation")
              : summary.photo_assisted_pending
                ? t("privateProfile.assistedPending")
                : summary.has_photo && !photoError
                  ? t("privateProfile.photoPresent")
                  : t("privateProfile.noPhoto")}
          </span>
        </div>

        <div className="grid min-w-0 flex-1 gap-1.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-base font-semibold">{displayName}</h3>
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label={t("refresh")}
              title={t("refresh")}
              onClick={refreshAll}
            >
              <RefreshCw size={15} />
            </Button>
          </div>
          {alias && (
            <p className="text-xs text-secondary-foreground">
              {t("client.alias")}: {alias}
            </p>
          )}
          {(summary.given_name || summary.family_name) && (
            <p className="text-xs text-secondary-foreground">
              {t("privateProfile.fullName")}:{" "}
              {[summary.given_name, summary.family_name]
                .filter(Boolean)
                .join(" ")}
            </p>
          )}
          <p className="text-xs text-secondary-foreground">
            {t("client.preferred")}:{" "}
            {t("client." + summary.language, {
              defaultValue: summary.language,
            })}
            {" · "}
            {t("timezone")}: {summary.timezone ?? session.organization.timezone}
          </p>
          <p className="text-xs text-secondary-foreground">
            {t("privateProfile.preferredChannel")}:{" "}
            {summary.preferred_channel
              ? channelLabel(summary.preferred_channel)
              : t("privateProfile.noPreferredChannel")}
          </p>
          <div className="flex flex-wrap gap-1.5 pt-1 text-xs">
            {!summary.exists && (
              <span className="rounded border px-2 py-0.5">
                {t("privateProfile.notRegistered")}
              </span>
            )}
            {!summary.active && (
              <span className="rounded border border-red-500/40 px-2 py-0.5">
                {t("inactive")}
              </span>
            )}
            {summary.assisted_pending && (
              <span className="rounded border px-2 py-0.5">
                {t("privateProfile.assistedPending")}
              </span>
            )}
            {summary.revalidation_required && (
              <span className="rounded border border-red-500/40 px-2 py-0.5">
                {t("privateProfile.revalidationRequired")}
              </span>
            )}
          </div>
        </div>
      </section>

      {/* Masked destinations with audited reveal & copy */}
      <section className="grid gap-3 rounded-lg border p-3">
        <h4 className="font-semibold">{t("privateProfile.contactDetails")}</h4>

        {/* Phone row */}
        <div className="grid gap-2 rounded-md border p-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="text-xs text-secondary-foreground">
                {t("privateProfile.phone")}
              </span>
              <p className="font-mono text-sm">
                {revealed.phone_local ??
                  revealed.phone ??
                  summary.phone_masked ??
                  t("privateProfile.noContact")}
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {summary.has_phone &&
                summary.active &&
                !summary.revalidation_required &&
                !revealed.phone && (
                  <Button type="button" onClick={() => revealFields(["phone"])}>
                    <Eye size={14} className="mr-1.5" />
                    {t("privateProfile.revealPhone")}
                  </Button>
                )}
              {revealed.phone && (
                <>
                  <Button
                    type="button"
                    onClick={() =>
                      void copyRevealed(
                        "phone",
                        revealed.phone_local ?? revealed.phone ?? "",
                      )
                    }
                  >
                    <Copy size={14} className="mr-1.5" />
                    {t("privateProfile.copyPhone")}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() =>
                      setRevealed((prev) => ({
                        ...prev,
                        phone: undefined,
                        phone_local: undefined,
                      }))
                    }
                  >
                    <EyeOff size={14} className="mr-1.5" />
                    {t("privateProfile.hide")}
                  </Button>
                </>
              )}
            </div>
          </div>
          <p className="text-xs text-secondary-foreground">
            {phoneVer.verified
              ? t("privateProfile.verified") +
                (phoneVer.verified_ts ? " · " + time(phoneVer.verified_ts) : "")
              : phoneVer.revalidation_required
                ? t("privateProfile.revalidationRequired")
                : summary.has_phone
                  ? t("privateProfile.pendingVerification")
                  : t("privateProfile.noContact")}
            {summary.has_phone &&
              " · " +
                (summary.whatsapp_available
                  ? t("privateProfile.whatsappYes")
                  : t("privateProfile.whatsappNo"))}
          </p>
        </div>

        {/* Email row */}
        <div className="grid gap-2 rounded-md border p-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="text-xs text-secondary-foreground">
                {t("privateProfile.email")}
              </span>
              <p className="font-mono text-sm">
                {revealed.email ??
                  summary.email_masked ??
                  t("privateProfile.noContact")}
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {summary.has_email &&
                summary.active &&
                !summary.revalidation_required &&
                !revealed.email && (
                  <Button type="button" onClick={() => revealFields(["email"])}>
                    <Eye size={14} className="mr-1.5" />
                    {t("privateProfile.revealEmail")}
                  </Button>
                )}
              {revealed.email && (
                <>
                  <Button
                    type="button"
                    onClick={() =>
                      void copyRevealed("email", revealed.email ?? "")
                    }
                  >
                    <Copy size={14} className="mr-1.5" />
                    {t("privateProfile.copyEmail")}
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() =>
                      setRevealed((prev) => ({ ...prev, email: undefined }))
                    }
                  >
                    <EyeOff size={14} className="mr-1.5" />
                    {t("privateProfile.hide")}
                  </Button>
                </>
              )}
            </div>
          </div>
          <p className="text-xs text-secondary-foreground">
            {emailVer.verified
              ? t("privateProfile.verified") +
                (emailVer.verified_ts ? " · " + time(emailVer.verified_ts) : "")
              : emailVer.revalidation_required
                ? t("privateProfile.revalidationRequired")
                : summary.has_email
                  ? t("privateProfile.pendingVerification")
                  : t("privateProfile.noContact")}
          </p>
        </div>
      </section>

      {/* Channel permissions & eligibility matrix */}
      <section className="grid gap-2 rounded-lg border p-3">
        <h4 className="font-semibold">
          {t("privateProfile.permissionsTitle")}
        </h4>
        <p className="text-xs text-secondary-foreground">
          {t("privateProfile.titularOnlyConsentNote")}
        </p>
        <div className="grid gap-1.5">
          {CHANNELS.map((ch) => {
            const avail = awardElig[ch];
            const rem = reminderElig[ch];
            return (
              <div
                key={ch}
                className="flex flex-wrap items-center justify-between gap-2 rounded border px-2.5 py-1.5 text-xs"
              >
                <strong className="min-w-20">{channelLabel(ch)}</strong>
                <span>
                  {t("privateProfile.awardNotice")}:{" "}
                  {avail.eligible
                    ? t("privateProfile.authorized")
                    : reasonLabel(avail.reason)}
                </span>
                <span className="text-secondary-foreground">
                  {t("privateProfile.reminder")}:{" "}
                  {rem.eligible
                    ? t("privateProfile.authorized")
                    : reasonLabel(rem.reason)}
                </span>
              </div>
            );
          })}
        </div>
        {allSuppressions.length > 0 && (
          <div className="rounded-md border border-red-500/40 p-2.5 text-xs">
            <strong className="flex items-center gap-1.5">
              <ShieldAlert size={14} aria-hidden="true" />
              {t("privateProfile.activeSuppressions")}
            </strong>
            <ul className="mt-1 space-y-1">
              {allSuppressions.map((s, idx) => (
                <li key={idx}>
                  {channelLabel(s.channel)} ({t("privateProfile." + s.dest)}) ·{" "}
                  {reasonLabel(s.reason)} · {time(s.created_ts)}
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      {/* Post-restore revalidation (only when flagged) */}
      {(summary.revalidation_required || summary.photo_revalidation_required) &&
        summary.active && (
          <section className="grid gap-2.5 rounded-lg border border-red-500/40 p-3">
            <h4 className="font-semibold">
              {t("privateProfile.revalidationTitle")}
            </h4>
            <p className="text-xs text-secondary-foreground">
              {t("privateProfile.revalidationHelp")}
            </p>
            <label>
              {t("privateProfile.requestEvidence")}
              <select
                value={revalEvidence}
                onChange={(e) =>
                  setRevalEvidence(e.target.value as RequestEvidence)
                }
              >
                <option value="in_person_verified">
                  {t("privateProfile.evidence.in_person_verified")}
                </option>
                <option value="written_request">
                  {t("privateProfile.evidence.written_request")}
                </option>
                <option value="portal_support_ticket">
                  {t("privateProfile.evidence.portal_support_ticket")}
                </option>
              </select>
            </label>
            <label className="flex items-start gap-2 font-normal">
              <input
                type="checkbox"
                checked={revalVerified}
                onChange={(e) => setRevalVerified(e.target.checked)}
              />
              <span>{t("privateProfile.titularVerifiedInPerson")}</span>
            </label>
            <div className="flex flex-wrap gap-2">
              {summary.revalidation_required && (
                <Button
                  type="button"
                  disabled={!revalVerified}
                  onClick={() =>
                    op.write(
                      "customers/private/write",
                      {
                        action: "revalidate",
                        branch_id,
                        customer_id: customerId,
                        version: summary.version,
                        request_evidence: revalEvidence,
                        titular_verified_in_person: true,
                      },
                      () => {
                        setRevalVerified(false);
                        setStatusMessage(t("saved"));
                        refreshAll();
                      },
                    )
                  }
                >
                  {t("privateProfile.revalidateProfile")}
                </Button>
              )}
              {summary.photo_revalidation_required && (
                <Button
                  type="button"
                  disabled={!revalVerified}
                  onClick={() =>
                    op.write(
                      "customers/private/write",
                      {
                        action: "photo_revalidate",
                        branch_id,
                        customer_id: customerId,
                        version: summary.photo_version,
                        request_evidence: revalEvidence,
                        titular_verified_in_person: true,
                      },
                      () => {
                        setRevalVerified(false);
                        setStatusMessage(t("saved"));
                        refreshAll();
                      },
                    )
                  }
                >
                  {t("privateProfile.revalidatePhoto")}
                </Button>
              )}
            </div>
          </section>
        )}

      {/* Owner-assisted profile edit */}
      {summary.active && (
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer font-semibold">
            {summary.exists
              ? t("privateProfile.assistedEdit")
              : t("privateProfile.assistedCreate")}
          </summary>
          <form
            className="mt-3 grid gap-3"
            autoComplete="off"
            onSubmit={(e) => {
              e.preventDefault();
              if (!editVerified) return;
              const trimmedPhone = phoneInput.trim();
              const trimmedEmail = emailInput.trim();
              const payload = {
                action: "assisted_upsert",
                branch_id,
                customer_id: customerId,
                version: summary.version,
                request_evidence: editEvidence,
                titular_verified_in_person: true,
                greeting_name: greetingName.trim() || null,
                given_name: givenName.trim() || null,
                family_name: familyName.trim() || null,
                phone: trimmedPhone || null,
                phone_country:
                  trimmedPhone && !trimmedPhone.startsWith("+")
                    ? phoneCountry
                    : null,
                whatsapp_available: trimmedPhone ? whatsappAvailable : false,
                email: trimmedEmail || null,
                timezone: timezoneInput.trim() || null,
                preferred_channel: preferredChannel || null,
              };
              op.write("customers/private/write", payload, () => {
                setEditVerified(false);
                setPhoneInput("");
                setEmailInput("");
                setStatusMessage(t("privateProfile.assistedSaved"));
                refreshAll();
              });
            }}
          >
            <p className="text-xs text-secondary-foreground">
              {t("privateProfile.assistedEditHint")}
            </p>
            {summary.exists &&
              (summary.has_phone || summary.has_email) &&
              !summary.revalidation_required && (
                <Button
                  type="button"
                  onClick={() => {
                    const fields: ("phone" | "email")[] = [];
                    if (summary.has_phone) fields.push("phone");
                    if (summary.has_email) fields.push("email");
                    revealFields(fields, true);
                  }}
                >
                  {t("privateProfile.loadCurrentContact")}
                </Button>
              )}
            <label>
              {t("privateProfile.greetingName")}
              <Input
                maxLength={64}
                value={greetingName}
                onChange={(e) => setGreetingName(e.target.value)}
              />
            </label>
            <div className="grid gap-3 sm:grid-cols-2">
              <label>
                {t("privateProfile.givenName")}
                <Input
                  maxLength={64}
                  value={givenName}
                  onChange={(e) => setGivenName(e.target.value)}
                />
              </label>
              <label>
                {t("privateProfile.familyName")}
                <Input
                  maxLength={64}
                  value={familyName}
                  onChange={(e) => setFamilyName(e.target.value)}
                />
              </label>
            </div>
            <div className="grid gap-3 sm:grid-cols-3">
              <label>
                {t("privateProfile.phoneCountry")}
                <select
                  value={phoneCountry}
                  onChange={(e) => setPhoneCountry(e.target.value)}
                >
                  {COUNTRIES.map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="sm:col-span-2">
                {t("privateProfile.phone")}
                <Input
                  type="tel"
                  maxLength={32}
                  placeholder="+598 99 000 000"
                  value={phoneInput}
                  onChange={(e) => {
                    setPhoneInput(e.target.value);
                    if (!e.target.value.trim()) setWhatsappAvailable(false);
                  }}
                />
              </label>
            </div>
            <label className="flex items-start gap-2 font-normal">
              <input
                type="checkbox"
                disabled={!phoneInput.trim()}
                checked={whatsappAvailable}
                onChange={(e) => setWhatsappAvailable(e.target.checked)}
              />
              <span>{t("privateProfile.whatsappAvailable")}</span>
            </label>
            <label>
              {t("privateProfile.email")}
              <Input
                type="email"
                maxLength={254}
                value={emailInput}
                onChange={(e) => setEmailInput(e.target.value)}
              />
            </label>
            <div className="grid gap-3 sm:grid-cols-2">
              <label>
                {t("privateProfile.preferredChannel")}
                <select
                  value={preferredChannel}
                  onChange={(e) => setPreferredChannel(e.target.value)}
                >
                  <option value="">
                    {t("privateProfile.noPreferredChannel")}
                  </option>
                  {(
                    [
                      "portal",
                      "whatsapp",
                      "push",
                      "sms",
                      "email",
                      "in_person",
                    ] as const
                  ).map((ch) => (
                    <option key={ch} value={ch}>
                      {channelLabel(ch)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t("timezone")}
                <Input
                  maxLength={64}
                  value={timezoneInput}
                  onChange={(e) => setTimezoneInput(e.target.value)}
                />
              </label>
            </div>
            <label>
              {t("privateProfile.requestEvidence")}
              <select
                value={editEvidence}
                onChange={(e) =>
                  setEditEvidence(e.target.value as RequestEvidence)
                }
              >
                <option value="in_person_verified">
                  {t("privateProfile.evidence.in_person_verified")}
                </option>
                <option value="written_request">
                  {t("privateProfile.evidence.written_request")}
                </option>
                <option value="portal_support_ticket">
                  {t("privateProfile.evidence.portal_support_ticket")}
                </option>
              </select>
            </label>
            <label className="flex items-start gap-2 font-normal">
              <input
                type="checkbox"
                required
                checked={editVerified}
                onChange={(e) => setEditVerified(e.target.checked)}
              />
              <span>{t("privateProfile.titularVerifiedInPerson")}</span>
            </label>
            <Button type="submit" variant="select" disabled={!editVerified}>
              {t("save")}
            </Button>
          </form>
        </details>
      )}

      {/* Assisted photo management */}
      {session.private_photos && summary.active && (
        <details className="rounded-lg border p-3">
          <summary className="cursor-pointer font-semibold">
            {t("privateProfile.photoManage")}
          </summary>
          <div className="mt-3 grid gap-3">
            <p className="text-xs text-secondary-foreground">
              {t("privateProfile.photoPolicyNote")}
            </p>
            <form className="grid gap-3" onSubmit={submitPhotoUpload}>
              <label>
                {t("privateProfile.selectPhotoFile")}
                <Input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(e) => handleFilePick(e.target.files?.[0] ?? null)}
                />
              </label>
              {previewDataUrl && (
                <div className="flex items-center gap-3">
                  <img
                    src={previewDataUrl}
                    alt={t("privateProfile.photoPreviewAlt")}
                    className="size-16 rounded-full border object-cover"
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => {
                      setSelectedFile(null);
                      setPreviewDataUrl(null);
                    }}
                  >
                    {t("cancel")}
                  </Button>
                </div>
              )}
              <label>
                {t("privateProfile.requestEvidence")}
                <select
                  value={photoEvidence}
                  onChange={(e) =>
                    setPhotoEvidence(e.target.value as RequestEvidence)
                  }
                >
                  <option value="in_person_verified">
                    {t("privateProfile.evidence.in_person_verified")}
                  </option>
                  <option value="written_request">
                    {t("privateProfile.evidence.written_request")}
                  </option>
                  <option value="portal_support_ticket">
                    {t("privateProfile.evidence.portal_support_ticket")}
                  </option>
                </select>
              </label>
              <label className="flex items-start gap-2 font-normal">
                <input
                  type="checkbox"
                  checked={photoVerified}
                  onChange={(e) => setPhotoVerified(e.target.checked)}
                />
                <span>{t("privateProfile.titularVerifiedInPerson")}</span>
              </label>
              <label className="flex items-start gap-2 font-normal">
                <input
                  type="checkbox"
                  checked={photoAuthorized}
                  onChange={(e) => setPhotoAuthorized(e.target.checked)}
                />
                <span>{t("privateProfile.photoAuthorizedConfirm")}</span>
              </label>
              <Button
                type="submit"
                variant="select"
                disabled={!selectedFile || !photoVerified || !photoAuthorized}
              >
                <Upload size={14} className="mr-1.5" />
                {summary.has_photo
                  ? t("privateProfile.replacePhoto")
                  : t("privateProfile.uploadPhoto")}
              </Button>
            </form>

            {summary.has_photo && (
              <div className="border-t pt-3">
                <Button
                  type="button"
                  onClick={async () => {
                    if (
                      !(await confirmAction(
                        t("privateProfile.deletePhotoConfirm"),
                      ))
                    )
                      return;
                    op.write(
                      "customers/private/write",
                      {
                        action: "photo_delete",
                        branch_id,
                        customer_id: customerId,
                        version: summary.photo_version,
                        purpose: "customer_request",
                        confirmed: true,
                      },
                      () => {
                        setStatusMessage(t("privateProfile.photoDeleted"));
                        refreshAll();
                      },
                    );
                  }}
                >
                  <Trash2 size={14} className="mr-1.5" />
                  {t("privateProfile.deletePhoto")}
                </Button>
              </div>
            )}
          </div>
        </details>
      )}

      {/* Restrictive opt-out & provider suppression controls */}
      <details className="rounded-lg border p-3">
        <summary className="cursor-pointer font-semibold">
          {t("privateProfile.optOutAndSuppression")}
        </summary>
        <div className="mt-3 grid gap-4">
          <form
            className="grid gap-2.5 border-b pb-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!optOutConfirmed) return;
              op.write(
                "customers/private/write",
                {
                  action: "contact_record_opt_out",
                  branch_id,
                  customer_id: customerId,
                  channel: optOutChannel,
                  request_evidence: optOutEvidence,
                  confirmed: true,
                },
                () => {
                  setOptOutConfirmed(false);
                  setStatusMessage(t("privateProfile.optOutRecorded"));
                  refreshAll();
                },
              );
            }}
          >
            <h5 className="text-sm font-semibold">
              {t("privateProfile.recordOptOut")}
            </h5>
            <label>
              {t("privateProfile.channel")}
              <select
                value={optOutChannel}
                onChange={(e) => setOptOutChannel(e.target.value)}
              >
                {["all", "portal", "whatsapp", "push", "sms", "email"].map(
                  (ch) => (
                    <option key={ch} value={ch}>
                      {channelLabel(ch)}
                    </option>
                  ),
                )}
              </select>
            </label>
            <label>
              {t("privateProfile.requestEvidence")}
              <select
                value={optOutEvidence}
                onChange={(e) =>
                  setOptOutEvidence(e.target.value as RequestEvidence)
                }
              >
                <option value="in_person_verified">
                  {t("privateProfile.evidence.in_person_verified")}
                </option>
                <option value="written_request">
                  {t("privateProfile.evidence.written_request")}
                </option>
                <option value="portal_support_ticket">
                  {t("privateProfile.evidence.portal_support_ticket")}
                </option>
              </select>
            </label>
            <label className="flex items-start gap-2 font-normal">
              <input
                type="checkbox"
                checked={optOutConfirmed}
                onChange={(e) => setOptOutConfirmed(e.target.checked)}
              />
              <span>{t("privateProfile.optOutConfirm")}</span>
            </label>
            <Button type="submit" disabled={!optOutConfirmed}>
              {t("privateProfile.recordOptOut")}
            </Button>
          </form>

          {(summary.has_phone || summary.has_email) && (
            <form
              className="grid gap-2.5"
              onSubmit={(e) => {
                e.preventDefault();
                if (!supConfirmed) return;
                op.write(
                  "customers/private/write",
                  {
                    action: "contact_record_provider_suppression",
                    branch_id,
                    customer_id: customerId,
                    destination_type: supDestType,
                    channel: supChannel,
                    source: supSource,
                    reason: supReason,
                    provider_ref: supRef.trim() || null,
                    confirmed: true,
                  },
                  () => {
                    setSupConfirmed(false);
                    setSupRef("");
                    setStatusMessage(t("privateProfile.suppressionRecorded"));
                    refreshAll();
                  },
                );
              }}
            >
              <h5 className="text-sm font-semibold">
                {t("privateProfile.recordProviderSuppression")}
              </h5>
              <div className="grid gap-2 sm:grid-cols-2">
                <label>
                  {t("privateProfile.destinationType")}
                  <select
                    value={supDestType}
                    onChange={(e) => {
                      const next = e.target.value as "phone" | "email";
                      setSupDestType(next);
                      setSupChannel(next === "email" ? "email" : "sms");
                      setSupReason(
                        next === "email" ? "email_unsubscribe" : "sms_stop",
                      );
                    }}
                  >
                    {summary.has_phone && (
                      <option value="phone">{t("privateProfile.phone")}</option>
                    )}
                    {summary.has_email && (
                      <option value="email">{t("privateProfile.email")}</option>
                    )}
                  </select>
                </label>
                <label>
                  {t("privateProfile.channel")}
                  <select
                    value={supChannel}
                    onChange={(e) => {
                      const next = e.target.value;
                      setSupChannel(next);
                      if (next === "whatsapp" && supReason === "sms_stop")
                        setSupReason("whatsapp_stop");
                      if (next === "sms" && supReason === "whatsapp_stop")
                        setSupReason("sms_stop");
                    }}
                  >
                    {supChannelOptions.map((ch) => (
                      <option key={ch} value={ch}>
                        {channelLabel(ch)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <label>
                  {t("privateProfile.suppressionSource")}
                  <select
                    value={supSource}
                    onChange={(e) => setSupSource(e.target.value)}
                  >
                    {[
                      "provider_opt_out",
                      "provider_hard_bounce",
                      "provider_complaint",
                    ].map((src) => (
                      <option key={src} value={src}>
                        {t("privateProfile.sources." + src)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  {t("flow.reason")}
                  <select
                    value={supReason}
                    onChange={(e) => setSupReason(e.target.value)}
                  >
                    {supReasonOptions.map((r) => (
                      <option key={r} value={r}>
                        {reasonLabel(r)}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label>
                {t("privateProfile.providerRefOptional")}
                <Input
                  maxLength={64}
                  pattern="[A-Za-z0-9_.:-]{0,64}"
                  value={supRef}
                  onChange={(e) => setSupRef(e.target.value)}
                />
              </label>
              <label className="flex items-start gap-2 font-normal">
                <input
                  type="checkbox"
                  checked={supConfirmed}
                  onChange={(e) => setSupConfirmed(e.target.checked)}
                />
                <span>{t("privateProfile.suppressionConfirm")}</span>
              </label>
              <Button type="submit" disabled={!supConfirmed}>
                {t("privateProfile.recordProviderSuppression")}
              </Button>
            </form>
          )}
        </div>
      </details>

      {/* Rights export, clear private profile, and sanitized audit history */}
      <details className="rounded-lg border p-3">
        <summary className="cursor-pointer font-semibold">
          {t("privateProfile.rightsAndHistory")}
        </summary>
        <div className="mt-3 grid gap-3">
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={exportPrivateRights}>
              {t("privateProfile.exportRights")}
            </Button>
            <Button type="button" onClick={() => void loadHistory("history")}>
              {t("privateProfile.profileHistory")}
            </Button>
            <Button
              type="button"
              onClick={() => void loadHistory("contact_history")}
            >
              {t("privateProfile.contactHistory")}
            </Button>
            {session.private_photos && (
              <Button
                type="button"
                onClick={() => void loadHistory("photo_history")}
              >
                {t("privateProfile.photoHistory")}
              </Button>
            )}
          </div>

          {historyBusy && <p role="status">{t("loading")}</p>}
          <ErrorNotice error={historyError} />
          {historyTab && historyData && (
            <div className="max-h-56 overflow-y-auto rounded border p-2 text-xs">
              {historyTab === "contact_history" ? (
                <div className="grid gap-2">
                  {(
                    (historyData as ContactHistoryResponse).consent_events ?? []
                  ).map((ev) => (
                    <p key={"c" + ev.seq}>
                      {time(ev.ts)} · {ev.action} · {channelLabel(ev.channel)} ·{" "}
                      {ev.purpose} · {ev.actor_kind}
                    </p>
                  ))}
                  {(
                    (historyData as ContactHistoryResponse).contact_events ?? []
                  ).map((ev) => (
                    <p key={"e" + ev.seq}>
                      {time(ev.ts)} · {ev.action}
                      {ev.channel ? " · " + channelLabel(ev.channel) : ""}
                      {ev.reason ? " · " + reasonLabel(ev.reason) : ""}
                    </p>
                  ))}
                  {!(
                    (historyData as ContactHistoryResponse).consent_events
                      ?.length ||
                    (historyData as ContactHistoryResponse).contact_events
                      ?.length
                  ) && <p>{t("empty")}</p>}
                </div>
              ) : (
                <div className="grid gap-1.5">
                  {(historyData as (ProfileEvent | PhotoEvent)[]).length ===
                  0 ? (
                    <p>{t("empty")}</p>
                  ) : (
                    (historyData as (ProfileEvent | PhotoEvent)[]).map((ev) => (
                      <p key={ev.seq}>
                        {time(ev.ts)} · {ev.action} · {ev.actor_kind} ·{" "}
                        {ev.purpose}
                        {ev.evidence_ref ? " · " + ev.evidence_ref : ""}
                      </p>
                    ))
                  )}
                </div>
              )}
            </div>
          )}

          {summary.exists && (
            <form
              className="grid gap-2 border-t pt-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!clearConfirmed) return;
                op.write(
                  "customers/private/write",
                  {
                    action: "clear",
                    branch_id,
                    customer_id: customerId,
                    version: summary.version,
                    purpose: clearPurpose,
                    confirmed: true,
                  },
                  () => {
                    setClearConfirmed(false);
                    setStatusMessage(t("privateProfile.clearedNotice"));
                    refreshAll();
                  },
                );
              }}
            >
              <h5 className="text-sm font-semibold">
                {t("privateProfile.clearProfile")}
              </h5>
              <p className="text-xs text-secondary-foreground">
                {t("privateProfile.clearHelp")}
              </p>
              <label>
                {t("flow.reason")}
                <select
                  value={clearPurpose}
                  onChange={(e) =>
                    setClearPurpose(
                      e.target.value as "customer_request" | "closure",
                    )
                  }
                >
                  <option value="customer_request">
                    {t("privateProfile.purposes.customer_request")}
                  </option>
                  <option value="closure">
                    {t("privateProfile.purposes.closure")}
                  </option>
                </select>
              </label>
              <label className="flex items-start gap-2 font-normal">
                <input
                  type="checkbox"
                  checked={clearConfirmed}
                  onChange={(e) => setClearConfirmed(e.target.checked)}
                />
                <span>{t("privateProfile.clearConfirm")}</span>
              </label>
              <Button type="submit" disabled={!clearConfirmed}>
                {t("privateProfile.clearProfile")}
              </Button>
            </form>
          )}
        </div>
      </details>
    </fieldset>
  );
}
