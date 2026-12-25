import axios from "axios";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { toast } from "sonner";

export default function useReviewDeletion() {
  const { t } = useTranslation(["components/dialog"]);
  const pending = useRef(false);
  const [deleting, setDeleting] = useState(false);
  const deleteReviews = async (ids: string[]) => {
    if (!ids.length || pending.current) return false;
    pending.current = true;
    setDeleting(true);
    let success = false;
    try {
      const { data } = await axios.post<{ success: boolean }>(
        "reviews/delete",
        { ids },
        { timeout: 15000 },
      );
      success = data?.success === true;
    } catch (error) {
      if (!axios.isAxiosError(error)) throw error;
    } finally {
      pending.current = false;
      setDeleting(false);
    }
    if (success)
      toast.success(t("recording.confirmDelete.toast.success"), {
        position: "top-center",
      });
    else
      toast.error(t("recording.confirmDelete.unconfirmed"), {
        position: "top-center",
      });
    return success;
  };
  return { deleting, deleteReviews };
}
