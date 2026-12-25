import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { type BatchView, useStageFindReplace } from "../../api/hooks/batches.ts";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "../../app/styles.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { GridDialog } from "../../grid/GridDialog.tsx";
import { ERROR, FIELD, HELP, INPUT, LABEL, SELECT } from "../../widgets/styles.ts";

/** A term as the dialog shows it. */
interface ShownTerm {
  uri: string;
  title: string;
}

/** A term the replacement can be. */
export interface ReplacementTerm extends ShownTerm {
  /** What the batch stores as its label: not chosen by the reader's languages, as the title is. */
  label: string;
}

interface ReplaceTermDialogProps {
  /** The term to replace. */
  term: ShownTerm;
  /** The Value Set's other terms, offered as the replacement. */
  others: readonly ReplacementTerm[];
  onStaged: (batch: BatchView) => void;
  onClose: () => void;
}

const OTHER = "";

/**
 * **Replace Across Records** of the Vocabulary Manager (Step 2.8): pick the term that replaces
 * this one (another term of the Value Set, or any URI), then stage a `vocab_migrate` batch over
 * every published record that refers to the term (`POST /api/batches/find-replace` with the
 * `uses` selector). The review dialog shows the records before anything is written.
 */
export function ReplaceTermDialog({ term, others, onStaged, onClose }: ReplaceTermDialogProps) {
  const { t } = useTranslation("vocab_admin");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const stage = useStageFindReplace();
  const [choice, setChoice] = useState(others[0]?.uri ?? OTHER);
  const [typed, setTyped] = useState("");
  const replacement = choice === OTHER ? typed.trim() : choice;
  const label = others.find((other) => other.uri === choice)?.label ?? null;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    stage.mutate(
      {
        selector: { uses: true },
        path: null,
        old_uri: term.uri,
        new_uri: replacement,
        new_label: label,
        kind: "vocab_migrate",
      },
      { onSuccess: onStaged },
    );
  };

  return (
    <GridDialog
      title={t("terms.replace_title", { label: term.title })}
      busy={stage.isPending}
      onClose={onClose}
    >
      <form onSubmit={submit} className="flex flex-col gap-3">
        <p className="text-ink">{t("terms.replace_body")}</p>
        <div className={FIELD}>
          <label htmlFor={`${ids}-term`} className={LABEL}>
            {t("terms.replace_with")}
          </label>
          <select
            id={`${ids}-term`}
            className={SELECT}
            value={choice}
            onChange={(event) => setChoice(event.target.value)}
          >
            {others.map((other) => (
              <option key={other.uri} value={other.uri}>
                {other.title}
              </option>
            ))}
            <option value={OTHER}>{t("terms.replace_other")}</option>
          </select>
        </div>
        {choice === OTHER && (
          <div className={FIELD}>
            <label htmlFor={`${ids}-uri`} className={LABEL}>
              {t("terms.replace_uri")}
            </label>
            <input
              id={`${ids}-uri`}
              type="url"
              required
              className={INPUT}
              value={typed}
              onChange={(event) => setTyped(event.target.value)}
            />
          </div>
        )}
        <p className={HELP}>{t("terms.replace_review")}</p>
        {stage.error !== null && (
          <p className={ERROR}>{errorMessage(stage.error) ?? t("terms.replace_failed")}</p>
        )}
        <div className="flex flex-wrap gap-2">
          <button
            type="submit"
            className={PRIMARY_BUTTON}
            disabled={stage.isPending || replacement === ""}
          >
            {t("terms.replace_stage")}
          </button>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={stage.isPending}
            onClick={onClose}
          >
            {t("terms.replace_cancel")}
          </button>
        </div>
      </form>
    </GridDialog>
  );
}
