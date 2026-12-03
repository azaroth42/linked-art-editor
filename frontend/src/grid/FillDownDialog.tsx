import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { type BatchView, useStageFillDown } from "../api/hooks/batches.ts";
import type { ProfileSlot } from "../api/hooks/editing.ts";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { useSlotText } from "../widgets/environment.ts";
import { ERROR, HELP } from "../widgets/styles.ts";
import type { Reference } from "../widgets/vocab.ts";
import { GridDialog } from "./GridDialog.tsx";

/** One reference of the source cell, as the Grid shows it. */
export interface FillValue {
  reference: Reference;
  label: string;
}

interface FillDownDialogProps {
  slot: ProfileSlot;
  /** The source cell's references (at least one). */
  values: FillValue[];
  /** The rows to fill: record id → the references their cell has now. */
  targets: ReadonlyMap<string, readonly string[]>;
  onStaged: (batch: BatchView) => void;
  onClose: () => void;
}

/** The type a reference of `slot` is written with when the cell did not say. */
function referenceType(reference: Reference, slot: ProfileSlot): string | null {
  return reference.type ?? (slot.widget === "classification" ? "Type" : null);
}

/**
 * Fill-down (Step 2.8): copy a value of one cell to the selected rows. The value is added to the
 * column's property in each row, or replaces what the rows have there when asked. Nothing is
 * written here: the fill-down is staged as a batch edit (`POST /api/batches/fill-down`) and the
 * review dialog commits it.
 */
export function FillDownDialog({ slot, values, targets, onStaged, onClose }: FillDownDialogProps) {
  const { t } = useTranslation("grid");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const { label: column } = useSlotText(slot);
  const [chosen, setChosen] = useState(0);
  const [replace, setReplace] = useState(false);
  const stage = useStageFillDown();
  const value = values[chosen] ?? values[0];
  const type = value === undefined ? null : referenceType(value.reference, slot);

  const submit = () => {
    if (value === undefined || type === null) {
      return;
    }
    const shown = new Set<string>();
    if (replace) {
      for (const uris of targets.values()) {
        uris.forEach((uri) => shown.add(uri));
      }
    }
    stage.mutate(
      {
        record_ids: [...targets.keys()],
        path: slot.path,
        value: { id: value.reference.id, type, label: value.label },
        replace: [...shown],
      },
      { onSuccess: onStaged },
    );
  };

  return (
    <GridDialog title={t("fill.title", { column })} busy={stage.isPending} onClose={onClose}>
      <p className="text-slate-800">{t("fill.body", { count: targets.size })}</p>
      {values.length > 1 && (
        <fieldset className="flex flex-col gap-1">
          <legend className="font-medium text-slate-900">{t("fill.value")}</legend>
          {values.map((item, index) => (
            <label key={item.reference.id} className="inline-flex min-h-6 items-center gap-2">
              <input
                type="radio"
                name={`${ids}-value`}
                className="size-4"
                checked={index === chosen}
                onChange={() => setChosen(index)}
              />
              {item.label}
            </label>
          ))}
        </fieldset>
      )}
      {values.length === 1 && value !== undefined && (
        <p className="text-slate-900" data-testid="fill-value">
          {t("fill.single", { value: value.label })}
        </p>
      )}
      <label className="inline-flex min-h-6 items-center gap-2">
        <input
          type="checkbox"
          className="size-4"
          checked={replace}
          aria-describedby={`${ids}-replace`}
          onChange={(event) => setReplace(event.target.checked)}
        />
        {t("fill.replace")}
      </label>
      <p id={`${ids}-replace`} className={HELP}>
        {t("fill.replace_help")}
      </p>
      {type === null && <p className={ERROR}>{t("fill.no_type")}</p>}
      {stage.error !== null && (
        <p className={ERROR}>{errorMessage(stage.error) ?? t("fill.failed")}</p>
      )}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={PRIMARY_BUTTON}
          disabled={stage.isPending || type === null || targets.size === 0}
          onClick={submit}
        >
          {t("fill.stage")}
        </button>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={stage.isPending}
          onClick={onClose}
        >
          {t("fill.cancel")}
        </button>
      </div>
    </GridDialog>
  );
}
