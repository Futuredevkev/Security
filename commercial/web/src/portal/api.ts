export type Program = {
  name: string;
  version: number;
  currency: string;
  timezone: string;
  unit: number;
  points: number;
  visit_points: number;
  expiry_days: number;
  tiers: {
    name: string;
    min_spend: number;
    multiplier: number;
    days: number;
  }[];
};
export type Reward = {
  id: string;
  name: string;
  cost: number;
  kind: string;
  days: number;
  eligible: boolean;
};
export type Coupon = { id: string; name: string; expires: number };
export type Account = {
  available: number;
  held: boolean;
  pending: number;
  debt: number;
  tier: string | null;
  version: number;
  segmentation: boolean;
  birthday_month: number | null;
  next_expiry: { expires: number; points: number } | null;
  next_tier: { name: string; remaining: number; days: number } | null;
  rewards: Reward[];
  coupons: Coupon[];
  movements: { seq: number; ts: number; kind: string; points: number }[];
  next: number | null;
  purchases: {
    items: {
      id: string;
      ts: number;
      currency: string;
      amount: number;
      refunded: number;
    }[];
    next: string | null;
  };
  registers: { items: { id: string; name: string }[]; next: string | null };
};

export type ContactChannel = "portal" | "email" | "sms" | "whatsapp" | "push";
export type ContactPurpose =
  "award_available" | "award_reminder" | "final_rank_no_prize" | "promotional";
export type DestinationType = "phone" | "email";

export type PendingChallenge = {
  challenge_id: string;
  channel: string;
  dispatch_state: string;
  expires_ts: number;
  attempts: number;
};

export type VerificationEntry = {
  present: boolean;
  destination_version: number;
  verified: boolean;
  method: string | null;
  verified_ts: number | null;
  revalidation_required: boolean;
  pending_challenge?: PendingChallenge | null;
};

export type ConsentEntry = {
  granted: boolean;
  explicit: boolean;
  notice_version: string | null;
  version: number;
  revalidation_required: boolean;
  source: string | null;
  updated_ts: number | null;
};

export type EligibilityEntry = {
  eligible: boolean;
  reason: string;
  external: boolean;
  destination_type: DestinationType | null;
  destination_version: number;
  consent_version: number;
};

export type SuppressionEntry = {
  id: string;
  channel: string;
  source: string;
  reason: string;
  provider_managed: boolean;
  created_ts: number;
};

export type PortalContactSummary = {
  notice_versions: Record<ContactPurpose, string>;
  verification: Record<DestinationType, VerificationEntry>;
  consents: Record<ContactPurpose, Record<ContactChannel, ConsentEntry>>;
  suppressions: Record<DestinationType, SuppressionEntry[]>;
  eligibility: Record<ContactPurpose, Record<ContactChannel, EligibilityEntry>>;
};

export type PortalPrivateProfile = {
  exists: boolean;
  profile_ref: string | null;
  version: number;
  language: string;
  greeting_name: string | null;
  given_name: string | null;
  family_name: string | null;
  phone: string | null;
  phone_local: string | null;
  phone_version: number;
  whatsapp_available: boolean;
  email: string | null;
  email_version: number;
  timezone: string | null;
  preferred_channel: string | null;
  revalidation_required: boolean;
  assisted_pending: boolean;
  updated_ts: number | null;
  has_photo: boolean;
  photo_id: string | null;
  photo_version: number;
  photo_content_type: string | null;
  photo_width: number | null;
  photo_height: number | null;
  photo_revalidation_required: boolean;
  photo_assisted_pending: boolean;
  photo_updated_ts: number | null;
  contact: PortalContactSummary;
};

export type PortalRewardNotice = {
  seq: number;
  id: string;
  campaign_id: string;
  campaign_name: string;
  award_id: string | null;
  purpose: "award_available" | "award_reminder" | "final_rank_no_prize";
  occurrence: number;
  reward_id: string | null;
  reward_name: string | null;
  status: string;
  award_state: string | null;
  expires_ts: number;
  receipt: string | null;
  has_proof: boolean;
  created_ts: number;
  read_ts: number | null;
};

export type PortalRewardNoticesResponse = {
  items: PortalRewardNotice[];
  unread_count: number;
  next: number | null;
};

export type PushSubscriptionItem = {
  id: string;
  device_label: string;
  created_ts: number;
  updated_ts: number;
  last_used_ts: number | null;
  current_session: boolean;
};

export type PortalPushConfigResponse = {
  enabled: boolean;
  configured: boolean;
  maturity: string;
  vapid_public_key: string | null;
  max_devices: number;
  subscriptions: PushSubscriptionItem[];
};

export type View = {
  as_of?: number;
  campaigns?: import("./Challenges").Challenge[];
  unread_reward_notices?: number;
  profile: {
    number: string;
    name: string;
    organization: string;
    branch: string;
    version: number;
    language: string;
    visits: boolean;
    count: number;
    last: number | null;
    timezone: string;
    expires: number;
    private_profiles?: boolean;
    private_photos?: boolean;
    push_enabled?: boolean;
  };
  program: Program | null;
  account: Account | null;
};
export type Payload = Record<string, unknown>;
export type Send = (body: Payload) => void;

export class PortalError extends Error {
  readonly detail: string;
  readonly status: number;

  constructor(bucket: string, detail: string, status: number) {
    super(bucket);
    this.detail = detail;
    this.status = status;
  }
}

export function errorDetail(err: unknown): string {
  if (err instanceof PortalError) return err.detail;
  if (err instanceof Error) return err.message;
  return "error";
}

function toPortalError(status: number, detail: string): PortalError {
  const bucket =
    detail === "unauthenticated" || status === 403
      ? "expired"
      : status === 401 || status === 422
        ? "invalid"
        : status === 409
          ? "stale"
          : status === 429
            ? "limited"
            : "error";
  return new PortalError(bucket, detail || bucket, status);
}

export async function request<T>(
  route: string,
  body?: Payload,
  csrf?: string,
  signal?: AbortSignal,
): Promise<T> {
  const timeout = AbortSignal.timeout(12000);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  const result = await fetch("/api/v1/" + route, {
    method: body ? "POST" : "GET",
    headers: {
      "Content-Type": "application/json",
      ...(csrf ? { "X-CSRF-Token": csrf } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    signal: combined,
  });
  const data = (await result.json().catch(() => ({}))) as { detail?: string };
  if (!result.ok) {
    throw toPortalError(result.status, data.detail ?? "");
  }
  return data as T;
}

export async function uploadPortalPhoto(
  uploadToken: string,
  file: File,
  csrf: string,
  signal?: AbortSignal,
): Promise<Record<string, unknown>> {
  const timeout = AbortSignal.timeout(20000);
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
  const result = await fetch("/api/v1/account/photo", {
    method: "PUT",
    headers: {
      "Content-Type": file.type,
      "X-CSRF-Token": csrf,
      "X-Photo-Upload-Token": uploadToken,
    },
    body: file,
    cache: "no-store",
    signal: combined,
  });
  const data = (await result.json().catch(() => ({}))) as { detail?: string };
  if (!result.ok) {
    throw toPortalError(result.status, data.detail ?? "");
  }
  return data as Record<string, unknown>;
}
