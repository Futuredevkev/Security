import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { api, code, useRead, type Session } from "./api";

export type Scope = {
  session: Session;
  branch_id: string;
  register_id?: string;
};
export type Command = { action: string; [name: string]: unknown };
type Receipt = {
  id: string;
  code?: string;
  held?: boolean;
  points?: number;
  difference?: number;
};

export function useSaleRead<T>(
  { session, ...scope }: Scope,
  body: Command,
  revision?: number,
  interval = 0,
) {
  return useRead<T>("sales/read", interval, {
    body: JSON.stringify({ ...scope, ...body }),
    csrf: session.csrf,
    revision,
  });
}
export function useMoney(session: Session) {
  const { i18n } = useTranslation();
  return (amount: number, currency = session.organization.currency) =>
    new Intl.NumberFormat(i18n.language, {
      style: "currency",
      currency,
    }).format(amount / 100);
}
export function cents(value: string) {
  if (!/^-?\d{1,11}([.,]\d{1,2})?$/.test(value))
    throw new Error("invalid_input");
  const [whole, fraction = ""] = value.replace("-", "").split(/[.,]/);
  return (
    (Number(whole) * 100 + Number(fraction.padEnd(2, "0"))) *
    (value.startsWith("-") ? -1 : 1)
  );
}

export function useOperation({ session, ...location }: Scope) {
  // Keep only an opaque command key on disk. Never persist form fields or credentials.
  const slot = [
    "sale",
    session.organization_id,
    session.id,
    location.branch_id,
    location.register_id,
  ].join(".");
  const [unknown, hold] = useState(() => localStorage.getItem(slot));
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const [result, done] = useState<Receipt>();
  const [revision, refresh] = useState(0);
  const pending = useRef<AbortController | null>(null);
  const attempt = useRef<Command | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (result) {
      const timer = window.setTimeout(
        () => done(undefined),
        result.code ? 120000 : 30000,
      );
      return () => clearTimeout(timer);
    }
  }, [result]);
  function clear() {
    if (localStorage.getItem(slot) === unknown) localStorage.removeItem(slot);
    hold(null);
    attempt.current = null;
    fail("");
    refresh((n) => n + 1);
  }
  async function send(body: Command | null) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    fail("");
    done(undefined);
    const key = unknown ?? crypto.randomUUID();
    try {
      if (body) {
        if (unknown && body !== attempt.current) return;
        const saved = localStorage.getItem(slot);
        if (saved && saved !== key) {
          hold(saved);
          attempt.current = null;
          return;
        }
        localStorage.setItem(slot, key);
        attempt.current = body;
      }
      const data = await api<Receipt>(body ? "sales/write" : "sales/read", {
        method: "POST",
        body: JSON.stringify({
          ...location,
          ...(body ?? { action: "status", key }),
        }),
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf,
          ...(body ? { "Idempotency-Key": key } : {}),
        },
      });
      if (controller.signal.aborted) return;
      if (localStorage.getItem(slot) === key) localStorage.removeItem(slot);
      hold(null);
      attempt.current = null;
      done(data);
      refresh((n) => n + 1);
    } catch (e) {
      if (controller.signal.aborted) return;
      const reason = code(e);
      if (
        !body ||
        unknown ||
        reason === "unavailable" ||
        e instanceof SyntaxError
      )
        hold(key);
      else if (localStorage.getItem(slot) === key)
        localStorage.removeItem(slot);
      fail(reason);
    } finally {
      pending.current = null;
      setBusy(false);
    }
  }
  return {
    busy,
    error,
    fail,
    result,
    revision,
    unknown,
    clear,
    send,
    retry: attempt.current,
    dismiss: () => done(undefined),
  };
}
export type Desk = Scope & { op: ReturnType<typeof useOperation> };
export function scopeOf({ session, branch_id, register_id }: Desk): Scope {
  return { session, branch_id, register_id };
}
