import { lazy, Suspense, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { useTranslation } from "react-i18next";
import {
  ShoppingBasket,
  ContactRound,
  Activity,
  ChartColumn,
  Contrast,
  Building2,
  Store,
  Network,
  Monitor,
  Users,
  ScrollText,
  LogOut,
  Sun,
  Moon,
  Languages,
  Warehouse,
} from "lucide-react";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import "./i18n";
import "./index.css";
import { api, code, type Session, useWrite } from "./api";
import { Credentials, ErrorNotice, Loading } from "./Common";
import { Resources, OrganizationEditor } from "./Resources";
import { AuditView, HealthView } from "./Monitoring";
import { Insights } from "./Insights";
import { cn } from "./utils";

const Sales = lazy(() => import("./Sales"));
const Customers = lazy(() => import("./Customers"));
function Options() {
  const { t, i18n } = useTranslation();
  const [dark, setDark] = useState(() =>
    localStorage.getItem("theme")
      ? localStorage.getItem("theme") === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches,
  );
  const [contrast, setContrast] = useState(() =>
    localStorage.getItem("contrast") === null
      ? matchMedia("(prefers-contrast: more)").matches
      : localStorage.getItem("contrast") === "true",
  );
  useEffect(() => {
    const root = document.documentElement.classList;
    root.toggle("dark", dark);
    root.toggle("light", !dark);
    root.toggle("theme-high-contrast", contrast);
  }, [dark, contrast]);
  return (
    <div className="flex items-center gap-1">
      <Button
        aria-label={t("language")}
        title={t("language")}
        variant="ghost"
        onClick={() =>
          i18n.changeLanguage(i18n.language === "en" ? "es-UY" : "en")
        }
      >
        <Languages size={17} className="mr-1" />
        {t("switchLanguage")}
      </Button>
      <Button
        variant="ghost"
        size="icon"
        title={t("contrast")}
        aria-label={t("contrast")}
        aria-pressed={contrast}
        onClick={() => {
          localStorage.setItem("contrast", String(!contrast));
          setContrast(!contrast);
        }}
      >
        <Contrast size={18} />
      </Button>
      <Button
        variant="ghost"
        size="icon"
        title={t(dark ? "light" : "dark")}
        aria-label={t(dark ? "light" : "dark")}
        onClick={() => {
          localStorage.setItem("theme", dark ? "light" : "dark");
          setDark(!dark);
        }}
      >
        {dark ? <Sun size={18} /> : <Moon size={18} />}
      </Button>
    </div>
  );
}

function SignIn({
  setup,
  enter,
}: {
  setup: boolean;
  enter: (session: Session) => void;
}) {
  const { t } = useTranslation();
  const auth = useWrite();
  return (
    <main className="grid min-h-dvh content-center justify-items-center gap-6 px-5 py-8">
      <div className="absolute right-3 top-3">
        <Options />
      </div>
      <form
        className="panel mt-12 grid w-full max-w-sm gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          auth.write<Session>(
            setup ? "setup" : "login",
            Object.fromEntries(new FormData(e.currentTarget)),
            enter,
          );
        }}
      >
        <div className="flex items-center gap-3">
          <Store className="text-selected" size={28} />
          <h1 className="text-xl font-semibold">{t("title")}</h1>
        </div>
        {setup ? (
          <>
            <p>{t("setupHint")}</p>
            <label>
              {t("token")}
              <Input
                name="token"
                type="password"
                required
                maxLength={256}
                autoComplete="off"
              />
            </label>
            <label>
              {t("organization")}
              <Input name="name" maxLength={96} required />
            </label>
          </>
        ) : (
          <label>
            {t("organizationId")}
            <Input
              name="organization_id"
              defaultValue={localStorage.getItem("organization_id") ?? ""}
              required
              autoComplete="off"
              pattern="[0-9a-f]{32}"
            />
          </label>
        )}
        <Credentials existing={!setup} />
        <ErrorNotice error={auth.error} />
        <Button variant="select" disabled={auth.busy}>
          {t(auth.busy ? "loading" : setup ? "setup" : "login")}
        </Button>
      </form>
    </main>
  );
}

