import { baseUrl } from "@/api/baseUrl";
import { useFormattedTimestamp, use24HourTime } from "@/hooks/use-date-utils";
import { FrigateConfig } from "@/types/frigateConfig";
import { REVIEW_PADDING, ReviewSegment } from "@/types/review";
import { getIconForLabel } from "@/utils/iconUtil";
import { isDesktop, isIOS, isSafari } from "react-device-detect";
import useSWR, { mutate } from "swr";
import TimeAgo from "../dynamic/TimeAgo";
import { useCallback, useRef, useState } from "react";
import useImageLoaded from "@/hooks/use-image-loaded";
import ImageLoadingIndicator from "../indicators/ImageLoadingIndicator";
import { FaCompactDisc } from "react-icons/fa";
import { FaCircleCheck } from "react-icons/fa6";
import { HiTrash } from "react-icons/hi";
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from "../ui/context-menu";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../ui/alert-dialog";
import {
  Drawer,
  DrawerContent,
  DrawerTitle,
  DrawerTrigger,
} from "../ui/drawer";
import axios from "axios";
import useReviewStatus from "@/hooks/use-review-status";
import { toast } from "sonner";
import { useIsAdmin } from "@/hooks/use-is-admin";
import { Tooltip, TooltipContent, TooltipTrigger } from "../ui/tooltip";
import { Button, buttonVariants } from "../ui/button";
import { useTranslation } from "react-i18next";
import { cn } from "@/lib/utils";
import { LuCircle, LuEllipsis } from "react-icons/lu";
import { MdAutoAwesome } from "react-icons/md";
import { GenAISummaryDialog } from "../overlay/chip/GenAISummaryChip";
import { getTranslatedLabel } from "@/utils/i18n";
import { formatList } from "@/utils/stringUtil";

