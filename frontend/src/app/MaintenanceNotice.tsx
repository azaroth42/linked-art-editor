import { useState } from "react";
import { useTranslation } from "react-i18next";

import { SECONDARY_BUTTON } from "./styles.ts";
import { bannerText, type MaintenanceStatus } from "./useSystemChannel.ts";

/**
 * The notice every signed-in editor sees while an administrator has set a maintenance banner or
 * turned maintenance mode on (Phase 2 Step 2.17): a live region at the top of every page, in
 * the UI language when the banner has it. Dismissing hides the current notice; a changed one is
 * shown again.
 */
export function MaintenanceNotice({ status }: { status: MaintenanceStatus | null }) {
  const { t, i18n } = useTranslation("common");
  const [dismissed, setDismissed] = useState<string | null>(null);
  const text = status === null ? null : bannerText(status.banner, i18n.language);
  const mode = status?.maintenanceMode === true;
  const key = JSON.stringify([mode, text]);
  const shown = (mode || text !== null) && dismissed !== key;

  return (
    <div role="status" aria-live="polite" className="contents">
      {shown && (
        <div
          className="border-b border-warning-line bg-warning-tint text-ink"
          data-testid="maintenance-notice"
        >
          <div className="mx-auto flex max-w-[90rem] flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2 sm:px-6">
            <p className="flex-1">
              {mode && <strong className="font-semibold">{t("maintenance.on")} </strong>}
              {text}
            </p>
            <button type="button" className={SECONDARY_BUTTON} onClick={() => setDismissed(key)}>
              {t("maintenance.dismiss")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
