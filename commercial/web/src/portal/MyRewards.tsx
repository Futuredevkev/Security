import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Bell, CheckCircle2, Gift, QrCode } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "@ui/button";
import Challenges, { type Challenge } from "./Challenges";
import {
  errorDetail,
  PortalError,
  type PortalRewardNotice,
  type PortalRewardNoticesResponse,
  request,
  type Send,
  type View,
} from "./api";

type ActiveQr = {
  awardId: string;
  rewardName: string;
  campaignName: string;
  expires: number;
  proof: string;
};

export function MyRewards({
  view,
  csrf,
  send,
  date,
  onSessionExpired,
  onUnreadChange,
}: {
  view: View;
  csrf: string;
  send: Send;
  date: (ts: number) => string;
  onSessionExpired: () => void;
  onUnreadChange: (count: number) => void;
}) {
  const { t } = useTranslation();
  const [notices, setNotices] = useState<PortalRewardNotice[]>([]);
  const [nextCursor, setNextCursor] = useState<number | null>(null);
  const [cursorStack, setCursorStack] = useState<number[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState("");
  const [activeQr, setActiveQr] = useState<ActiveQr | null>(null);
  const qrHeadingRef = useRef<HTMLHeadingElement>(null);
  const activeAbort = useRef<AbortController | null>(null);

  const errorText = (code: string) =>
    t("portalErrors." + code, { defaultValue: t("error") });

  const awardsById = useMemo(() => {
    const map = new Map<
      string,
      {
        award: Challenge["awards"][number];
        campaign: Challenge;
      }
    >();
    for (const c of view.campaigns ?? []) {
      for (const a of c.awards) {
        map.set(a.id, { award: a, campaign: c });
      }
    }
    return map;
  }, [view.campaigns]);

  const allAwards = useMemo(() => {
    const list: {
      award: Challenge["awards"][number];
      campaign: Challenge;
    }[] = [];
    for (const c of view.campaigns ?? []) {
      for (const a of c.awards) {
        list.push({ award: a, campaign: c });
      }
    }
    return list;
  }, [view.campaigns]);

  const loadNotices = useCallback(
    async (before: number | null) => {
      activeAbort.current?.abort();
      const controller = new AbortController();
      activeAbort.current = controller;
      setLoading(true);
      setErrorCode("");
      try {
        const res = await request<PortalRewardNoticesResponse>(
          "account",
          {
            action: "reward_notices_list",
            ...(before ? { before } : {}),
          },
          csrf,
          controller.signal,
        );
        if (!controller.signal.aborted) {
          setNotices(res.items);
          setNextCursor(res.next);
          onUnreadChange(res.unread_count);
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
    },
    [csrf, onSessionExpired, onUnreadChange],
  );

  useEffect(() => {
    const before = cursorStack.at(-1) ?? null;
    void loadNotices(before);
    return () => {
      activeAbort.current?.abort();
    };
  }, [cursorStack, loadNotices]);

  useEffect(() => {
    if (activeQr) {
      qrHeadingRef.current?.focus();
    }
  }, [activeQr]);

  async function markRead(noticeId: string) {
    if (busyId) return;
    setBusyId(noticeId);
    setErrorCode("");
    try {
      await request<{ id: string; read_ts: number }>(
        "account",
        { action: "reward_notice_read", notice_id: noticeId },
        csrf,
      );
      await loadNotices(cursorStack.at(-1) ?? null);
    } catch (err) {
      if (err instanceof PortalError && err.message === "expired") {
        onSessionExpired();
        return;
      }
      setErrorCode(errorDetail(err));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div className="grid min-w-0 gap-4">
      {activeQr && (
        <section
          aria-live="polite"
          className="panel mx-auto grid w-full max-w-md justify-items-center gap-3 border-selected text-center"
        >
          <h2
            ref={qrHeadingRef}
            tabIndex={-1}
            className="text-lg font-semibold"
          >
            {activeQr.rewardName}
          </h2>
          <p className="text-sm text-secondary-foreground">
            {activeQr.campaignName} · {t("myRewards.validUntil")}{" "}
            {date(activeQr.expires)}
          </p>
          <QRCodeSVG
            value={activeQr.proof}
            marginSize={4}
            size={220}
            title={t("campaign.proof")}
          />
          <code className="select-all break-all rounded bg-muted px-2 py-1 font-mono text-sm">
            {activeQr.proof}
          </code>
          <p className="text-xs text-secondary-foreground">
            {t("campaign.pickupKeepPhoneHint")}
          </p>
          <Button
            type="button"
            variant="secondary"
            onClick={() => setActiveQr(null)}
          >
            {t("campaign.hideQr")}
          </Button>
        </section>
      )}

      {/* Local persistent reward inbox */}
      <section className="panel grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Bell size={20} />
            {t("myRewards.inboxTitle")}
          </h2>
          <Button
            type="button"
            variant="secondary"
            disabled={loading}
            onClick={() => void loadNotices(cursorStack.at(-1) ?? null)}
          >
            {t("refresh")}
          </Button>
        </div>
        <p className="text-xs text-secondary-foreground">
          {t("myRewards.inboxHint")}
        </p>
        {errorCode && (
          <p
            role="alert"
            className="rounded-lg border border-red-500/50 bg-red-500/10 p-3 text-sm"
          >
            {errorText(errorCode)}
          </p>
        )}
        {loading && <p role="status">{t("loading")}</p>}
        {!loading && notices.length === 0 && (
          <p className="text-sm text-secondary-foreground">
            {t("myRewards.inboxEmpty")}
          </p>
        )}
        {notices.map((n) => {
          const linked = n.award_id ? awardsById.get(n.award_id) : undefined;
          const rewardLabel = n.reward_name ?? n.reward_id ?? t("rewards");
          const unread = !n.read_ts && n.status === "active";
          return (
            <article
              key={n.id}
              className={
                "grid gap-2 rounded-lg border p-3 " +
                (unread ? "border-selected bg-selected/5" : "")
              }
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong className="text-sm">{n.campaign_name}</strong>
                <span className="rounded-full border px-2 py-0.5 text-xs font-medium">
                  {unread
                    ? t("myRewards.unreadBadge")
                    : t("myRewards.readBadge")}
                </span>
              </div>
              <p className="text-sm">
                {n.purpose === "award_available"
                  ? t("myRewards.wonCopy", {
                      reward: rewardLabel,
                      branch: view.profile.branch,
                      date: date(n.expires_ts),
                    })
                  : n.purpose === "award_reminder"
                    ? t("myRewards.reminderCopy", {
                        reward: rewardLabel,
                        branch: view.profile.branch,
                        date: date(n.expires_ts),
                      })
                    : t("myRewards.finalRankCopy", {
                        campaign: n.campaign_name,
                      })}
              </p>
              <div className="flex flex-wrap items-center gap-2 text-xs text-secondary-foreground">
                {n.award_state && (
                  <span>
                    {t("myRewards.awardStatus")}:{" "}
                    {t("campaign." + n.award_state)}
                  </span>
                )}
                <span>· {date(n.created_ts)}</span>
                {n.read_ts && (
                  <span>
                    · {t("myRewards.readAt")} {date(n.read_ts)}
                  </span>
                )}
              </div>
              {n.receipt && (
                <p className="font-mono text-xs">
                  {t("campaign.receipt")} · {n.receipt}
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                {unread && (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={busyId === n.id}
                    onClick={() => void markRead(n.id)}
                  >
                    <CheckCircle2 size={15} className="mr-1.5" />
                    {t("myRewards.markRead")}
                  </Button>
                )}
                {linked?.award.proof && (
                  <Button
                    type="button"
                    variant="select"
                    onClick={() => {
                      setActiveQr({
                        awardId: linked.award.id,
                        rewardName:
                          linked.award.reward_name ?? linked.award.reward,
                        campaignName: linked.campaign.name,
                        expires: linked.award.expires,
                        proof: linked.award.proof!,
                      });
                      window.scrollTo(0, 0);
                    }}
                  >
                    <QrCode size={15} className="mr-1.5" />
                    {t("campaign.showQr")}
                  </Button>
                )}
              </div>
            </article>
          );
        })}
        {(cursorStack.length > 0 || nextCursor !== null) && (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              disabled={!cursorStack.length}
              onClick={() => setCursorStack([])}
            >
              {t("first")}
            </Button>
            <Button
              type="button"
              disabled={!cursorStack.length}
              onClick={() => setCursorStack((s) => s.slice(0, -1))}
            >
              {t("previous")}
            </Button>
            <Button
              type="button"
              disabled={nextCursor === null}
              onClick={() =>
                nextCursor !== null && setCursorStack((s) => [...s, nextCursor])
              }
            >
              {t("more")}
            </Button>
          </div>
        )}
      </section>

      {/* Direct awards summary across all campaigns */}
      <section className="panel grid gap-3">
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <Gift size={20} />
          {t("myRewards.awardsTitle")}
        </h2>
        <p className="text-xs text-secondary-foreground">
          {t("campaign.counterNoPhoneHint")}
        </p>
        {allAwards.length === 0 ? (
          <p className="text-sm text-secondary-foreground">
            {t("myRewards.noAwardsYet")}
          </p>
        ) : (
          allAwards.map(({ award, campaign }) => (
            <div key={award.id} className="grid gap-2 rounded-lg border p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <strong>
                  {award.reward_name ?? award.reward} · {campaign.name}
                </strong>
                <span className="rounded-full border px-2 py-0.5 text-xs font-medium">
                  {t("campaign." + award.state)}
                </span>
              </div>
              <p className="text-xs text-secondary-foreground">
                {t("myRewards.validUntil")} {date(award.expires)} ·{" "}
                {view.profile.branch}
              </p>
              <p className="text-xs text-secondary-foreground">
                {t("campaign.terms")}
              </p>
              {award.proof && (
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="select"
                    onClick={() => {
                      setActiveQr({
                        awardId: award.id,
                        rewardName: award.reward_name ?? award.reward,
                        campaignName: campaign.name,
                        expires: award.expires,
                        proof: award.proof!,
                      });
                      window.scrollTo(0, 0);
                    }}
                  >
                    <QrCode size={15} className="mr-1.5" />
                    {t("campaign.showQr")}
                  </Button>
                </div>
              )}
              {award.receipt && (
                <p className="font-mono text-xs">
                  {t("campaign.receipt")} · {award.receipt}
                </p>
              )}
            </div>
          ))
        )}
      </section>

      {/* Active & closed campaigns with standings and review request */}
      {view.program && view.campaigns && view.campaigns.length > 0 && (
        <div className="grid gap-4">
          <h2 className="text-lg font-semibold">
            {t("myRewards.campaignsTitle")}
          </h2>
          <Challenges
            items={view.campaigns}
            send={send}
            date={date}
            currency={view.program.currency}
          />
        </div>
      )}
    </div>
  );
}
