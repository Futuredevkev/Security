import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  Camera,
  CheckCircle2,
  Download,
  ShieldCheck,
  Trash2,
  UserRound,
} from "lucide-react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  errorDetail,
  PortalError,
  type PortalPrivateProfile,
  request,
  uploadPortalPhoto,
  type View,
} from "./api";

const MAX_UPLOAD_BYTES = 2 * 1024 * 1024;
const ALLOWED_PHOTO_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);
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
const COMMON_TIMEZONES = [
  "America/Montevideo",
  "America/Argentina/Buenos_Aires",
  "America/Sao_Paulo",
  "America/Santiago",
  "America/Asuncion",
  "America/Bogota",
  "America/Mexico_City",
  "America/New_York",
  "Europe/Madrid",
  "UTC",
];
const PREFERRED_CHANNELS = [
  "portal",
  "whatsapp",
  "push",
  "sms",
  "email",
  "in_person",
] as const;

export function MyData({
  view,
  csrf,
  date,
  onSessionExpired,
  onGoToNotices,
}: {
  view: View;
  csrf: string;
  date: (ts: number) => string;
  onSessionExpired: () => void;
  onGoToNotices: () => void;
}) {
  const { t } = useTranslation();
  const [profile, setProfile] = useState<PortalPrivateProfile | null>(null);
  const [loading, setLoading] = useState(
    Boolean(view.profile.private_profiles),
  );
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [errorCode, setErrorCode] = useState("");
  const [photoError, setPhotoError] = useState(false);
  const [photoEpoch, setPhotoEpoch] = useState(0);

  // Profile form state (in-memory only; wiped on unmount)
  const [greetingName, setGreetingName] = useState("");
  const [givenName, setGivenName] = useState("");
  const [familyName, setFamilyName] = useState("");
  const [phoneInput, setPhoneInput] = useState("");
  const [phoneCountry, setPhoneCountry] = useState("UY");
  const [whatsappAvailable, setWhatsappAvailable] = useState(false);
  const [emailInput, setEmailInput] = useState("");
  const [timezoneInput, setTimezoneInput] = useState(view.profile.timezone);
  const [preferredChannel, setPreferredChannel] = useState("");
  const [profilePassword, setProfilePassword] = useState("");

  // Assisted / restore confirmation state
  const [confirmPassword, setConfirmPassword] = useState("");
  const [confirmChecked, setConfirmChecked] = useState(false);

  // Voluntary photo state (CSP-safe data: preview, never blob:)
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [previewDataUrl, setPreviewDataUrl] = useState<string | null>(null);
  const [photoUploadConfirmed, setPhotoUploadConfirmed] = useState(false);
  const [photoUploadPassword, setPhotoUploadPassword] = useState("");
  const [photoDeleteConfirmed, setPhotoDeleteConfirmed] = useState(false);
  const [photoDeletePassword, setPhotoDeletePassword] = useState("");
  const [photoConfirmChecked, setPhotoConfirmChecked] = useState(false);
  const [photoConfirmPassword, setPhotoConfirmPassword] = useState("");
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Rights section state
  const [exportPassword, setExportPassword] = useState("");
  const [clearConfirmed, setClearConfirmed] = useState(false);
  const [clearPassword, setClearPassword] = useState("");

  const activeAbort = useRef<AbortController | null>(null);

  const errorText = (code: string) =>
    t("portalErrors." + code, { defaultValue: t("error") });

  const hydrate = useCallback(
    (data: PortalPrivateProfile) => {
      setProfile(data);
      setPhotoError(false);
      setGreetingName(data.greeting_name ?? "");
      setGivenName(data.given_name ?? "");
      setFamilyName(data.family_name ?? "");
      setPhoneInput(data.phone ?? "");
      setWhatsappAvailable(Boolean(data.whatsapp_available && data.phone));
      setEmailInput(data.email ?? "");
      setTimezoneInput(data.timezone ?? view.profile.timezone);
      setPreferredChannel(data.preferred_channel ?? "");
    },
    [view.profile.timezone],
  );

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
      const data = await request<PortalPrivateProfile>(
        "account",
        { action: "private_view" },
        csrf,
        controller.signal,
      );
      if (!controller.signal.aborted) {
        hydrate(data);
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
  }, [csrf, hydrate, onSessionExpired, view.profile.private_profiles]);

  useEffect(() => {
    void load();
    return () => {
      activeAbort.current?.abort();
      setProfile(null);
      setPreviewDataUrl(null);
      setSelectedFile(null);
      setProfilePassword("");
      setPhotoUploadPassword("");
      setPhotoDeletePassword("");
      setExportPassword("");
      setClearPassword("");
    };
  }, [load]);

  if (!view.profile.private_profiles) {
    return (
      <section className="panel grid gap-3">
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <ShieldCheck size={20} />
          {t("myData.title")}
        </h2>
        <p className="text-sm text-secondary-foreground">
          {t("myData.disabledNote")}
        </p>
        <p className="text-sm">
          {t("alias")}: <strong>{view.profile.name}</strong>
        </p>
      </section>
    );
  }

  function handleFileChange(file: File | null) {
    setErrorCode("");
    setStatus("");
    setSelectedFile(null);
    setPreviewDataUrl(null);
    if (!file) return;
    if (!ALLOWED_PHOTO_TYPES.has(file.type)) {
      setErrorCode("invalid_image");
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      setErrorCode("photo_too_large");
      return;
    }
    setSelectedFile(file);
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") setPreviewDataUrl(reader.result);
    };
    reader.readAsDataURL(file);
  }

  async function saveProfile(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      const cleanedPhone = phoneInput.trim();
      const cleanedEmail = emailInput.trim();
      const body: Record<string, unknown> = {
        action: "private_update",
        password: profilePassword,
        version: profile.version,
        greeting_name: greetingName.trim() || null,
        given_name: givenName.trim() || null,
        family_name: familyName.trim() || null,
        phone: cleanedPhone || null,
        phone_country:
          cleanedPhone && !cleanedPhone.startsWith("+") ? phoneCountry : null,
        whatsapp_available: cleanedPhone ? whatsappAvailable : false,
        email: cleanedEmail || null,
        timezone: timezoneInput.trim() || null,
        preferred_channel: preferredChannel || null,
      };
      await request("account", body, csrf);
      setProfilePassword("");
      setStatus(t("myData.profileSaved"));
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

  async function confirmAssistedProfile(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || !confirmChecked || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "private_confirm",
          password: confirmPassword,
          version: profile.version,
          confirmed: true,
        },
        csrf,
      );
      setConfirmPassword("");
      setConfirmChecked(false);
      setStatus(t("myData.profileConfirmed"));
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

  async function uploadPhoto(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || !selectedFile || !photoUploadConfirmed || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      const grant = await request<{ upload_token: string }>(
        "account",
        {
          action: "private_photo_prepare",
          password: photoUploadPassword,
          version: profile.photo_version,
          confirmed: true,
        },
        csrf,
      );
      await uploadPortalPhoto(grant.upload_token, selectedFile, csrf);
      setSelectedFile(null);
      setPreviewDataUrl(null);
      setPhotoUploadConfirmed(false);
      setPhotoUploadPassword("");
      if (fileInputRef.current) fileInputRef.current.value = "";
      setPhotoEpoch((prev) => prev + 1);
      setStatus(t("myData.photoSaved"));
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

  async function confirmAssistedPhoto(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || !photoConfirmChecked || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "private_photo_confirm",
          password: photoConfirmPassword,
          version: profile.photo_version,
          confirmed: true,
        },
        csrf,
      );
      setPhotoConfirmChecked(false);
      setPhotoConfirmPassword("");
      setStatus(t("myData.photoConfirmed"));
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

  async function deletePhoto(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || !profile.has_photo || !photoDeleteConfirmed || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "private_photo_delete",
          password: photoDeletePassword,
          version: profile.photo_version,
          confirmed: true,
        },
        csrf,
      );
      setPhotoDeleteConfirmed(false);
      setPhotoDeletePassword("");
      setStatus(t("myData.photoDeleted"));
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

  async function exportMyData(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      const exported = await request<Record<string, unknown>>(
        "account",
        { action: "private_export", password: exportPassword },
        csrf,
      );
      setExportPassword("");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(
        new Blob([JSON.stringify(exported, null, 2)], {
          type: "application/json",
        }),
      );
      link.download = "my-private-data.json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      setStatus(t("myData.exported"));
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

  async function clearMyData(e: React.FormEvent) {
    e.preventDefault();
    if (!profile || !profile.exists || !clearConfirmed || busy) return;
    setBusy(true);
    setErrorCode("");
    setStatus("");
    try {
      await request(
        "account",
        {
          action: "private_clear",
          password: clearPassword,
          version: profile.version,
          confirmed: true,
        },
        csrf,
      );
      setClearConfirmed(false);
      setClearPassword("");
      setStatus(t("myData.cleared"));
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

  const timezones = COMMON_TIMEZONES.includes(timezoneInput)
    ? COMMON_TIMEZONES
    : [timezoneInput, ...COMMON_TIMEZONES].filter(Boolean);

  return (
    <fieldset
      disabled={busy}
      aria-busy={busy || loading}
      className="grid min-w-0 gap-4"
    >
      <section className="panel grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <ShieldCheck size={20} />
            {t("myData.title")}
          </h2>
          <Button type="button" variant="secondary" onClick={onGoToNotices}>
            {t("nav.notices")}
          </Button>
        </div>
        <p className="text-sm text-secondary-foreground">{t("myData.intro")}</p>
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

      {profile &&
        (profile.assisted_pending || profile.revalidation_required) && (
          <section className="panel grid gap-3 border-amber-500/50 bg-amber-500/10">
            <h3 className="font-semibold">
              {profile.revalidation_required
                ? t("myData.revalidationTitle")
                : t("myData.assistedTitle")}
            </h3>
            <p className="text-sm text-secondary-foreground">
              {profile.revalidation_required
                ? t("myData.revalidationHint")
                : t("myData.assistedHint")}
            </p>
            <form className="grid gap-3" onSubmit={confirmAssistedProfile}>
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 shrink-0 accent-selected"
                  checked={confirmChecked}
                  onChange={(e) => setConfirmChecked(e.target.checked)}
                  required
                />
                {t("myData.confirmCheck")}
              </label>
              <label>
                {t("myData.reauthPassword")}
                <Input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                  minLength={12}
                  maxLength={128}
                  autoComplete="current-password"
                />
              </label>
              <div>
                <Button
                  type="submit"
                  variant="select"
                  disabled={!confirmChecked || confirmPassword.length < 12}
                >
                  <CheckCircle2 size={16} className="mr-1.5" />
                  {t("myData.confirmButton")}
                </Button>
              </div>
            </form>
          </section>
        )}

      {profile && view.profile.private_photos && (
        <section className="panel grid gap-4">
          <h3 className="flex items-center gap-2 font-semibold">
            <Camera size={18} />
            {t("myData.photoTitle")}
          </h3>
          <p className="text-xs text-secondary-foreground">
            {t("myData.photoVoluntaryNote")}
          </p>
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex size-24 items-center justify-center overflow-hidden rounded-full border bg-muted">
              {previewDataUrl ? (
                <img
                  src={previewDataUrl}
                  alt={t("myData.photoPreviewAlt")}
                  className="size-full object-cover"
                />
              ) : profile.has_photo &&
                profile.photo_id &&
                !profile.photo_revalidation_required &&
                !photoError ? (
                <img
                  key={`${profile.photo_id}-${photoEpoch}`}
                  src={`/api/v1/account/photo/${profile.photo_id}`}
                  alt={t("myData.photoAlt")}
                  referrerPolicy="no-referrer"
                  onError={() => setPhotoError(true)}
                  className="size-full object-cover"
                />
              ) : (
                <UserRound
                  size={40}
                  aria-label={t("myData.avatarAlt")}
                  className="text-secondary-foreground"
                />
              )}
            </div>
            <div className="grid gap-1 text-sm">
              <strong>
                {profile.has_photo
                  ? t("myData.photoPresent")
                  : t("myData.noPhoto")}
              </strong>
              {profile.photo_updated_ts && (
                <span className="text-xs text-secondary-foreground">
                  {t("myData.updatedAt")} {date(profile.photo_updated_ts)}
                </span>
              )}
              {profile.photo_assisted_pending && (
                <span className="text-xs text-amber-600 dark:text-amber-400">
                  {t("myData.photoAssistedPending")}
                </span>
              )}
              {profile.photo_revalidation_required && (
                <span className="text-xs text-amber-600 dark:text-amber-400">
                  {t("myData.photoRevalidationPending")}
                </span>
              )}
            </div>
          </div>

          {(profile.photo_assisted_pending ||
            profile.photo_revalidation_required) && (
            <form
              className="grid gap-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3"
              onSubmit={confirmAssistedPhoto}
            >
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 shrink-0 accent-selected"
                  checked={photoConfirmChecked}
                  onChange={(e) => setPhotoConfirmChecked(e.target.checked)}
                  required
                />
                {t("myData.photoConfirmCheck")}
              </label>
              <label>
                {t("myData.reauthPassword")}
                <Input
                  type="password"
                  value={photoConfirmPassword}
                  onChange={(e) => setPhotoConfirmPassword(e.target.value)}
                  required
                  minLength={12}
                  maxLength={128}
                  autoComplete="current-password"
                />
              </label>
              <div>
                <Button
                  type="submit"
                  variant="select"
                  disabled={
                    !photoConfirmChecked || photoConfirmPassword.length < 12
                  }
                >
                  {t("myData.photoConfirmButton")}
                </Button>
              </div>
            </form>
          )}

          <form className="grid gap-3 border-t pt-3" onSubmit={uploadPhoto}>
            <label>
              {t("myData.photoFileLabel")}
              <Input
                ref={fileInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp"
                onChange={(e) => handleFileChange(e.target.files?.[0] ?? null)}
              />
            </label>
            {selectedFile && (
              <>
                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4 shrink-0 accent-selected"
                    checked={photoUploadConfirmed}
                    onChange={(e) => setPhotoUploadConfirmed(e.target.checked)}
                    required
                  />
                  {t("myData.photoUploadConsent")}
                </label>
                <label>
                  {t("myData.reauthPassword")}
                  <Input
                    type="password"
                    value={photoUploadPassword}
                    onChange={(e) => setPhotoUploadPassword(e.target.value)}
                    required
                    minLength={12}
                    maxLength={128}
                    autoComplete="current-password"
                  />
                </label>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="submit"
                    variant="select"
                    disabled={
                      !photoUploadConfirmed || photoUploadPassword.length < 12
                    }
                  >
                    {profile.has_photo
                      ? t("myData.replacePhoto")
                      : t("myData.uploadPhoto")}
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      setSelectedFile(null);
                      setPreviewDataUrl(null);
                      setPhotoUploadConfirmed(false);
                      setPhotoUploadPassword("");
                      if (fileInputRef.current) fileInputRef.current.value = "";
                    }}
                  >
                    {t("back")}
                  </Button>
                </div>
              </>
            )}
          </form>

          {profile.has_photo && (
            <details className="border-t pt-3">
              <summary className="cursor-pointer text-sm font-medium">
                {t("myData.deletePhotoSummary")}
              </summary>
              <form className="mt-3 grid gap-3" onSubmit={deletePhoto}>
                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4 shrink-0 accent-selected"
                    checked={photoDeleteConfirmed}
                    onChange={(e) => setPhotoDeleteConfirmed(e.target.checked)}
                    required
                  />
                  {t("myData.deletePhotoConfirm")}
                </label>
                <label>
                  {t("myData.reauthPassword")}
                  <Input
                    type="password"
                    value={photoDeletePassword}
                    onChange={(e) => setPhotoDeletePassword(e.target.value)}
                    required
                    minLength={12}
                    maxLength={128}
                    autoComplete="current-password"
                  />
                </label>
                <div>
                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={
                      !photoDeleteConfirmed || photoDeletePassword.length < 12
                    }
                  >
                    <Trash2 size={16} className="mr-1.5" />
                    {t("myData.deletePhotoButton")}
                  </Button>
                </div>
              </form>
            </details>
          )}
        </section>
      )}

      {profile && (
        <section className="panel grid gap-4">
          <h3 className="font-semibold">{t("myData.contactTitle")}</h3>
          <p className="text-xs text-secondary-foreground">
            {t("myData.changeDestinationHint")}
          </p>
          <form className="grid gap-3 sm:grid-cols-2" onSubmit={saveProfile}>
            <label>
              {t("myData.greetingName")}
              <Input
                value={greetingName}
                maxLength={64}
                onChange={(e) => setGreetingName(e.target.value)}
                autoComplete="nickname"
              />
            </label>
            <label>
              {t("myData.preferredChannel")}
              <select
                value={preferredChannel}
                onChange={(e) => setPreferredChannel(e.target.value)}
              >
                <option value="">{t("myData.noPreferredChannel")}</option>
                {PREFERRED_CHANNELS.map((ch) => (
                  <option key={ch} value={ch}>
                    {t("noticePrefs.channels." + ch)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("myData.givenName")}
              <Input
                value={givenName}
                maxLength={64}
                onChange={(e) => setGivenName(e.target.value)}
                autoComplete="given-name"
              />
            </label>
            <label>
              {t("myData.familyName")}
              <Input
                value={familyName}
                maxLength={64}
                onChange={(e) => setFamilyName(e.target.value)}
                autoComplete="family-name"
              />
            </label>
            <label>
              {t("myData.phoneCountry")}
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
            <label>
              {t("myData.phone")}
              <Input
                type="tel"
                value={phoneInput}
                maxLength={32}
                placeholder="+598 99 123 456"
                onChange={(e) => {
                  setPhoneInput(e.target.value);
                  if (!e.target.value.trim()) setWhatsappAvailable(false);
                }}
                autoComplete="tel"
              />
            </label>
            <label className="flex items-start gap-2 text-sm sm:col-span-2">
              <input
                type="checkbox"
                className="mt-0.5 size-4 shrink-0 accent-selected"
                disabled={!phoneInput.trim()}
                checked={Boolean(phoneInput.trim() && whatsappAvailable)}
                onChange={(e) => setWhatsappAvailable(e.target.checked)}
              />
              {t("myData.whatsappAvailable")}
            </label>
            <label>
              {t("myData.email")}
              <Input
                type="email"
                value={emailInput}
                maxLength={254}
                onChange={(e) => setEmailInput(e.target.value)}
                autoComplete="email"
              />
            </label>
            <label>
              {t("myData.timezone")}
              <select
                value={timezoneInput}
                onChange={(e) => setTimezoneInput(e.target.value)}
              >
                {timezones.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </label>
            <label className="sm:col-span-2">
              {t("myData.reauthPassword")}
              <Input
                type="password"
                value={profilePassword}
                onChange={(e) => setProfilePassword(e.target.value)}
                required
                minLength={12}
                maxLength={128}
                autoComplete="current-password"
              />
            </label>
            <div className="sm:col-span-2">
              <Button
                type="submit"
                variant="select"
                disabled={profilePassword.length < 12}
              >
                {t("myData.saveProfile")}
              </Button>
            </div>
          </form>
        </section>
      )}

      {profile && (
        <section className="panel grid gap-4">
          <h3 className="font-semibold">{t("myData.rightsTitle")}</h3>
          <p className="text-xs text-secondary-foreground">
            {t("myData.rightsHint")}
          </p>
          <details>
            <summary className="cursor-pointer text-sm font-medium">
              {t("myData.exportSummary")}
            </summary>
            <form className="mt-3 grid gap-3" onSubmit={exportMyData}>
              <label>
                {t("myData.reauthPassword")}
                <Input
                  type="password"
                  value={exportPassword}
                  onChange={(e) => setExportPassword(e.target.value)}
                  required
                  minLength={12}
                  maxLength={128}
                  autoComplete="current-password"
                />
              </label>
              <div>
                <Button
                  type="submit"
                  variant="secondary"
                  disabled={exportPassword.length < 12}
                >
                  <Download size={16} className="mr-1.5" />
                  {t("myData.exportButton")}
                </Button>
              </div>
            </form>
          </details>

          {profile.exists && (
            <details className="border-t pt-3">
              <summary className="cursor-pointer text-sm font-medium">
                {t("myData.clearSummary")}
              </summary>
              <form className="mt-3 grid gap-3" onSubmit={clearMyData}>
                <p className="text-xs text-secondary-foreground">
                  {t("myData.clearHint")}
                </p>
                <label className="flex items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5 size-4 shrink-0 accent-selected"
                    checked={clearConfirmed}
                    onChange={(e) => setClearConfirmed(e.target.checked)}
                    required
                  />
                  {t("myData.clearConfirm")}
                </label>
                <label>
                  {t("myData.reauthPassword")}
                  <Input
                    type="password"
                    value={clearPassword}
                    onChange={(e) => setClearPassword(e.target.value)}
                    required
                    minLength={12}
                    maxLength={128}
                    autoComplete="current-password"
                  />
                </label>
                <div>
                  <Button
                    type="submit"
                    variant="secondary"
                    disabled={!clearConfirmed || clearPassword.length < 12}
                  >
                    <Trash2 size={16} className="mr-1.5" />
                    {t("myData.clearButton")}
                  </Button>
                </div>
              </form>
            </details>
          )}
        </section>
      )}
    </fieldset>
  );
}