type ReviewCardProps = {
  event: ReviewSegment;
  activeReviewItem?: ReviewSegment;
  onClick?: () => void;
};
export default function ReviewCard({
  event,
  activeReviewItem,
  onClick,
}: ReviewCardProps) {
  const { t } = useTranslation(["components/dialog"]);
  const { data: config } = useSWR<FrigateConfig>("config");
  const [imgRef, imgLoaded, onImgLoad] = useImageLoaded();
  const is24Hour = use24HourTime(config);
  const formattedDate = useFormattedTimestamp(
    event.start_time,
    is24Hour
      ? t("time.formattedTimestampHourMinute.24hour", { ns: "common" })
      : t("time.formattedTimestampHourMinute.12hour", { ns: "common" }),
    config?.ui.timezone,
  );

  const [optionsOpen, setOptionsOpen] = useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const isAdmin = useIsAdmin();
  const skipConfirmation = useRef(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleted, setDeleted] = useState(false);
  const actionsLabel = t("recording.button.actionsAt", { time: formattedDate });
  const refreshReviews = useCallback(
    () =>
      mutate(
        (key) =>
          Array.isArray(key) &&
          (key[0] === "review" || key[0] === "review/summary"),
      ),
    [],
  );

  const submitReview = useReviewStatus();
  const onMarkAsReviewed = useCallback(async () => {
    if (!(await submitReview([event.id]))) return;
    setOptionsOpen(false);
    await refreshReviews();
  }, [event.id, submitReview, refreshReviews]);

  const onExport = useCallback(async () => {
    const endTime = event.end_time
      ? event.end_time + REVIEW_PADDING
      : Date.now() / 1000;

    const genAiTitle = event.data.metadata?.title?.trim();

    axios
      .post(
        `export/${event.camera}/start/${event.start_time - REVIEW_PADDING}/end/${endTime}`,
        {
          playback: "realtime",
          ...(genAiTitle ? { name: genAiTitle } : {}),
        },
      )
      .then((response) => {
        if (response.status < 300) {
          toast.success(t("export.toast.success"), {
            position: "top-center",
            action: (
              <a
                href={`${baseUrl}export`}
                target="_blank"
                rel="noopener noreferrer"
              >
                <Button>{t("export.toast.view")}</Button>
              </a>
            ),
          });
        }
      })
      .catch((error) => {
        const errorMessage =
          error.response?.data?.message ||
          error.message ||
          t("export.toast.error.unknown");
        toast.error(t("export.toast.error.failed", { error: errorMessage }), {
          position: "top-center",
        });
      });
    setOptionsOpen(false);
  }, [event, t]);

  const onDelete = useCallback(async () => {
    if (!isAdmin || deleting) return;
    setDeleting(true);
    try {
      const { data } = await axios.post<{ success: boolean }>(
        "reviews/delete",
        { ids: [event.id] },
      );
      if (data?.success !== true) {
        toast.error(t("recording.confirmDelete.unconfirmed"));
        return;
      }
      setDeleted(true);
      toast.success(t("recording.confirmDelete.toast.success"));
    } catch (error) {
      if (!axios.isAxiosError(error)) throw error;
      toast.error(t("recording.confirmDelete.unconfirmed"));
      return;
    } finally {
      setDeleting(false);
    }
    await refreshReviews();
  }, [event.id, isAdmin, deleting, refreshReviews, t]);

  const confirmDelete = () => {
    setOptionsOpen(false);
    setDeleteDialogOpen(true);
  };

  const getEventType = (text: string) => {
    if (event.data.sub_labels?.includes(text)) return "manual";
    if (event.data.audio.includes(text)) return "audio";
    return "object";
  };

  const content = (
    <div
      className={cn(
        "relative flex w-full flex-col gap-1.5",
        onClick && "cursor-pointer",
      )}
      onContextMenu={
        isDesktop
          ? undefined
          : (e) => {
              e.preventDefault();
              setOptionsOpen(true);
            }
      }
    >
      <ImageLoadingIndicator
        className="absolute inset-0"
        imgLoaded={imgLoaded}
      />
      <button
        disabled={!onClick}
        type="button"
        className="w-full rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-selected"
        ref={isDesktop ? trigger : undefined}
        aria-label={
          onClick
            ? t("recording.button.playAt", { time: formattedDate })
            : formattedDate
        }
        onClick={onClick}
      >
        <img
          alt=""
          ref={imgRef}
          className={cn(
            "size-full rounded-lg",
            activeReviewItem?.id == event.id &&
              "outline outline-[3px] -outline-offset-[2.8px] outline-selected duration-200",
            imgLoaded ? "visible" : "invisible",
          )}
          src={`${baseUrl}${event.thumb_path.replace("/media/frigate/", "")}`}
          loading={isSafari ? "eager" : "lazy"}
          style={
            isIOS
              ? {
                  WebkitUserSelect: "none",
                  WebkitTouchCallout: "none",
                }
              : undefined
          }
          draggable={false}
          onLoad={() => {
            onImgLoad();
          }}
        />
      </button>
      {!isDesktop && (
        <DrawerTrigger asChild>
          <Button
            type="button"
            ref={trigger}
            size="icon"
            className="absolute right-1 top-1"
            aria-label={actionsLabel}
          >
            <LuEllipsis />
          </Button>
        </DrawerTrigger>
      )}
      <div className="flex items-center justify-between" onClick={onClick}>
        <Tooltip>
          <TooltipTrigger asChild>
            <div className="flex items-center gap-2">
              <LuCircle
                className={cn(
                  "size-2",
                  event.severity == "alert"
                    ? "fill-severity_alert text-severity_alert"
                    : "fill-severity_detection text-severity_detection",
                )}
              />
              <div className="flex items-center gap-1">
                {event.data.objects.map((object, idx) => (
                  <div
                    key={`${object}-${idx}`}
                    className="rounded-full bg-muted-foreground p-1"
                  >
                    {getIconForLabel(object, "object", "size-3 text-white")}
                  </div>
                ))}
                {event.data.audio.map((audio, idx) => (
                  <div
                    key={`${audio}-${idx}`}
                    className="rounded-full bg-muted-foreground p-1"
                  >
                    {getIconForLabel(audio, "audio", "size-3 text-white")}
                  </div>
                ))}
              </div>
              <div className="font-extra-light text-xs">{formattedDate}</div>
            </div>
          </TooltipTrigger>
          <TooltipContent className="smart-capitalize">
            {formatList(
              [
                ...new Set([
                  ...(event.data.objects || []),
                  ...(event.data.sub_labels || []),
                  ...(event.data.audio || []),
                ]),
              ]
                .filter(
                  (item) => item !== undefined && !item.includes("-verified"),
                )
                .map((text) => getTranslatedLabel(text, getEventType(text)))
                .sort(),
            )}
          </TooltipContent>
        </Tooltip>
        <TimeAgo
          className="text-xs text-muted-foreground"
          time={event.start_time * 1000}
          dense
        />
      </div>
      {event.data.metadata?.title && (
        <GenAISummaryDialog review={event}>
          <div className="flex items-center gap-1.5 rounded bg-secondary/50 hover:underline">
            <MdAutoAwesome className="size-3 shrink-0 text-primary" />
            <span className="truncate text-xs text-primary">
              {event.data.metadata.title}
            </span>
          </div>
        </GenAISummaryDialog>
      )}
    </div>
  );

  if (deleted) return null;

  const actions = [
    { label: t("recording.button.export"), icon: FaCompactDisc, run: onExport },
    ...(!event.has_been_reviewed
      ? [
          {
            label: t("recording.button.markAsReviewed"),
            icon: FaCircleCheck,
            run: onMarkAsReviewed,
          },
        ]
      : []),
    ...(isAdmin
      ? [
          {
            label: t("button.delete", { ns: "common" }),
            icon: HiTrash,
            run: confirmDelete,
          },
        ]
      : []),
  ];

  return (
    <>
      {isAdmin && (
        <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
          <AlertDialogContent
            onCloseAutoFocus={(e) => {
              e.preventDefault();
              trigger.current?.focus();
            }}
          >
            <AlertDialogHeader>
              <AlertDialogTitle>
                {t("recording.confirmDelete.title")}
              </AlertDialogTitle>
            </AlertDialogHeader>
            <AlertDialogDescription>
              {t("recording.confirmDelete.footage")}
            </AlertDialogDescription>
            <AlertDialogFooter>
              <AlertDialogCancel>
                {t("button.cancel", { ns: "common" })}
              </AlertDialogCancel>
              <AlertDialogAction
                className={buttonVariants({ variant: "destructive" })}
                disabled={deleting}
                onClick={onDelete}
              >
                {t("button.delete", { ns: "common" })}
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      )}
      {isDesktop ? (
        <ContextMenu>
          <ContextMenuTrigger asChild>{content}</ContextMenuTrigger>
          <ContextMenuContent>
            {actions.map(({ label, icon: Icon, run }) => (
              <ContextMenuItem
                key={label}
                className="cursor-pointer gap-2 p-3"
                disabled={run === confirmDelete && deleting}
                onClick={(e) => {
                  // Only an explicit Shift-click bypasses the confirmation.
                  // Shift+F10 and keyboard selection must still prompt.
                  skipConfirmation.current =
                    run === confirmDelete && e.shiftKey && e.detail > 0;
                }}
                onSelect={() => {
                  if (skipConfirmation.current && run === confirmDelete)
                    void onDelete();
                  else void run();
                  skipConfirmation.current = false;
                }}
              >
                <Icon className="text-secondary-foreground" />
                {label}
              </ContextMenuItem>
            ))}
          </ContextMenuContent>
        </ContextMenu>
      ) : (
        <Drawer open={optionsOpen} onOpenChange={setOptionsOpen}>
          {content}
          <DrawerContent aria-describedby={undefined} className="gap-1 p-3">
            <DrawerTitle className="p-2">{actionsLabel}</DrawerTitle>
            {actions.map(({ label, icon: Icon, run }) => (
              <Button
                type="button"
                key={label}
                variant="ghost"
                className="h-auto min-h-11 justify-start gap-2 whitespace-normal text-left"
                disabled={run === confirmDelete && deleting}
                onClick={run}
              >
                <Icon className="shrink-0 text-secondary-foreground" />
                {label}
              </Button>
            ))}
          </DrawerContent>
        </Drawer>
      )}
    </>
  );
}
