import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../api/client.ts";
import { type DeleteResult, useDeleteRecord } from "../api/hooks/curation.ts";
import { DESTRUCTIVE_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ConfirmDialog } from "./ConfirmDialog.tsx";

/** The server refused: published records or Value Sets refer to the record. */
export const REFERENCED = "LAE-REC-007";
/** The draft on screen is no longer the record's (published or discarded meanwhile). */
export const DRAFT_SUPERSEDED = "LAE-CRDT-007";

interface DeleteButtonProps {
  recordId: string;
  /** Epoch of the draft on screen: the draft the delete discards (`null`: unknown). */
  draftEpoch: number | null;
  disabled: boolean;
  /** Called before the request: the draft's epoch is about to end on purpose. */
  onStart: () => void;
  onDeleted: (result: DeleteResult) => void;
  /** 409 `LAE-REC-007`, with its localized message: show it with the Backlinks panel open. */
  onReferenced: (message: string) => void;
  /** 409 `LAE-CRDT-007`: the draft was replaced meanwhile (the stale-draft dialog). */
  onSuperseded: () => void;
  /** Called when the request failed (nothing was deleted). */
  onFailed: () => void;
}

/**
 * "Delete record" for users with `delete`, on a record that has been published (Step 2.5;
 * `DELETE /api/records/{id}?draft_epoch=N`). A confirmation dialog first. A refusal because other
 * records refer to this one closes the dialog and hands the message to the page, which shows it
 * with the Backlinks panel expanded and reloaded; a replaced draft opens the stale-draft dialog;
 * any other failure is shown in the dialog.
 */
export function DeleteButton({
  recordId,
  draftEpoch,
  disabled,
  onStart,
  onDeleted,
  onReferenced,
  onSuperseded,
  onFailed,
}: DeleteButtonProps) {
  // The dialog's error messages load with the button, so opening it never suspends.
  const { t } = useTranslation(["editor", "errors"]);
  const [confirming, setConfirming] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);
  const close = () => {
    setConfirming(false);
    opener.current?.focus();
  };
  return (
    <>
      <button
        ref={opener}
        type="button"
        className={DESTRUCTIVE_BUTTON}
        disabled={disabled}
        onClick={() => setConfirming(true)}
      >
        {t("editor:delete.button")}
      </button>
      {confirming && (
        <ConfirmDelete
          recordId={recordId}
          draftEpoch={draftEpoch}
          onCancel={close}
          onStart={onStart}
          onDeleted={(result) => {
            setConfirming(false);
            onDeleted(result);
          }}
          onReferenced={(message) => {
            setConfirming(false);
            onReferenced(message);
          }}
          onSuperseded={() => {
            setConfirming(false);
            onSuperseded();
          }}
          onFailed={onFailed}
        />
      )}
    </>
  );
}

function ConfirmDelete({
  recordId,
  draftEpoch,
  onCancel,
  onStart,
  onDeleted,
  onReferenced,
  onSuperseded,
  onFailed,
}: Omit<DeleteButtonProps, "disabled"> & { onCancel: () => void }) {
  const { t } = useTranslation("editor");
  const errorMessage = useErrorMessage();
  const remove = useDeleteRecord(recordId);
  const confirm = () => {
    onStart();
    remove.mutate(draftEpoch, {
      onSuccess: (result) => onDeleted(result),
      onError: (error) => {
        onFailed();
        if (error instanceof ApiError && error.code === REFERENCED) {
          onReferenced(errorMessage(error) ?? t("delete.failed"));
        } else if (error instanceof ApiError && error.code === DRAFT_SUPERSEDED) {
          onSuperseded();
        }
      },
    });
  };
  return (
    <ConfirmDialog
      title={t("delete.title")}
      body={t("delete.body")}
      confirmLabel={t("delete.confirm")}
      cancelLabel={t("delete.cancel")}
      pending={remove.isPending}
      error={remove.error === null ? null : (errorMessage(remove.error) ?? t("delete.failed"))}
      onConfirm={confirm}
      onCancel={onCancel}
    />
  );
}
