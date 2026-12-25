import Challenges from "./Challenges";
import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import {
  BadgeCheck,
  Bell,
  Gift,
  QrCode,
  Settings2,
  UserRound,
} from "lucide-react";
import { Check, Password } from "./Auth";
import { MyData } from "./MyData";
import { MyRewards } from "./MyRewards";
import { NoticePreferences } from "./NoticePreferences";
import type { Account, Program, Send, View } from "./api";

type PortalTab = "overview" | "rewards" | "data" | "notices";

export type ListKey = "registers" | "purchases" | "movements";
export type Pages = Partial<Record<ListKey, (string | number)[]>>;
type Navigation = { pages: Pages; navigate: (pages: Pages) => void };

function Pager({
  navigation,
  list,
  next,
}: {
  navigation: Navigation;
  list: ListKey;
  next: string | number | null;
}) {
  const { t } = useTranslation();
  const stack = navigation.pages[list] ?? [];
  if (!stack.length && !next) return null;
  const go = (values: (string | number)[]) =>
    navigation.navigate({ ...navigation.pages, [list]: values });
  const title = t(
    list === "registers"
      ? "registerLabel"
      : list === "movements"
        ? "history"
        : "purchases",
  );
  return (
    <div role="group" aria-label={title} className="flex flex-wrap gap-2">
      <Button
        aria-label={t("pageAction", { action: t("first"), list: title })}
        type="button"
        disabled={!stack.length}
        onClick={() => go([])}
      >
        {t("first")}
      </Button>
      <Button
        aria-label={t("pageAction", { action: t("previous"), list: title })}
        type="button"
        disabled={!stack.length}
        onClick={() => go(stack.slice(0, -1))}
      >
        {t("previous")}
      </Button>
      <Button
        aria-label={t("pageAction", { action: t("more"), list: title })}
        type="button"
        disabled={!next}
        onClick={() => next && go([...stack, next])}
      >
        {t("more")}
      </Button>
      <span role="status" className="w-full text-xs">
        {title} · {stack.length + 1}
      </span>
    </div>
  );
}

const LATEST = 5;
/** Show the latest entries and keep the rest one tap away. */
function Latest<T>({
  items,
  title,
  more = false,
  open: initiallyOpen = false,
  row,
  pager,
}: {
  items: T[];
  title: string;
  more?: boolean;
  open?: boolean;
  row: (item: T) => ReactNode;
  pager?: ReactNode;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(initiallyOpen);
  if (!items.length && !initiallyOpen) return <p>{t("empty")}</p>;
  const hidden = items.length > LATEST || more || initiallyOpen;
  return (
    <>
      {(open ? items : items.slice(0, LATEST)).map(row)}
      {open && pager}
      {hidden && (
        <Button
          type="button"
          variant="secondary"
          aria-expanded={open}
          aria-label={t("pageAction", {
            action: t(open ? "showLess" : "showAll"),
            list: title,
          })}
          onClick={() => setOpen(!open)}
        >
          {t(open ? "showLess" : "showAll")}
        </Button>
      )}
    </>
  );
}

type Item = { name: string; id: string; cost: number };
function Approval({
  navigation,
  account,
  program,
  send,
}: {
  navigation: Navigation;
  account: Account;
  program: Program;
  send: Send;
}) {
  const { t, i18n } = useTranslation();
  const [item, setItem] = useState<Item>();
  const registers = account.registers;
  if (item)
    return (
      <form
        className="panel grid content-start gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          send({
            action: "authorize",
            version: program.version,
            member_version: account.version,
            reward_id: item.id,
            cost: item.cost,
            register_id: form.get("register_id"),
            password: form.get("password"),
            confirmed: form.has("confirmed"),
          });
          e.currentTarget.reset();
        }}
      >
        <h2 className="text-lg font-semibold">{item.name}</h2>
        <strong>
          {item.cost ? t("points", { value: item.cost }) : t("use")}
        </strong>
        <p>{t("noReservation")}</p>
        <Pager navigation={navigation} list="registers" next={registers.next} />
        {registers.items.length === 0 ? (
          <p>{t("none")}</p>
        ) : (
          <>
            <label>
              {t("registerLabel")}
              <select name="register_id" required defaultValue="">
                <option disabled value="">
                  {t("choose")}
                </option>
                {registers.items.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </label>

            <Password />
            <Check name="confirmed" title={t("confirm")} required />
            <Button variant="select">{t("authorize")}</Button>
          </>
        )}
        <Button
          type="button"
          variant="secondary"
          onClick={() => setItem(undefined)}
        >
          {t("back")}
        </Button>
      </form>
    );
  return (
    <section className="panel space-y-4">
      <h2 className="flex items-center gap-2 text-lg font-semibold">
        <Gift size={19} />
        {t("rewards")}
      </h2>
      <Latest
        items={account.rewards}
        title={t("rewards")}
        row={(r) => (
          <div
            key={r.id}
            className="flex items-center justify-between gap-2 border-t pt-3"
          >
            <div>
              <strong>{r.name}</strong>
              <p>
                {t("actions." + r.kind)} · {t("points", { value: r.cost })}
              </p>
              {r.kind === "coupon" && <p>{t("validity", { days: r.days })}</p>}
            </div>
            <Button
              variant="secondary"
              disabled={!r.eligible}
              onClick={() => setItem(r)}
            >
              {t(r.eligible ? "redeem" : "unavailable")}
            </Button>
          </div>
        )}
      />
      <h2 className="text-lg font-semibold">{t("coupons")}</h2>
      {account.coupons.length >= 50 && <p>{t("historyLimit")}</p>}
      <Latest
        items={account.coupons}
        title={t("coupons")}
        row={(c) => (
          <div
            key={c.id}
            className="flex items-center justify-between gap-2 border-t pt-3"
          >
            <div>
              <strong>{c.name}</strong>
              <p>
                {t("expires", {
                  date: new Date(c.expires * 1000).toLocaleString(
                    i18n.language,
                    {
                      timeZone: program.timezone,
                    },
                  ),
                })}
              </p>
            </div>
            <Button
              variant="secondary"
              disabled={account.held}
              onClick={() => setItem({ ...c, cost: 0 })}
            >
              {t("use")}
            </Button>
          </div>
        )}
      />
    </section>
  );
}

