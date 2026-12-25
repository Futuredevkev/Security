import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import type { Payload } from "./api";

export function Check({
  name,
  title,
  required = false,
  active = false,
}: {
  name: string;
  title: string;
  required?: boolean;
  active?: boolean;
}) {
  return (
    <label className="flex items-start gap-3">
      <input
        className="mt-0.5 size-4 shrink-0 accent-selected"
        type="checkbox"
        name={name}
        required={required}
        defaultChecked={active}
      />
      {title}
    </label>
  );
}

export function Password({ newAccount = false }: { newAccount?: boolean }) {
  const { t } = useTranslation();
  return (
    <>
      <label>
        {t("password")}
        <Input
          type="password"
          name="password"
          required
          minLength={12}
          maxLength={128}
          autoComplete={newAccount ? "new-password" : "current-password"}
        />
      </label>
      {newAccount && (
        <label>
          {t("repeat")}
          <Input
            type="password"
            name="repeat"
            required
            minLength={12}
            maxLength={128}
            autoComplete="new-password"
          />
          <span className="text-xs">{t("passwordHelp")}</span>
        </label>
      )}
    </>
  );
}

export function SignIn({
  submit,
}: {
  submit: (route: string, body: Payload) => void;
}) {
  const { t, i18n } = useTranslation();
  const [mode, setMode] = useState("login");
  const [number] = useState(() =>
    crypto.randomUUID().replaceAll("-", "").slice(-16).toUpperCase(),
  );
  const [mismatch, setMismatch] = useState(false);
  const fresh = mode === "register",
    login = mode === "login";
  return (
    <section className="panel mx-auto max-w-md space-y-5">
      <h2 className="text-xl font-semibold">{t(mode)}</h2>
      {!login && <p>{t("help")}</p>}
      <form
        key={mode}
        className="grid gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const password = form.get("password");
          if (!login && form.get("repeat") !== password) {
            setMismatch(true);
            return;
          }
          setMismatch(false);
          submit(login ? "login" : "register", {
            number: form.get("number"),
            password,
            ...(!login
              ? { code: form.get("code"), consent: form.has("consent") }
              : {}),
            ...(fresh
              ? {
                  profile: { name: form.get("name"), language: i18n.language },
                  visits: form.has("visits"),
                }
              : {}),
          });
        }}
      >
        {!login && (
          <label>
            {t("code")}
            <Input
              name="code"
              type="password"
              required
              pattern="[a-fA-F0-9]{32}"
              maxLength={32}
              autoComplete="one-time-code"
            />
          </label>
        )}
        {fresh && (
          <label>
            {t("alias")}
            <Input name="name" required maxLength={96} autoComplete="off" />
          </label>
        )}
        <label>
          {t("number")}
          <Input
            name="number"
            required
            pattern="[a-fA-F0-9]{16}"
            maxLength={16}
            readOnly={!login}
            defaultValue={login ? "" : number}
            autoComplete="username"
            className="font-mono text-base"
          />
          {!login && <span className="text-xs">{t("numberHelp")}</span>}
        </label>
        <Password newAccount={!login} />
        {mismatch && <p role="alert">{t("codeError")}</p>}
        {!login && (
          <Check
            name="consent"
            title={t(fresh ? "notice" : "linkNotice")}
            required
          />
        )}
        {fresh && <Check name="visits" title={t("visits")} />}
        <Button variant="select">{t(mode)}</Button>
      </form>
      {login && (
        <p className="text-sm text-secondary-foreground">{t("recover")}</p>
      )}
      <div className="flex flex-wrap justify-center gap-2">
        {["login", "register", "activate"]
          .filter((option) => option !== mode)
          .map((option) => (
            <Button
              key={option}
              variant="secondary"
              onClick={() => {
                setMismatch(false);
                setMode(option);
              }}
            >
              {t(option)}
            </Button>
          ))}
      </div>
    </section>
  );
}
