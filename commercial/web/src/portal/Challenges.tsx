import { useState } from "react";
import { useTranslation } from "react-i18next";
import { QrCode } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "@ui/button";
import type { Send } from "./api";

export type Challenge = {
  id: string;
  name: string;
  state: string;
  metric: string;
  score: number | null;
  effective: number;
  start: string;
  end: string;
  grace: number;
  cap: number;
  sample: number;
  audience: string;
  prizes: {
    kind: string;
    threshold: number;
    reward: string;
    reward_name?: string;
  }[];
  joinable: boolean;
  claim: string | null;
  alias: string | null;
  board: { alias: string; rank: number }[];
  awards: {
    id: string;
    state: string;
    reward: string;
    reward_name?: string;
    receipt: string | null;
    proof: string | null;
    expires: number;
  }[];
};
export default function Challenges({
  items,
  date,
  send,
  currency,
}: {
  items: Challenge[];
  date: (n: number) => string;
  send: Send;
  currency: string;
}) {
  const { t, i18n } = useTranslation();
  const [openQrAwardId, setOpenQrAwardId] = useState<string | null>(null);
  const label = (k: string) => t("campaign." + k);
  return items.map((c) => {
    const amount = (n: number) =>
      ["spend", "average"].includes(c.metric)
        ? new Intl.NumberFormat(i18n.language, {
            style: "currency",
            currency,
          }).format(n / 100)
        : n;
    return (
      <section className="panel grid gap-2 break-words" key={c.id}>
        <h3 className="font-semibold">
          {c.name} · {label(c.state)}
        </h3>
        <p>
          {date(c.effective)} / {c.end} · {label(c.audience)} · {label("grace")}{" "}
          {c.grace} · {label("cap")} {c.cap}
        </p>
        <p>
          {label(c.metric)} {c.metric === "average" && c.sample} ·{" "}
          {c.score === null ? label("private") : amount(c.score)}
        </p>
        {c.prizes.map((p, i) => (
          <p key={i}>
            {i + 1} · {p.reward_name ?? p.reward} · {label(p.kind)}{" "}
            {["top", "place"].includes(p.kind)
              ? p.threshold
              : amount(p.threshold)}{" "}
            {p.kind === "goal" && c.score !== null && (
              <>
                {label("left")} {amount(Math.max(0, p.threshold - c.score))}
              </>
            )}
          </p>
        ))}
        <p className="text-sm text-secondary-foreground">{label("terms")}</p>
        {(c.alias || c.joinable || c.board.length > 0) && (
          <div className="grid gap-2 rounded-lg border p-3">
            <p className="text-xs text-secondary-foreground">
              {label("provisionalDisclaimer")}
            </p>
            <p className="text-sm">
              {label("privacy")} {c.alias}
            </p>
            {(c.alias || c.joinable) && (
              <div>
                <Button
                  type="button"
                  onClick={() =>
                    send({
                      action: c.alias ? "withdraw" : "participate",
                      campaign: c.id,
                    })
                  }
                >
                  {label(c.alias ? "withdraw" : "participate")}
                </Button>
              </div>
            )}
            {c.alias && c.board.length === 0 && (
              <p className="text-xs text-secondary-foreground">
                {label("minParticipantsNote")}
              </p>
            )}
            {c.board.map((b) => (
              <p key={b.alias} className="font-mono text-sm">
                {b.rank} · {b.alias}
              </p>
            ))}
          </div>
        )}
        {c.awards.map((a) => {
          const qrVisible = openQrAwardId === a.id && Boolean(a.proof);
          return (
            <div
              className="grid gap-2 break-all rounded-lg border p-3"
              key={a.id}
            >
              <div className="font-medium">
                {a.reward_name ?? a.reward} · {label(a.state)} ·{" "}
                {date(a.expires)}
              </div>
              <p className="font-mono text-xs text-secondary-foreground">
                {a.id.slice(0, 8)}
              </p>
              {a.proof && (
                <div className="grid gap-2">
                  <p className="font-mono text-sm">
                    {label("proof")} · {a.proof}
                  </p>
                  <div>
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={() => setOpenQrAwardId(qrVisible ? null : a.id)}
                    >
                      <QrCode size={16} className="mr-1.5" />
                      {label(qrVisible ? "hideQr" : "showQr")}
                    </Button>
                  </div>
                  {qrVisible && (
                    <div className="grid justify-items-center gap-2 rounded-lg border border-selected p-3 text-center">
                      <QRCodeSVG
                        value={a.proof}
                        marginSize={4}
                        size={196}
                        title={label("proof")}
                      />
                      <p className="text-xs text-secondary-foreground">
                        {label("pickupKeepPhoneHint")}
                      </p>
                    </div>
                  )}
                </div>
              )}
              {a.receipt && (
                <p className="font-mono text-sm">
                  {label("receipt")} · {a.receipt}
                </p>
              )}
            </div>
          );
        })}
        {c.claim && (
          <p role="status">
            {label(c.claim === "claim" ? "pendingReview" : "reviewed")}
          </p>
        )}
        <div>
          <Button
            type="button"
            disabled={c.claim === "claim"}
            onClick={() => send({ action: "claim", campaign: c.id })}
          >
            {label("claim")}
          </Button>
        </div>
      </section>
    );
  });
}
