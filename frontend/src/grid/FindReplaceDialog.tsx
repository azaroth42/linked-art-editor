import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { type BatchSelector, type BatchView, useStageFindReplace } from "../api/hooks/batches.ts";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL, SELECT } from "../widgets/styles.ts";
import { GridDialog } from "./GridDialog.tsx";

/** A reference column the replacement can be limited to. */
export interface ReplaceColumn {
  path: string;
  label: string;
}

/** A reference the Grid shows, offered as "find". */
export interface KnownReference {
  id: string;
  type: string | null;
  label: string;
}

interface FindReplaceDialogProps {
  columns: readonly ReplaceColumn[];
  /** The references the loaded rows show (suggestions for "find"). */
  known: readonly KnownReference[];
  /** The selected rows (none: only "every record of the Grid" is offered). */
  selectedIds: readonly string[];
  /** Every record of the Grid (its URL). */
  gridSelector: BatchSelector;
  total: number;
  onStaged: (batch: BatchView) => void;
  onClose: () => void;
}

const ANYWHERE = "";

/**
 * Multi-row find-and-replace (Step 2.8): replace the references to one URI by another, in the
 * selected rows or in every record of the Grid, in one column or anywhere in the record. It is
 * staged (`POST /api/batches/find-replace`) and reviewed before anything is written.
 */
export function FindReplaceDialog({
  columns,
  known,
  selectedIds,
  gridSelector,
  total,
  onStaged,
  onClose,
}: FindReplaceDialogProps) {
  const { t } = useTranslation("grid");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const stage = useStageFindReplace();
  const [scope, setScope] = useState<"selected" | "all">(
    selectedIds.length > 0 ? "selected" : "all",
  );
  const [path, setPath] = useState(columns[0]?.path ?? ANYWHERE);
  const [oldUri, setOldUri] = useState("");
  const [newUri, setNewUri] = useState("");
  const [newLabel, setNewLabel] = useState("");
  const found = known.find((reference) => reference.id === oldUri.trim()) ?? null;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const selector: BatchSelector =
      scope === "selected" ? { ids: [...selectedIds], uses: false } : gridSelector;
    stage.mutate(
      {
        selector,
        path: path === ANYWHERE ? null : path,
        old_uri: oldUri.trim(),
        new_uri: newUri.trim(),
        new_type: found?.type ?? null,
        new_label: newLabel.trim() === "" ? null : newLabel.trim(),
        kind: "find_replace",
      },
      { onSuccess: onStaged },
    );
  };

  return (
    <GridDialog title={t("replace.title")} busy={stage.isPending} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-3">
        <fieldset className="flex flex-col gap-1">
          <legend className="font-medium text-slate-900">{t("replace.scope")}</legend>
          <label className="inline-flex min-h-6 items-center gap-2">
            <input
              type="radio"
              name={`${ids}-scope`}
              className="size-4"
              disabled={selectedIds.length === 0}
              checked={scope === "selected"}
              onChange={() => setScope("selected")}
            />
            {t("replace.scope_selected", { count: selectedIds.length })}
          </label>
          <label className="inline-flex min-h-6 items-center gap-2">
            <input
              type="radio"
              name={`${ids}-scope`}
              className="size-4"
              checked={scope === "all"}
              onChange={() => setScope("all")}
            />
            {t("replace.scope_all", { count: total })}
          </label>
        </fieldset>
        <div className={FIELD}>
          <label htmlFor={`${ids}-path`} className={LABEL}>
            {t("replace.column")}
          </label>
          <select
            id={`${ids}-path`}
            className={SELECT}
            value={path}
            onChange={(event) => setPath(event.target.value)}
          >
            {columns.map((column) => (
              <option key={column.path} value={column.path}>
                {column.label}
              </option>
            ))}
            <option value={ANYWHERE}>{t("replace.anywhere")}</option>
          </select>
        </div>
        <div className={FIELD}>
          <label htmlFor={`${ids}-old`} className={LABEL}>
            {t("replace.find")}
          </label>
          <input
            id={`${ids}-old`}
            className={INPUT}
            type="url"
            required
            list={`${ids}-known`}
            value={oldUri}
            aria-describedby={`${ids}-old-help`}
            onChange={(event) => setOldUri(event.target.value)}
          />
          <datalist id={`${ids}-known`}>
            {known.map((reference) => (
              <option key={reference.id} value={reference.id}>
                {reference.label}
              </option>
            ))}
          </datalist>
          <p id={`${ids}-old-help`} className={HELP}>
            {found === null ? t("replace.find_help") : t("replace.found", { label: found.label })}
          </p>
        </div>
        <div className={FIELD}>
          <label htmlFor={`${ids}-new`} className={LABEL}>
            {t("replace.with")}
          </label>
          <input
            id={`${ids}-new`}
            className={INPUT}
            type="url"
            required
            value={newUri}
            onChange={(event) => setNewUri(event.target.value)}
          />
        </div>
        <div className={FIELD}>
          <label htmlFor={`${ids}-label`} className={LABEL}>
            {t("replace.label")}
          </label>
          <input
            id={`${ids}-label`}
            className={INPUT}
            value={newLabel}
            onChange={(event) => setNewLabel(event.target.value)}
          />
        </div>
        {stage.error !== null && (
          <p className={ERROR}>{errorMessage(stage.error) ?? t("replace.failed")}</p>
        )}
        <div className="flex flex-wrap gap-2">
          <button type="submit" className={PRIMARY_BUTTON} disabled={stage.isPending}>
            {t("replace.stage")}
          </button>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={stage.isPending}
            onClick={onClose}
          >
            {t("replace.cancel")}
          </button>
        </div>
      </form>
    </GridDialog>
  );
}
