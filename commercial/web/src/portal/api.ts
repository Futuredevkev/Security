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
export type View = {
  campaigns?: import("./Challenges").Challenge[];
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
  };
  program: Program | null;
  account: Account | null;
};
export type Payload = Record<string, unknown>;
export type Send = (body: Payload) => void;
export async function request<T>(
  route: string,
  body?: Payload,
  csrf?: string,
): Promise<T> {
  const result = await fetch("/api/v1/" + route, {
    method: body ? "POST" : "GET",
    headers: {
      "Content-Type": "application/json",
      ...(csrf ? { "X-CSRF-Token": csrf } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
    signal: AbortSignal.timeout(12000),
  });
  const data = await result.json();
  if (!result.ok)
    throw new Error(
      data.detail === "unauthenticated" || result.status === 403
        ? "expired"
        : result.status === 401 || result.status === 422
          ? "invalid"
          : result.status === 409
            ? "stale"
            : result.status === 429
              ? "limited"
              : "error",
    );
  return data;
}
