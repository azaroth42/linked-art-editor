import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { type HeldValue, removeReference, valuesAt } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { ReferenceList } from "./ReferenceList.tsx";
import { HELP } from "./styles.ts";
import type { Reference } from "./vocab.ts";

interface OtherReferencesProps {
  /** The label of the control that shows one of the values. */
  label: string;
  base: YMap | null;
  property: string;
  /** Which values the control itself shows (or that go without saying). */
  exclude: (value: HeldValue, position: number, values: readonly HeldValue[]) => boolean;
  /** As in `ReferenceList`. */
  nameFor?: ((reference: Reference) => string | null) | null;
  /** Called inside the transaction that removed a value. */
  afterRemove?: (() => void) | null;
}

/**
 * The values of a property that a control for one value (a select, a web address field) does not
 * show, each with a remove button. Nothing when there are none, which is usual.
 */
export function OtherReferences({
  label,
  base,
  property,
  exclude,
  nameFor = null,
  afterRemove = null,
}: OtherReferencesProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { json } = useYPath(env.doc, property, { base });
  // `json` changes whenever the values do.
  const values = useMemo(
    () => (json.length === 0 ? [] : valuesAt(env.doc, property, base)),
    [env.doc, property, base, json],
  );
  const others = values.filter((value, position) => !exclude(value, position, values));
  if (others.length === 0) {
    return null;
  }
  const heading = t("widgets.reference.also", { label });
  return (
    <div className="flex flex-col gap-1">
      <p className={HELP}>{heading}</p>
      <ReferenceList
        label={heading}
        values={others}
        disabled={env.disabled}
        nameFor={nameFor}
        showClass={false}
        onRemove={(key) =>
          env.doc.transact(() => {
            removeReference(env.doc, property, key, { base, origin: env.origin });
            afterRemove?.();
          }, env.origin)
        }
      />
    </div>
  );
}
