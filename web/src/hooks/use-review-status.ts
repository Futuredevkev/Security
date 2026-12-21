import axios from "axios";
import { useCallback, useRef } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

type ReviewResult = { success: boolean; confirmed?: boolean };

export default function useReviewStatus() {
  const { t } = useTranslation(["views/events"]);
  const pending = useRef(new Set<string>());

  return useCallback(
    async (ids: string[], reviewed = true) => {
      if (!ids.length || ids.some((id) => pending.current.has(id)))
        return false;

      ids.forEach((id) => pending.current.add(id));
      let confirmed = false;
      try {
        const { data } = await axios.post<ReviewResult>(
          "reviews/viewed",
          { ids, reviewed },
          { timeout: 15000 },
        );
        // Older servers also returned success for missing segments.
        confirmed = data?.success === true && data.confirmed === true;
      } catch (error) {
        if (!axios.isAxiosError(error)) throw error;
      } finally {
        ids.forEach((id) => pending.current.delete(id));
      }

      if (!confirmed) {
        toast.error(t("reviewStatusUnconfirmed"), {
          position: "top-center",
          id: "review-status",
        });
        return false;
      }
      toast.dismiss("review-status");
      return true;
    },
    [t],
  );
}
