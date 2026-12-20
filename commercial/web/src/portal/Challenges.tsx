import { useTranslation } from "react-i18next";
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
  prizes: { kind: string; threshold: number; reward: string }[];
  joinable: boolean;
  claim: string | null;
  alias: string | null;
  board: { alias: string; rank: number }[];
  awards: {
    id: string;
    state: string;
    reward: string;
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
            {i + 1} · {p.reward} · {label(p.kind)}{" "}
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
        <p>{label("terms")}</p>
        {(c.alias || c.joinable) && (
          <>
            <p>
              {label("privacy")} {c.alias}
            </p>
            <Button
              onClick={() =>
                send({
                  action: c.alias ? "withdraw" : "participate",
                  campaign: c.id,
                })
              }
            >
              {label(c.alias ? "withdraw" : "participate")}
            </Button>
          </>
        )}
        {c.board.map((b) => (
          <p key={b.alias}>
            {b.rank} · {b.alias}
          </p>
        ))}
        {c.awards.map((a) => (
          <div className="break-all" key={a.id}>
            {a.reward} · {label(a.state)} · {date(a.expires)}
            <p>{a.id}</p>
            {a.proof && (
              <p>
                {label("proof")} · {a.proof}
              </p>
            )}
            {a.receipt && (
              <p>
                {label("receipt")} · {a.receipt}
              </p>
            )}
          </div>
        ))}
        {c.claim && (
          <p role="status">
            {label(c.claim === "claim" ? "pendingReview" : "reviewed")}
          </p>
        )}
        <Button
          disabled={c.claim === "claim"}
          onClick={() => send({ action: "claim", campaign: c.id })}
        >
          {label("claim")}
        </Button>
      </section>
    );
  });
}