function Preferences({ view, send }: { view: View; send: Send }) {
  const { t, i18n } = useTranslation();
  const { profile, account } = view;
  return (
    <section className="panel grid content-start gap-5">
      <h2 className="text-lg font-semibold">{t("preferences")}</h2>
      <form
        key={profile.version + "-" + account?.version}
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          send({
            action: "preferences",
            version: profile.version,
            member_version: account?.version ?? null,
            language: form.get("language"),
            visits: form.has("visits"),
            birthday_month: Number(form.get("birthday")) || null,
            segmentation: account ? form.has("segmentation") : null,
          });
        }}
      >
        <label>
          {t("preferenceLanguage")}
          <select name="language" defaultValue={profile.language}>
            <option value="en">{t("english")}</option>
            <option value="es-UY">{t("spanish")}</option>
          </select>
        </label>
        <Check title={t("visits")} name="visits" active={profile.visits} />
        {account && (
          <Check
            title={t("segmentation")}
            name="segmentation"
            active={account.segmentation}
          />
        )}
        {account && (
          <label>
            {t("birthday")}
            <select name="birthday" defaultValue={account.birthday_month ?? ""}>
              <option value="">{t("optOut")}</option>
              {Array.from({ length: 12 }, (_, m) => (
                <option key={m} value={m + 1}>
                  {new Date(2000, m, 1).toLocaleString(i18n.language, {
                    month: "long",
                  })}
                </option>
              ))}
            </select>
          </label>
        )}
        <Button variant="select">{t("save")}</Button>
      </form>
      <details>
        <summary className="cursor-pointer font-semibold">{t("close")}</summary>
        <form
          className="mt-4 grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            const form = new FormData(e.currentTarget);
            send({
              action: "close",
              password: form.get("password"),
              confirmed: form.has("confirmed"),
            });
            e.currentTarget.reset();
          }}
        >
          <Check title={t("confirmClose")} name="confirmed" required />
          <Password />
          <Button>{t("close")}</Button>
        </form>
      </details>
    </section>
  );
}

