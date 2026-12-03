import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { PRIMARY_BUTTON } from "../app/styles.ts";

/** How long Reload waits for the local copy to be deleted (another tab can hold it open). */
export const DISCARD_WAIT_MS = 3000;

export interface UnprojectableUpdateDialogProps {
  /** `RecordSession.whenLocalCopyDiscarded`: the epoch's IndexedDB store is gone. */
  whenLocalCopyDiscarded: () => Promise<void>;
  onReload: () => void;
}

/**
 * Blocking dialog `editor.unprojectable_update` (close code 4422, issue #215): the server refused
 * a change from this browser because the draft would no longer project to JSON-LD. Nothing of it
 * was saved, but this browser's document contains it, so the session deletes its local copy and
 * "Reload" continues from the server's draft once that is done, or after
 * {@link DISCARD_WAIT_MS} if the deletion is held up. Unsent changes are lost.
 */
export function UnprojectableUpdateDialog({
  whenLocalCopyDiscarded,
  onReload,
}: UnprojectableUpdateDialogProps) {
  const { t } = useTranslation("editor");
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const bodyId = useId();
  const [reloading, setReloading] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    if (dialog === null) {
      return undefined;
    }
    const open = () => {
      if (dialog.open) {
        return;
      }
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    };
    open();
    // Blocking: Escape must not dismiss it; if the browser closes it anyway, show it again.
    const keepOpen = (event: Event) => {
      event.preventDefault();
      open();
    };
    dialog.addEventListener("cancel", keepOpen);
    dialog.addEventListener("close", open);
    return () => {
      dialog.removeEventListener("cancel", keepOpen);
      dialog.removeEventListener("close", open);
    };
  }, []);

  const reload = () => {
    if (reloading) {
      return;
    }
    setReloading(true);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const waited = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, DISCARD_WAIT_MS);
    });
    const discarded = whenLocalCopyDiscarded().catch(() => undefined);
    void Promise.race([discarded, waited]).then(() => {
      clearTimeout(timer);
      onReload();
    });
  };

  // showModal() moves focus to the dialog's first focusable element, the Reload button.
  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      aria-describedby={bodyId}
      className="m-auto max-w-md rounded-lg p-6 shadow-xl backdrop:bg-slate-900/50"
    >
      <h2 id={titleId} className="mb-2 text-xl font-semibold text-slate-900">
        {t("unprojectable_update.title")}
      </h2>
      <p id={bodyId} className="mb-4 text-slate-700">
        {t("unprojectable_update.body")}
      </p>
      <button type="button" className={PRIMARY_BUTTON} disabled={reloading} onClick={reload}>
        {t("unprojectable_update.reload")}
      </button>
    </dialog>
  );
}
