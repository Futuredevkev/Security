import { useEffect, useRef, useState } from "react";

export type Role = "owner" | "admin" | "manager" | "cashier" | "seller";
export type Resource =
  "businesses" | "branches" | "installations" | "registers" | "users";
export interface Named {
  id: string;
  name: string;
  version: number;
  business_id?: string;
  business_name?: string;
  branch_name?: string;
  branch_id?: string;
}
export interface Organization extends Named {
  currency: string;
  timezone: string;
}
export interface User {
  id: string;
  username: string;
  role: Role;
  branch_id: string | null;
  active: boolean;
  branch_name?: string;
  version: number;
}
export interface Session extends Pick<
  User,
  "id" | "username" | "role" | "branch_id"
> {
  organization_id: string;
  organization: Organization;
  csrf: string;
  insights?: boolean;
  customers?: boolean;
  sales?: boolean;
  team?: boolean;
  branch_name?: string | null;
  /** Features that must keep using made-up data. */
  rehearsal?: string[];
  synthetic_assistance?: boolean;
  portal?: boolean;
  private_profiles?: boolean;
  private_photos?: boolean;
  reward_notices?: boolean;
  reward_dispatcher?: boolean;
}
export interface Audit {
  seq: number;
  actor_id: string | null;
  actor_name?: string;
  branch_name?: string;
  action: string;
  resource_id: string | null;
  ts: number;
  request_id: string;
  branch_id: string | null;
}
export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}
export interface BackupState {
  state: "ok" | "late" | "failed";
  last_success: number | null;
  error: string | null;
}
export interface Health {
  storage?: { free_mb: number; reserve_mb: number; database_mb: number };
  ready: boolean;
  backup: {
    configured: boolean;
    external?: boolean;
    commercial?: BackupState;
    video?: BackupState;
  };
  mqtt: {
    state: string;
    configured: boolean;
    enabled: boolean;
    installation_id?: string | null;
    [key: string]: string | boolean | number | null | undefined;
  };
}

export function code(error: unknown) {
  return error instanceof Error ? error.message : "unavailable";
}

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const signal = AbortSignal.timeout(15000);
  let response: Response;
  try {
    response = await fetch("/api/v1/" + path, {
      ...options,
      signal: options.signal
        ? AbortSignal.any([signal, options.signal])
        : signal,
      cache: "no-store",
      credentials: "same-origin",
      mode: "same-origin",
      referrerPolicy: "same-origin",
      redirect: "error",
    });
  } catch {
    throw new Error("unavailable");
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const reason = payload?.detail;
    const error =
      typeof reason === "string" && /^[a-z_0-9]+$/.test(reason)
        ? reason
        : "unavailable";
    if (response.status === 401 && path !== "login" && path !== "me")
      window.dispatchEvent(new Event("session-expired"));
    throw new Error(error);
  }
  if (response.status === 204) return undefined as T;
  try {
    return await response.json();
  } catch {
    // A lost response body can follow a durable commit.
    throw new Error("unavailable");
  }
}

export async function uploadBinary<T>(
  path: string,
  body: Blob | ArrayBuffer,
  contentType: string,
  headers: Record<string, string>,
  signal?: AbortSignal,
): Promise<T> {
  return api<T>(path, {
    method: "PUT",
    body,
    headers: { "Content-Type": contentType, ...headers },
    signal,
  });
}

export function useRead<T>(
  path: string,
  interval = 0,
  post?: { body: string; csrf: string; revision?: number },
) {
  const [revision, setRevision] = useState(0);
  const { body, csrf } = post ?? {};
  const key = JSON.stringify([path, revision, body, csrf, post?.revision]);
  const [state, setState] = useState<{
    key: string;
    data?: T;
    error?: string;
  }>();
  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    const read = () =>
      api<T>(path, {
        signal: controller.signal,
        ...(body && csrf
          ? {
              method: "POST",
              body,
              headers: {
                "Content-Type": "application/json",
                "X-CSRF-Token": csrf,
                ...(path === "sales/orders" ||
                path === "sales/campaigns" ||
                path === "team/incentives"
                  ? { "Idempotency-Key": crypto.randomUUID() }
                  : {}),
              },
            }
          : {}),
      })
        .then((data) => {
          if (!controller.signal.aborted) setState({ key, data });
        })
        .catch((error) => {
          if (!controller.signal.aborted) setState({ key, error: code(error) });
        })
        .finally(() => {
          if (interval && !controller.signal.aborted)
            timer = window.setTimeout(poll, interval);
        });
    function poll() {
      if (!document.hidden) void read();
      else timer = window.setTimeout(poll, interval);
    }
    void read();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [key, path, interval, body, csrf]);
  return {
    ...(state?.key === key ? state : {}),
    refresh: () => setRevision((n) => n + 1),
  };
}

// Preserve the operation key for an identical retry after a lost response.
// Only a digest is retained here, including for password changes.
export function useWrite(csrf?: string) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  const retry = useRef<{ digest: string; id: string } | null>(null);
  async function write<T>(
    path: string,
    body: object,
    onSuccess: (data: T) => void,
    method = "POST",
  ) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    try {
      const data = JSON.stringify(body);
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
      };
      if (csrf) {
        const digest = new Uint8Array(
          await crypto.subtle.digest(
            "SHA-256",
            new TextEncoder().encode(method + path + data),
          ),
        ).join(".");
        if (retry.current?.digest !== digest)
          retry.current = { digest, id: crypto.randomUUID() };
        headers["X-CSRF-Token"] = csrf;
        headers["Idempotency-Key"] = retry.current.id;
      }
      const result = await api<T>(path, {
        method,
        body: data,
        headers,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      retry.current = null;
      onSuccess(result);
    } catch (e) {
      setError(code(e));
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }
  return { write, busy, error };
}