export function Wallet({
  view,
  csrf,
  send,
  navigation,
  onSessionExpired,
  onUnreadChange,
}: {
  view: View;
  csrf: string;
  send: Send;
  navigation: Navigation;
  onSessionExpired: () => void;
  onUnreadChange: (count: number) => void;
}) {
  const { profile, program, account } = view;
  const { t, i18n } = useTranslation();
  const [activeTab, setActiveTab] = useState<PortalTab>("overview");
  const unreadCount = view.unread_reward_notices ?? 0;
  const nowSec = view.as_of ?? 0;
  const sevenDays = 7 * 86400;
  const expiringPoints =
    nowSec > 0 &&
    account?.next_expiry &&
    account.next_expiry.expires > nowSec &&
    account.next_expiry.expires <= nowSec + sevenDays
      ? account.next_expiry
      : null;
  const expiringCoupons =
    nowSec > 0 && account
      ? account.coupons.filter(
          (c) => c.expires > nowSec && c.expires <= nowSec + sevenDays,
        )
      : [];

  useEffect(() => {
    setActiveTab("overview");
  }, [profile.number]);

  const money = (value: number, currency: string) =>
    new Intl.NumberFormat(i18n.language, {
      style: "currency",
      currency,
      currencyDisplay: "code",
    }).format(value / 100);
  const date = (ts: number) =>
    new Date(ts * 1000).toLocaleString(i18n.language, {
      timeZone: profile.timezone,
      dateStyle: "medium",
      timeStyle: "short",
    });

  return (
    <div className="grid min-w-0 gap-4">
      {unreadCount > 0 && (
        <section
          role="status"
          className="panel flex flex-wrap items-center justify-between gap-3 border-selected bg-selected/10"
        >
          <div className="flex items-center gap-2 font-medium">
            <Bell size={18} className="shrink-0 text-selected" />
            <span>{t("myRewards.unreadBanner", { count: unreadCount })}</span>
          </div>
          {activeTab !== "rewards" && (
            <Button
              type="button"
              variant="select"
              onClick={() => setActiveTab("rewards")}
            >
              {t("myRewards.openInbox")}
            </Button>
          )}
        </section>
      )}
      {(expiringPoints || expiringCoupons.length > 0) && (
        <section
          role="status"
          className="panel space-y-1 border-amber-500/50 bg-amber-50/70 text-sm dark:bg-amber-950/30"
        >
          <strong>{t("expiringSoonTitle")}</strong>
          {expiringPoints && (
            <p>
              {t("expiringPointsSoon", {
                points: expiringPoints.points,
                date: date(expiringPoints.expires),
              })}
            </p>
          )}
          {expiringCoupons.length > 0 && (
            <p>
              {t("expiringCouponsSoon", {
                count: expiringCoupons.length,
                date: date(Math.min(...expiringCoupons.map((c) => c.expires))),
              })}
            </p>
          )}
        </section>
      )}

      <nav
        aria-label={t("nav.label")}
        className="flex flex-wrap gap-2 border-b pb-3"
      >
        <Button
          type="button"
          variant={activeTab === "overview" ? "select" : "secondary"}
          aria-current={activeTab === "overview" ? "page" : undefined}
          onClick={() => setActiveTab("overview")}
        >
          {t("nav.overview")}
        </Button>
        <Button
          type="button"
          variant={activeTab === "rewards" ? "select" : "secondary"}
          aria-current={activeTab === "rewards" ? "page" : undefined}
          onClick={() => setActiveTab("rewards")}
        >
          <Gift size={16} className="mr-1.5" />
          {t("nav.rewards")}
          {unreadCount > 0 && (
            <span className="ml-1.5 rounded-full bg-background px-1.5 py-0.5 text-xs font-semibold text-foreground">
              {unreadCount}
            </span>
          )}
        </Button>
        <Button
          type="button"
          variant={activeTab === "data" ? "select" : "secondary"}
          aria-current={activeTab === "data" ? "page" : undefined}
          onClick={() => setActiveTab("data")}
        >
          <UserRound size={16} className="mr-1.5" />
          {t("nav.data")}
        </Button>
        <Button
          type="button"
          variant={activeTab === "notices" ? "select" : "secondary"}
          aria-current={activeTab === "notices" ? "page" : undefined}
          onClick={() => setActiveTab("notices")}
        >
          <Settings2 size={16} className="mr-1.5" />
          {t("nav.notices")}
        </Button>
      </nav>

      {activeTab === "rewards" && (
        <MyRewards
          view={view}
          csrf={csrf}
          send={send}
          date={date}
          onSessionExpired={onSessionExpired}
          onUnreadChange={onUnreadChange}
        />
      )}

      {activeTab === "data" && (
        <MyData
          view={view}
          csrf={csrf}
          date={date}
          onSessionExpired={onSessionExpired}
          onGoToNotices={() => setActiveTab("notices")}
        />
      )}

      {activeTab === "notices" && (
        <NoticePreferences
          view={view}
          csrf={csrf}
          date={date}
          onSessionExpired={onSessionExpired}
          onGoToData={() => setActiveTab("data")}
        />
      )}

      {activeTab === "overview" && (
        <div className="grid items-start gap-4 md:grid-cols-2">
          <div className="space-y-4">
            <section className="panel grid gap-4">
              <div className="flex justify-between gap-3">
                <div>
                  <p className="text-secondary-foreground">
                    {profile.organization} · {profile.branch}
                  </p>
                  <h2 className="text-xl font-semibold">{profile.name}</h2>
                  <p className="font-mono">{profile.number}</p>
                </div>
                <BadgeCheck className="shrink-0 text-selected" size={28} />
              </div>
              {account && (
                <div className="rounded-xl bg-selected px-5 py-4 text-white">
                  <p>{t("available")}</p>
                  <strong className="text-4xl tabular-nums">
                    {account.available.toLocaleString(i18n.language)}
                  </strong>
                  <p>{account.tier ?? t("base")}</p>
                  {program && account.next_tier && (
                    <p>
                      {t("progress", {
                        amount: money(
                          account.next_tier.remaining,
                          program.currency,
                        ),
                        tier: account.next_tier.name,
                      })}
                    </p>
                  )}
                  {account.next_expiry && (
                    <p>
                      {t("upcoming", {
                        points: account.next_expiry.points,
                        date: date(account.next_expiry.expires),
                      })}
                    </p>
                  )}
                  {account.held && (
                    <p>{t("held", { value: account.pending })}</p>
                  )}
                  {account.debt > 0 && (
                    <p>{t("debt", { value: account.debt })}</p>
                  )}
                </div>
              )}
              <Button
                variant="select"
                onClick={() => send({ action: "present" })}
              >
                <QrCode className="mr-2" size={18} />
                {t("show")}
              </Button>
              <div>
                <p>{t("count", { value: profile.count })}</p>
                {profile.last && (
                  <p>{t("last", { date: date(profile.last) })}</p>
                )}
              </div>
            </section>
            {program ? (
              <section className="panel space-y-3">
                <h2 className="text-lg font-semibold">{program.name}</h2>
                <p>
                  {t("rate", {
                    count: program.points,
                    unit: money(program.unit, program.currency),
                  })}
                </p>
                {program.visit_points > 0 && (
                  <p>{t("visitRate", { count: program.visit_points })}</p>
                )}
                {program.expiry_days > 0 && (
                  <p>{t("expiry", { days: program.expiry_days })}</p>
                )}
                {program.tiers.map((tier) => (
                  <p key={tier.name}>
                    {t("tier", {
                      name: tier.name,
                      rate: tier.multiplier / 10000,
                      amount: money(tier.min_spend, program.currency),
                    })}
                    {tier.days > 0 && (
                      <> · {t("window", { days: tier.days })}</>
                    )}
                  </p>
                ))}
                {!account && (
                  <form
                    className="grid gap-4"
                    onSubmit={(e) => {
                      e.preventDefault();
                      const form = new FormData(e.currentTarget);
                      send({
                        action: "join",
                        confirmed: form.has("confirmed"),
                        version: program.version,
                        segmentation: form.has("segmentation"),
                      });
                    }}
                  >
                    <Check title={t("consent")} name="confirmed" required />
                    <Check title={t("segmentation")} name="segmentation" />
                    <Button variant="select">{t("join")}</Button>
                  </form>
                )}
              </section>
            ) : (
              <p className="panel">{t("noProgram")}</p>
            )}
          </div>
          <div className="space-y-4">
            {program && account && (
              <Approval
                navigation={navigation}
                key={
                  program.version + "-" + account.version + "-" + account.held
                }
                account={account}
                program={program}
                send={send}
              />
            )}
            {program && view.campaigns && (
              <Challenges
                items={view.campaigns}
                send={send}
                date={date}
                currency={program.currency}
              />
            )}
            <Preferences view={view} send={send} />
          </div>
          {account && (
            <>
              <section className="panel space-y-3">
                <h2 className="text-lg font-semibold">{t("history")}</h2>
                <Latest
                  items={account.movements}
                  title={t("history")}
                  more={Boolean(account.next)}
                  open={Boolean(navigation.pages.movements?.length)}
                  row={(m) => (
                    <div
                      key={m.seq}
                      className="flex items-center justify-between gap-2 border-t pt-2"
                    >
                      <div>
                        {t("actions." + m.kind)}
                        <p className="text-xs">{date(m.ts)}</p>
                      </div>
                      <strong>{t("points", { value: m.points })}</strong>
                    </div>
                  )}
                  pager={
                    <Pager
                      navigation={navigation}
                      list="movements"
                      next={account.next}
                    />
                  }
                />
              </section>
              <section className="panel space-y-3">
                <h2 className="text-lg font-semibold">{t("purchases")}</h2>
                <Latest
                  items={account.purchases.items}
                  title={t("purchases")}
                  more={Boolean(account.purchases.next)}
                  open={Boolean(navigation.pages.purchases?.length)}
                  row={(m) => (
                    <div
                      key={m.id}
                      className="flex flex-wrap justify-between gap-2 border-t pt-2"
                    >
                      {date(m.ts)}
                      <div>
                        <strong>{money(m.amount, m.currency)}</strong>
                        {m.refunded > 0 && (
                          <p>
                            {t("refunded", {
                              value: money(m.refunded, m.currency),
                            })}
                          </p>
                        )}
                      </div>
                    </div>
                  )}
                  pager={
                    <Pager
                      navigation={navigation}
                      list="purchases"
                      next={account.purchases.next}
                    />
                  }
                />
              </section>
            </>
          )}
        </div>
      )}
    </div>
  );
}
