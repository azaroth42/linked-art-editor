import { useState } from "react";
import { useTranslation } from "react-i18next";

import { SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR } from "../widgets/styles.ts";
import { type SidecarDataset, useUnloadSidecar } from "./useSidecars.ts";

/**
 * "Unload" for one sidecar dataset, asked twice: the first press shows what will go (its
 * entities' labels and its graph) with Confirm and Cancel.
 */
export function SidecarUnload({ dataset }: { dataset: SidecarDataset }) {
  const { t } = useTranslation("admin");
  const errorMessage = useErrorMessage();
  const [confirming, setConfirming] = useState(false);
  const unloader = useUnloadSidecar();
  const name = t(`sidecars.dataset.${dataset.id}`, { defaultValue: dataset.id });

  if (!confirming) {
    return (
      <>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={dataset.status === "loading" || dataset.status === "unloaded"}
          onClick={() => setConfirming(true)}
        >
          {t("sidecars.unload")}
        </button>
        {unloader.isError && (
          <p className={ERROR}>{errorMessage(unloader.error) ?? t("sidecars.unload_failed")}</p>
        )}
      </>
    );
  }
  return (
    <div className="flex flex-col gap-2 rounded-control border border-danger-line bg-danger-tint p-3">
      <p className="text-sm">{t("sidecars.unload_confirm", { dataset: name })}</p>
      <div className="flex gap-2">
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={unloader.isPending}
          onClick={() => unloader.mutate(dataset.id, { onSettled: () => setConfirming(false) })}
        >
          {t("sidecars.unload_yes")}
        </button>
        <button type="button" className={SECONDARY_BUTTON} onClick={() => setConfirming(false)}>
          {t("sidecars.cancel")}
        </button>
      </div>
    </div>
  );
}