const sections = {
  organization: Building2,
  businesses: Store,
  branches: Warehouse,
  installations: Network,
  registers: Monitor,
  users: Users,
  health: Activity,
  audit: ScrollText,
  insights: ChartColumn,
  customers: ContactRound,
  sales: ShoppingBasket,
};
type Section = keyof typeof sections;
function Workspace({
  session,
  update,
  exit,
}: {
  session: Session;
  update: (session: Session) => void;
  exit: () => void;
}) {
  const { t } = useTranslation();
  const logout = useWrite(session.csrf);
  const { role, organization, username } = session;
  const visible = (Object.keys(sections) as Section[]).filter((key) =>
    key === "sales"
      ? Boolean(session.sales)
      : key === "customers"
        ? Boolean(session.customers)
        : key === "insights"
          ? Boolean(session.insights) && role !== "cashier"
          : role === "cashier"
            ? ["businesses", "branches", "registers"].includes(key)
            : role === "manager"
              ? !["users", "health"].includes(key)
              : true,
  );
  const [current, setCurrent] = useState<Section>(visible[0]);
  return (
    <div className="md:pl-[52px]">
      <header className="flex min-h-16 items-center justify-between gap-2 border-b px-3 md:px-6">
        <div className="min-w-0">
          <p className="truncate font-semibold">{organization.name}</p>
          <p className="truncate text-xs text-secondary-foreground">
            {username} · {t("roles." + role)}
          </p>
        </div>
        <div className="flex items-center">
          <Options />
          <Button
            variant="ghost"
            size="icon"
            aria-label={t("logout")}
            title={t("logout")}
            disabled={logout.busy}
            onClick={() => logout.write("logout", {}, exit)}
          >
            <LogOut size={17} />
          </Button>
        </div>
      </header>
      <nav
        aria-label={t("navigation")}
        className="fixed inset-x-0 bottom-0 z-20 flex flex-wrap justify-around gap-1 border-t bg-background_alt p-1 pb-[max(.25rem,env(safe-area-inset-bottom))] md:inset-y-0 md:right-auto md:w-[52px] md:flex-col md:flex-nowrap md:items-center md:justify-start md:gap-3 md:overflow-y-auto md:border-r md:border-t-0 md:py-4"
      >
        <Store
          size={25}
          className="mb-4 hidden shrink-0 text-selected md:block"
        />
        {visible.map((key) => {
          const Icon = sections[key];
          return (
            <button
              type="button"
              key={key}
              aria-current={current === key ? "page" : undefined}
              aria-label={t(key)}
              title={t(key)}
              onClick={() => setCurrent(key)}
              className={cn(
                "grid size-10 shrink-0 place-items-center rounded-lg text-secondary-foreground hover:bg-muted md:size-8 md:bg-secondary",
                current === key &&
                  "bg-selected text-white hover:bg-selected md:bg-selected",
              )}
            >
              <Icon size={20} />
            </button>
          );
        })}
      </nav>
      <main className="mx-auto max-w-6xl px-4 pb-36 pt-6 sm:px-7">
        <ErrorNotice error={logout.error} />
        <h1 className="mb-6 text-xl font-semibold" aria-live="polite">
          {t(current)}
        </h1>
        {current === "sales" ? (
          <Suspense fallback={<p role="status">{t("loading")}</p>}>
            <Sales session={session} />
          </Suspense>
        ) : current === "customers" ? (
          <Suspense fallback={<p role="status">{t("loading")}</p>}>
            <Customers session={session} />
          </Suspense>
        ) : current === "insights" ? (
          <Insights session={session} />
        ) : current === "organization" ? (
          <OrganizationEditor session={session} update={update} />
        ) : current === "health" ? (
          <HealthView session={session} />
        ) : current === "audit" ? (
          <AuditView session={session} />
        ) : (
          <Resources key={current} resource={current} session={session} />
        )}
      </main>
    </div>
  );
}

function App() {
  const [session, setSession] = useState<Session>();
  const [setup, setSetup] = useState<boolean>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [channel] = useState(() => new BroadcastChannel("commercial-session"));
  function exit() {
    setSession(undefined);
    setSetup(false);
  }
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    async function start() {
      try {
        const status = await api<{ setup_required: boolean }>("status", {
          signal,
        });
        if (!status.setup_required) {
          try {
            const user = await api<Session>("me", { signal });
            if (!signal.aborted) setSession(user);
          } catch (e) {
            if (code(e) !== "unauthenticated") throw e;
          }
        }
        if (!signal.aborted) setSetup(status.setup_required);
      } catch (e) {
        if (!signal.aborted) setError(code(e));
      }
    }
    void start();
    window.addEventListener("session-expired", exit);
    channel.addEventListener("message", exit);
    return () => {
      controller.abort();
      window.removeEventListener("session-expired", exit);
      channel.removeEventListener("message", exit);
    };
  }, [attempt, channel]);
  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    const verify = async () => {
      if (document.hidden) return;
      try {
        const user = await api<Session>("me", { signal: controller.signal });
        if (
          !controller.signal.aborted &&
          (user.csrf !== session.csrf ||
            user.role !== session.role ||
            user.team !== session.team ||
            user.sales !== session.sales ||
            user.portal !== session.portal ||
            user.customers !== session.customers ||
            user.branch_id !== session.branch_id)
        )
          exit();
      } catch {
        if (!controller.signal.aborted) exit();
      }
    };
    const timer = setInterval(verify, 60000);
    document.addEventListener("visibilitychange", verify);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", verify);
    };
  }, [session]);
  if (setup === undefined)
    return (
      <main className="p-8">
        <Loading
          error={error}
          refresh={() => {
            setError("");
            setAttempt((n) => n + 1);
          }}
        />
      </main>
    );
  if (!session)
    return (
      <SignIn
        setup={setup}
        enter={(user) => {
          channel.postMessage("changed");
          localStorage.setItem("organization_id", user.organization_id);
          setSession(user);
          setSetup(false);
        }}
      />
    );
  return (
    <Workspace
      session={session}
      update={setSession}
      exit={() => {
        channel.postMessage("changed");
        exit();
      }}
    />
  );
}

createRoot(document.getElementById("root")!).render(<App />);
