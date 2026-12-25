import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { useTranslation, initReactI18next } from "react-i18next";
import i18next from "i18next";
import { Contrast, Gift, SunMoon, RefreshCw, LogOut } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "@ui/button";
import "../index.css";
import { SignIn } from "./Auth";
import { Wallet, type Pages } from "./Wallet";
import { request, type Payload, type View } from "./api";
import { syncBrowserPushOnSession, unsubscribeBrowserPush } from "./push";
import en from "./en.json";
import es from "./es-UY.json";

void i18next.use(initReactI18next).init({
  resources: { en: { translation: en }, "es-UY": { translation: es } },
  lng: navigator.language.startsWith("es") ? "es-UY" : "en",
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});
type Identity = { csrf: string };
type Proof = { code: string; approval: boolean };

function App() {
  const { t, i18n } = useTranslation();
  const [identity, setIdentity] = useState<Identity>();
  const [view, setView] = useState<View>();
  const [pages, setPages] = useState<Pages>({});
  const proofTitle = useRef<HTMLHeadingElement>(null);
  const [proof, setProof] = useState<Proof>();
  const [busy, setBusy] = useState(true);
  const [message, setMessage] = useState("");
  const [dark, setDark] = useState(
    () => matchMedia("(prefers-color-scheme: dark)").matches,
  );
  const [contrast, setContrast] = useState(
    () => matchMedia("(prefers-contrast: more)").matches,
  );
  const lock = useRef(false);
  const [channel] = useState(() => new BroadcastChannel("customer-portal"));
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.classList.toggle("light", !dark);
    document.documentElement.classList.toggle("theme-high-contrast", contrast);
    document.documentElement.lang = i18n.language;
    document.title = t("title");
  }, [dark, contrast, i18n.language, t]);

  useEffect(() => {
    const reset = () => location.reload();
    const restore = (e: PageTransitionEvent) => {
      if (e.persisted) reset();
    };
    channel.onmessage = reset;
    window.addEventListener("pageshow", restore);
    let active = true;
    request<Identity>("session")
      .then(async (result) => {
        if (!active) return;
        setIdentity(result);
        const data = await request<View>(
          "account",
          { action: "view" },
          result.csrf,
        );
        if (active) {
          setView(data);
          void i18next.changeLanguage(data.profile.language);
          if (data.profile.private_profiles) {
            void syncBrowserPushOnSession(result.csrf);
          }
        }
      })
      .catch((err) => {
        if (active && err.message !== "expired") setMessage("error");
      })
      .finally(() => {
        if (active) setBusy(false);
      });
    return () => {
      active = false;
      channel.onmessage = null;
      window.removeEventListener("pageshow", restore);
    };
  }, [channel]);

  useEffect(() => {
    if (!identity) return;
    const check = async () => {
      if (document.hidden || lock.current) return;
      try {
        if ((await request<Identity>("session")).csrf !== identity.csrf)
          location.reload();
      } catch {
        location.reload();
      }
    };
    const id = setInterval(check, 60000);
    document.addEventListener("visibilitychange", check);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", check);
    };
  }, [identity]);

  useEffect(() => {
    if (!proof) return;
    proofTitle.current?.focus();
    const timer = setTimeout(() => {
      setProof(undefined);
      setMessage("expiredCode");
    }, 119000);
    return () => clearTimeout(timer);
  }, [proof]);

  async function submit(route: string, body: Payload, target: Pages = {}) {
    if (lock.current) return;
    setMessage("");
    setBusy(true);
    lock.current = true;
    try {
      let token = identity?.csrf;
      if (!token) {
        const signed = await request<Identity>(route, body);
        setIdentity(signed);
        channel.postMessage("changed");
        token = signed.csrf;
      } else if (body.action !== "view") {
        const result = await request<{ code?: string }>(route, body, token);
        if (body.action === "logout" || body.action === "close") {
          await unsubscribeBrowserPush();
          setView(undefined);
          setProof(undefined);
          setIdentity(undefined);
          channel.postMessage("changed");
          if (body.action === "close") setMessage("pending");
          return;
        }
        if (result.code) {
          setProof({
            code: result.code,
            approval: body.action === "authorize",
          });
          window.scrollTo(0, 0);
          return;
        }
        setProof(undefined);
      }
      const data = await request<View>(
        "account",
        body.action === "view" ? body : { action: "view" },
        token,
      );
      setView(data);
      setPages(target);
      if (!identity && token && data.profile.private_profiles) {
        void syncBrowserPushOnSession(token);
      }
      if (!identity || body.action === "preferences")
        void i18n.changeLanguage(data.profile.language);
      if (body.action === "preferences" || body.action === "claim") {
        setMessage("saved");
      }
    } catch (err) {
      const reason =
        err instanceof Error &&
        ["invalid", "stale", "limited", "expired"].includes(err.message)
          ? err.message
          : "error";
      if (reason === "expired") {
        setIdentity(undefined);
        setView(undefined);
        setProof(undefined);
      }
      setMessage(reason);
      window.scrollTo(0, 0);
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  const send = (body: Payload) =>
    void submit(body.action === "logout" ? "logout" : "account", body);
  return (
    <main className="mx-auto grid max-w-4xl gap-5 px-4 pb-12 [overflow-wrap:anywhere] print:hidden">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b py-3">
        <h1 className="flex items-center gap-2 text-xl font-semibold">
          <Gift className="text-selected" />
          {t("title")}
        </h1>
        <div className="flex gap-1">
          <Button
            variant="ghost"
            onClick={() =>
              i18n.changeLanguage(i18n.language === "en" ? "es-UY" : "en")
            }
          >
            {t("language")}
          </Button>
          <Button
            variant="ghost"
            size="icon"
            aria-label={t("theme")}
            aria-pressed={dark}
            onClick={() => setDark(!dark)}
          >
            <SunMoon size={19} />
          </Button>
          <Button
            variant="ghost"
            size="icon"
            aria-label={t("contrast")}
            aria-pressed={contrast}
            onClick={() => setContrast(!contrast)}
          >
            <Contrast size={18} />
          </Button>
        </div>
      </header>
      {identity && (
        <div className="flex flex-wrap justify-between gap-2">
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => send({ action: "view" })}
          >
            <RefreshCw size={16} className="mr-2" />
            {t("refresh")}
          </Button>
          <Button
            disabled={busy}
            variant="ghost"
            onClick={() => send({ action: "logout" })}
          >
            <LogOut size={16} className="mr-2" />
            {t("logout")}
          </Button>
        </div>
      )}
      <div aria-live="polite" className="empty:hidden">
        {busy
          ? t("loading")
          : message && (
              <p
                role="status"
                className="rounded-lg border border-selected p-3"
              >
                {t(message)}
              </p>
            )}
      </div>
      <fieldset className="min-w-0 space-y-4" disabled={busy}>
        {proof && (
          <section className="panel mx-auto grid max-w-sm justify-items-center gap-4 text-center">
            <h2
              aria-live="polite"
              aria-atomic="true"
              tabIndex={-1}
              ref={proofTitle}
              className="font-semibold"
            >
              {t(proof.approval ? "approval" : "scan")}
            </h2>
            <QRCodeSVG
              value={proof.code}
              marginSize={4}
              size={200}
              title={t("code")}
            />
            <code className="break-all">{proof.code}</code>
            <Button
              variant="secondary"
              onClick={() => send({ action: "cancel" })}
            >
              {t("cancel")}
            </Button>
          </section>
        )}
        {!identity && <SignIn submit={submit} />}
        {identity && view && (
          <Wallet
            view={view}
            csrf={identity.csrf}
            send={send}
            onSessionExpired={() => {
              setIdentity(undefined);
              setView(undefined);
              setProof(undefined);
              setMessage("expired");
              window.scrollTo(0, 0);
            }}
            onUnreadChange={(count) => {
              setView((prev) =>
                prev ? { ...prev, unread_reward_notices: count } : prev,
              );
            }}
            navigation={{
              pages,
              navigate: (target) =>
                void submit(
                  "account",
                  {
                    action: "view",
                    ...Object.fromEntries(
                      Object.entries(target).map(([key, stack]) => [
                        key,
                        stack.at(-1),
                      ]),
                    ),
                  },
                  target,
                ),
            }}
          />
        )}
      </fieldset>
      <p className="text-center text-xs text-secondary-foreground">
        {t("printed")}
      </p>
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
