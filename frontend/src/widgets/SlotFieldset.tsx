import { type ReactNode, useEffect, useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import { HELP, SLOT, SLOT_LEGEND, SMALL_BUTTON } from "./styles.ts";

interface SlotFieldsetProps {
  label: string;
  help: string;
  required: boolean;
  /** Adds an entry; no button when `null`. */
  onAdd?: (() => void) | null;
  /** The add button's text; default "Add to <label>". */
  addLabel?: string | null;
  addDisabled?: boolean;
  /** Shown when there are no entries. */
  empty?: boolean;
  children: ReactNode;
}

/** What a new entry is filled in with: its first one takes the focus. */
const FIELDS = "input:not([type=hidden]), textarea, select, [contenteditable=true]";

/** How long after "Add" a field that appears still counts as the new entry's (ms). */
const ADDED_WITHIN = 1500;

/**
 * A slot holding several controls or entries: a fieldset named by the slot label.
 *
 * After "Add", the focus moves to the first field of the entry that appeared (issue #383): it
 * used to stay on the button under the entry, so a keyboard user went back for the new fields
 * and a mouse user clicked again. The new entry is recognised as the fields that were not there
 * when the button was pressed, so this needs nothing from the widget that renders the entries.
 */
export function SlotFieldset({
  label,
  help,
  required,
  onAdd = null,
  addLabel = null,
  addDisabled = false,
  empty = false,
  children,
}: SlotFieldsetProps) {
  const { t } = useTranslation("editor");
  const helpId = useId();
  const fieldset = useRef<HTMLFieldSetElement>(null);
  // The fields that were there when "Add" was pressed, and when: cleared once the focus moved.
  const added = useRef<{ before: Set<Element>; at: number } | null>(null);
  // After every render: the entry arrives with the document's next change, not with the click.
  useEffect(() => {
    const pending = added.current;
    if (pending === null || fieldset.current === null) {
      return;
    }
    if (Date.now() - pending.at > ADDED_WITHIN) {
      added.current = null;
      return;
    }
    const field = [...fieldset.current.querySelectorAll<HTMLElement>(FIELDS)].find(
      (element) => !pending.before.has(element) && !(element as HTMLInputElement).disabled,
    );
    if (field !== undefined) {
      added.current = null;
      field.focus();
    }
  });
  const add =
    onAdd === null
      ? null
      : () => {
          added.current = {
            before: new Set(fieldset.current?.querySelectorAll(FIELDS) ?? []),
            at: Date.now(),
          };
          onAdd();
        };
  return (
    <fieldset ref={fieldset} className={SLOT} aria-describedby={help === "" ? undefined : helpId}>
      <legend className={SLOT_LEGEND}>
        {required ? t("widgets.required_label", { label }) : label}
      </legend>
      {help !== "" && (
        <p id={helpId} className={HELP}>
          {help}
        </p>
      )}
      {empty && <p className={HELP}>{t("widgets.empty")}</p>}
      {children}
      {add !== null && (
        <div>
          <button type="button" className={SMALL_BUTTON} disabled={addDisabled} onClick={add}>
            {addLabel ?? t("widgets.add", { label })}
          </button>
        </div>
      )}
    </fieldset>
  );
}
