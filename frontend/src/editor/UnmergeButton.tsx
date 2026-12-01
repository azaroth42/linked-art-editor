import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../api/client.ts";
import {
  type MergeBatchSummary,
  type UnmergeResult,
  useMergeBatches,
  useUnmerge,
} from "../api/hooks/merge.ts";
import { SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ConfirmDialog } from "./ConfirmDialog.tsx";

/** The target was edited after the merge: undoing it also undoes those edits. */
export const TARGET_EDITED = "LAE-MERGE-014";

interface UnmergeButtonProps {
  /** The record on screen; the button shows when a merge into it has not been undone. */
  recordId: string;
  disabled: boolean;
  /** Called before the unmerge: the record's draft epoch is about to end on purpose. */
  onStart: () => void;
  onUnmerged: (result: UnmergeResult) => void;
  /** Called when the request failed (nothing was undone). */
  onFailed: () => void;
}

/** The latest merge into `recordId` that has not been undone (batches come newest first). */
export function undoableBatch(
  batches: readonly MergeBatchSummary[] | undefined,
  recordId: string,
): MergeBatchSummary | null {
  return (
    batches?.find((batch) => batch.target_record_id === recordId && batch.reverted_at === null) ??
    null
  );
}

/**
 * "Undo merge" on the header of a record another one was merged into (Step 2.6; users with
 * `unmerge`). The dialog first previews the unmerge (`?plan=1`: what would be restored, what
 * would be left as it is); the option to undo the record's own edits since the merge is offered
 * only once the server has answered 409 `LAE-MERGE-014`.
 */
export function UnmergeButton({
  recordId,
  disabled,
  onStart,
  onUnmerged,
  onFailed,
}: UnmergeButtonProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const batches = useMergeBatches(recordId);
  const batch = undoableBatch(batches.data, recordId);
  const [confirming, setConfirming] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  if (batch === null) {
    return null;
  }
  const close = () => {
    setConfirming(false);
    opener.current?.focus();
  };
  return (
    <>
      <button
        ref={opener}
        type="button"
        className={SECONDARY_BUTTON}
        disabled={disabled}
        onClick={() => setConfirming(true)}
      >
        {t("unmerge.button")}
      </button>
      {confirming && (
        <ConfirmUnmerge
          batch={batch}
          onCancel={close}
          onStart={onStart}
          onFailed={onFailed}
          onUnmerged={(result) => {
            setConfirming(false);
            void batches.refetch();
            onUnmerged(result);
          }}
        />
      )}
    </>
  );
}

function ConfirmUnmerge({
  batch,
  onCancel,
  onStart,
  onFailed,
  onUnmerged,
}: {
  batch: MergeBatchSummary;
  onCancel: () => void;
  onStart: () => void;
  onFailed: () => void;
  onUnmerged: (result: UnmergeResult) => void;
}) {
  const { t } = useTranslation("editor");
  const errorMessage = useErrorMessage();
  const previewing = useUnmerge(batch.id);
  const undoing = useUnmerge(batch.id);
  const [discard, setDiscard] = useState(false);
  const discardId = useId();
  const { mutate: preview } = previewing;
  useEffect(() => {
    preview({ plan: true, discardTargetEdits: discard });
  }, [preview, discard]);
  // Once the server said the target was edited, the option stays on screen.
  const [edited, setEdited] = useState(false);
  const answered = [previewing.error, undoing.error].some(
    (error) => error instanceof ApiError && error.code === TARGET_EDITED,
  );
  useEffect(() => {
    if (answered) {
      setEdited(true);
    }
  }, [answered]);
  const shown = previewing.isError ? undefined : previewing.data;
  const failure = undoing.error ?? (edited && discard ? null : previewing.error);
  const confirm = () => {
    onStart();
    undoing.mutate(
      { plan: false, discardTargetEdits: discard },
      { onSuccess: onUnmerged, onError: onFailed },
    );
  };
  return (
    <ConfirmDialog
      title={t("unmerge.title")}
      body={t("unmerge.body", { source: batch.source_uri })}
      confirmLabel={t("unmerge.confirm")}
      cancelLabel={t("unmerge.cancel")}
      pending={undoing.isPending}
      confirmDisabled={shown === undefined || previewing.isPending}
      error={failure === null ? null : (errorMessage(failure) ?? t("unmerge.failed"))}
      onConfirm={confirm}
      onCancel={onCancel}
    >
      {shown !== undefined && (
        <p className="mb-4 text-slate-700" data-testid="unmerge-preview">
          {t("unmerge.preview", { restored: shown.restored.length, left: shown.left.length })}
        </p>
      )}
      {edited && (
        <div className="mb-4 flex items-start gap-2">
          <input
            id={discardId}
            type="checkbox"
            className="mt-1 min-h-6 min-w-6"
            checked={discard}
            onChange={(event) => setDiscard(event.target.checked)}
          />
          <label htmlFor={discardId} className="text-slate-900">
            {t("unmerge.discard_target_edits")}
          </label>
        </div>
      )}
    </ConfirmDialog>
  );
}
