import { type ReactNode, useState, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import {
  ArrowLeft,
  X,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
} from "lucide-react";
import * as Dialog from "@radix-ui/react-dialog";

export function ErrorNotice({ error }: { error?: string }) {
  const { t } = useTranslation();
  if (!error) return null;
  return (
    <p
      role="alert"
      className="rounded-lg bg-red-50 p-3 text-red-800 dark:bg-red-950 dark:text-red-200"
    >
      {t(["errors." + error, "errors.unavailable"])}
    </p>
  );
}
export function Loading({
  error,
  refresh,
}: {
  error?: string;
  refresh: () => void;
}) {
  const { t } = useTranslation();
  return error ? (
    <div className="space-y-3">
      <ErrorNotice error={error} />
      <Button type="button" onClick={refresh}>
        {t("retry")}
      </Button>
    </div>
  ) : (
    <p role="status">{t("loading")}</p>
  );
}

export function Modal({
  trigger,
  title,
  render,
  wide = false,
  onOpenChange,
}: {
  trigger: ReactNode;
  title: string;
  render: (close: () => void) => ReactNode;
  wide?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  function change(value: boolean) {
    setOpen(value);
    onOpenChange?.(value);
  }
  return (
    <Dialog.Root
      open={open}
      onOpenChange={(value) => {
        if (!content.current?.querySelector('[aria-busy="true"]'))
          change(value);
      }}
    >
      <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-30 bg-background/80 backdrop-blur-sm" />
        <Dialog.Content
          ref={content}
          aria-describedby={undefined}
          className={
            "fixed left-1/2 top-1/2 z-40 h-dvh w-screen -translate-x-1/2 -translate-y-1/2 overflow-y-auto bg-background p-4 pt-6 sm:h-auto sm:max-h-[92dvh] sm:rounded-lg sm:border sm:p-6 sm:shadow-lg " +
            (wide ? "sm:w-[min(92vw,680px)]" : "sm:w-[425px]")
          }
        >
          <Dialog.Title className="mb-10 px-10 text-center text-lg font-semibold sm:mb-6 sm:px-0 sm:text-left">
            {title}
          </Dialog.Title>
          {open && render(() => change(false))}
          <Dialog.Close asChild>
            <Button
              type="button"
              size="icon"
              aria-label={t("close")}
              className="absolute left-4 top-4 sm:left-auto sm:right-2 sm:top-2 sm:bg-transparent"
            >
              <ArrowLeft size={18} className="sm:hidden" />
              <X size={16} className="hidden sm:block" />
            </Button>
          </Dialog.Close>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
export function Actions({
  error,
  busy,
  label = "save",
}: {
  error: string;
  busy: boolean;
  label?: string;
}) {
  const { t } = useTranslation();
  return (
    <>
      <ErrorNotice error={error} />
      <div className="flex flex-col-reverse justify-end gap-2 sm:flex-row">
        <Dialog.Close asChild>
          <Button type="button" disabled={busy}>
            {t("cancel")}
          </Button>
        </Dialog.Close>
        <Button variant="select" aria-busy={busy} disabled={busy}>
          {t(busy ? "saving" : label)}
        </Button>
      </div>
    </>
  );
}
export function Credentials({ existing = false }: { existing?: boolean }) {
  const { t } = useTranslation();
  return (
    <>
      <label>
        {t("username")}
        <Input
          required
          autoComplete="username"
          name="username"
          pattern={"[a-zA-Z0-9_.\\-]{3,64}"}
          maxLength={64}
          title={t("usernameHint")}
        />
        {!existing && (
          <span className="text-xs font-normal text-secondary-foreground">
            {t("usernameHint")}
          </span>
        )}
      </label>
      <Password existing={existing} />
    </>
  );
}
export function Password({
  existing = false,
  optional = false,
}: {
  existing?: boolean;
  optional?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <label>
      {t(optional ? "optionalPassword" : "password")}
      <Input
        type="password"
        autoComplete={existing ? "current-password" : "new-password"}
        name="password"
        minLength={existing ? undefined : 12}
        maxLength={128}
        required={!optional}
      />
      {!existing && (
        <span className="text-xs font-normal">{t("passwordHint")}</span>
      )}
    </label>
  );
}
export function useCursor() {
  const [history, setHistory] = useState<string[]>([]);
  const cursor = history.at(-1);
  return {
    query:
      "?limit=25" + (cursor ? "&cursor=" + encodeURIComponent(cursor) : ""),
    cursor,
    back: () => setHistory((h) => h.slice(0, -1)),
    next: (value: string) => setHistory((h) => [...h.slice(-99), value]),
    reset: () => setHistory([]),
  };
}
export function Pager({
  pages,
  next,
  refresh,
}: {
  pages: ReturnType<typeof useCursor>;
  next: string | null;
  refresh: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex items-center justify-end gap-2 py-3">
      <Button
        title={t("refresh")}
        aria-label={t("refresh")}
        size="icon"
        type="button"
        variant="ghost"
        onClick={refresh}
      >
        <RefreshCw size={16} />
      </Button>
      {pages.cursor && (
        <Button variant="ghost" type="button" onClick={pages.reset}>
          {t("first")}
        </Button>
      )}
      <Button
        type="button"
        aria-label={t("previous")}
        size="icon"
        disabled={!pages.cursor}
        onClick={pages.back}
      >
        <ChevronLeft size={18} />
      </Button>
      <Button
        type="button"
        aria-label={t("next")}
        size="icon"
        disabled={!next}
        onClick={() => next && pages.next(next)}
      >
        <ChevronRight size={18} />
      </Button>
    </div>
  );
}
