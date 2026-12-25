import { useTranslation } from "react-i18next";
import { Bell } from "lucide-react";
import { Button } from "@ui/button";
import { useRead, useWrite, type Session } from "./api";
import { ErrorNotice, Loading, Modal } from "./Common";
import { useTime } from "./Monitoring";

interface Notice {
  id: string;
  branch_name: string;
  event:
    | "order.returned"
    | "sale.disputed"
    | "reward.attention"
    | "backup.attention";
  reason: string;
  ts: number;
  unread: boolean;
}
interface Inbox {
  items: Notice[];
  unread: number;
  chat_failed: number;
}
const LIST = JSON.stringify({ action: "list" });

export default function StaffNotices({
  session,
  open,
}: {
  session: Session;
  open: () => void;
}) {
  const { t } = useTranslation();
  const time = useTime(session);
  const inbox = useRead<Inbox>("staff/notices", 30000, {
    body: LIST,
    csrf: session.csrf,
  });
  const save = useWrite(session.csrf);
  const unread = inbox.data?.unread ?? 0;
  const fresh = inbox.data?.items.filter((item) => item.unread) ?? [];
  const label = t(unread ? "staffNotices.unread" : "staffNotices.title", {
    count: unread,
  });
  return (
    <Modal
      title={t("staffNotices.title")}
      onOpenChange={(shown) => shown && inbox.refresh()}
      trigger={
        <Button
          variant="ghost"
          size="icon"
          aria-label={label}
          title={label}
          className="relative"
        >
          <Bell size={17} />
          {unread > 0 && (
            <span
              aria-hidden
              className="absolute right-0 top-0 min-w-4 rounded-full bg-red-700 px-1 text-center text-[10px] font-semibold leading-4 text-white"
            >
              {unread > 99 ? "99+" : unread}
            </span>
          )}
        </Button>
      }
      render={(close) =>
        inbox.data ? (
          <div className="grid gap-4">
            {inbox.data.chat_failed > 0 && (
              <p className="panel">
                {t("staffNotices.chatFailed", {
                  count: inbox.data.chat_failed,
                })}
              </p>
            )}
            {inbox.data.items.length ? (
              <ul className="grid gap-3">
                {inbox.data.items.map((item) => (
                  <li
                    key={item.id}
                    className={
                      "rounded-lg border p-3 " +
                      (item.unread ? "border-selected" : "")
                    }
                  >
                    <p className={item.unread ? "font-semibold" : ""}>
                      {t("staffNotices.event." + item.event.replace(".", "_"))}
                    </p>
                    {item.event === "order.returned" && item.reason && (
                      <p>{t("orders.returnReason." + item.reason)}</p>
                    )}
                    <p className="text-sm text-secondary-foreground">
                      {item.branch_name} · {time(item.ts)}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <p>{t("staffNotices.empty")}</p>
            )}
            <ErrorNotice error={save.error} />
            <div className="flex flex-wrap gap-2">
              <Button
                variant="select"
                onClick={() => {
                  open();
                  close();
                }}
              >
                {t("staffNotices.open")}
              </Button>
              {fresh.length > 0 && (
                <Button
                  disabled={save.busy}
                  onClick={() =>
                    save.write(
                      "staff/notices",
                      { action: "read", ids: fresh.map((item) => item.id) },
                      inbox.refresh,
                    )
                  }
                >
                  {t("staffNotices.read")}
                </Button>
              )}
            </div>
          </div>
        ) : (
          <Loading {...inbox} />
        )
      }
    />
  );
}
