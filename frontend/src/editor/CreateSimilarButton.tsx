import { useId } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { useCloneRecord } from "../api/hooks/templates.ts";
import { SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { editorPath } from "./links.ts";

/**
 * "Create similar" in the record header (Step 2.10; `POST /api/records/{id}/clone`), for users
 * who may edit drafts, on a record that has been published: a new record starts as a copy of the
 * published version, with new node IRIs and without its unique identifiers (accession and
 * system numbers), and opens in the editor. The record on screen and its draft are not touched.
 */
export function CreateSimilarButton({ recordId }: { recordId: string }) {
  const { t } = useTranslation(["editor", "errors"]);
  const navigate = useNavigate();
  const errorMessage = useErrorMessage();
  const clone = useCloneRecord(recordId);
  const helpId = useId();
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        className={SECONDARY_BUTTON}
        aria-describedby={helpId}
        disabled={clone.isPending}
        onClick={() =>
          clone.mutate(undefined, {
            onSuccess: (created) => void navigate(editorPath(created.id)),
          })
        }
      >
        {t("editor:create_similar.button")}
      </button>
      <span id={helpId} className="sr-only">
        {t("editor:create_similar.help")}
      </span>
      {clone.isPending && <p className="text-slate-700">{t("editor:create_similar.pending")}</p>}
      {clone.isError && (
        <p role="alert" className="text-red-800">
          {errorMessage(clone.error) ?? t("editor:create_similar.failed")}
        </p>
      )}
    </div>
  );
}
