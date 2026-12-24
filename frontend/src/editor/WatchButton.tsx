import { useTranslation } from "react-i18next";

import { type WatchKind, useSetWatching, useWatching } from "../api/hooks/collab.ts";
import { SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";

/**
 * The record header's "Watch" toggle (Step 2.9): pressed while the user watches the
 * record (or, with `kind="set"`, the Set). Watchers are notified of publishes, deletes, merges,
 * batch edits and new drafts of what they watch.
 */
export function WatchButton({ kind = "record", id }: { kind?: WatchKind; id: string }) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const watching = useWatching(kind, id);
  const change = useSetWatching(kind, id);
  const on = watching.data === true;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        className={`${SECONDARY_BUTTON} aria-pressed:border-accent aria-pressed:bg-accent-tint-strong aria-pressed:text-accent`}
        aria-pressed={on}
        disabled={!watching.isSuccess || change.isPending}
        onClick={() => change.mutate(!on)}
        data-testid="watch-toggle"
      >
        {t("editor:watch.watch")}
      </button>
      {change.isError && (
        <p role="alert" className="text-danger">
          {errorMessage(change.error) ?? t("editor:watch.failed")}
        </p>
      )}
    </div>
  );
}
