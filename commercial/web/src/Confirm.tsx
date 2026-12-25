import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import * as Dialog from "@radix-ui/react-dialog";
import { Button } from "@ui/button";

interface Question {
  message: string;
  answer: (accepted: boolean) => void;
}
let ask: ((question: Question) => void) | undefined;

/**
 * Ask before an action that matters. Read form fields before calling it:
 * React clears the event target while the question is open.
 */
export function confirmAction(message: string): Promise<boolean> {
  return new Promise((answer) => {
    if (ask) ask({ message, answer });
    else answer(false);
  });
}

/** Show the open question. The application mounts it once. */
export function ConfirmHost() {
  const { t } = useTranslation();
  const [question, setQuestion] = useState<Question>();
  const opener = useRef<Element | null>(null);
  const accept = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    ask = (next) => {
      opener.current = document.activeElement;
      setQuestion((previous) => {
        previous?.answer(false);
        return next;
      });
    };
    return () => {
      ask = undefined;
    };
  }, []);
  function close(accepted: boolean) {
    question?.answer(accepted);
    setQuestion(undefined);
  }
  return (
    <Dialog.Root
      open={Boolean(question)}
      onOpenChange={(open) => !open && close(false)}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-background/80 backdrop-blur-sm" />
        <Dialog.Content
          role="alertdialog"
          onOpenAutoFocus={(e) => {
            e.preventDefault();
            accept.current?.focus();
          }}
          onCloseAutoFocus={(e) => {
            e.preventDefault();
            if (opener.current instanceof HTMLElement) opener.current.focus();
          }}
          className="fixed left-1/2 top-1/2 z-50 grid max-h-[92dvh] w-[min(92vw,425px)] -translate-x-1/2 -translate-y-1/2 gap-4 overflow-y-auto rounded-lg border bg-background p-6 shadow-lg"
        >
          <Dialog.Title className="text-lg font-semibold">
            {t("confirmDialog.title")}
          </Dialog.Title>
          <Dialog.Description className="whitespace-pre-line [overflow-wrap:anywhere]">
            {question?.message}
          </Dialog.Description>
          <div className="flex flex-col-reverse justify-end gap-2 sm:flex-row">
            <Button type="button" onClick={() => close(false)}>
              {t("cancel")}
            </Button>
            <Button
              ref={accept}
              type="button"
              variant="select"
              onClick={() => close(true)}
            >
              {t("confirmDialog.accept")}
            </Button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
