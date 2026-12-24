import { type KeyboardEvent, useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import type { PickerValue } from "./pickerTerms.ts";
import { ReferenceCardButton } from "./ReferenceCardButton.tsx";
import { BADGE, CHIP, HELP } from "./styles.ts";

interface ValueChipsProps {
  /** Names the list ("{label} values"). */
  label: string;
  values: PickerValue[];
  disabled: boolean;
  onRemove: (value: PickerValue) => void;
}

/** What describes a chip to assistive technology, whose name is only "Remove …". */
function describing(value: PickerValue): string {
  return [value.note ?? "", value.scopeNote].filter((text) => text !== "").join(". ");
}

/**
 * The values of a card as removable chips. Each chip is a button: activating it (click, `Enter`,
 * `Space`) or pressing `Delete` or `Backspace` while it has the focus removes the value, and the
 * focus moves to the next chip (or the previous one). Arrow keys move between chips. A chip
 * shows its term's scope note on hover (`title`) and to assistive technology
 * (`aria-describedby`), and a badge when the Value Set deprecates the term or nothing is
 * known about it. Beside it a control opens a card about the term ({@link ReferenceCardButton}).
 */
export function ValueChips({ label, values, disabled, onRemove }: ValueChipsProps) {
  const { t } = useTranslation("editor");
  const idPrefix = useId();
  const list = useRef<HTMLUListElement>(null);

  const chips = () => [...(list.current?.querySelectorAll<HTMLElement>("[data-chip]") ?? [])];
  const focusChip = (index: number) => {
    const all = chips();
    all[Math.max(0, Math.min(index, all.length - 1))]?.focus();
  };
  const remove = (value: PickerValue, index: number) => {
    onRemove(value);
    // After React re-renders, the chip that took this one's place (or the last) gets the focus.
    requestAnimationFrame(() => focusChip(index));
  };
  const onKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    value: PickerValue,
    index: number,
  ) => {
    if (event.key === "Delete" || event.key === "Backspace") {
      event.preventDefault();
      remove(value, index);
    } else if (event.key === "ArrowRight" || event.key === "ArrowDown") {
      event.preventDefault();
      focusChip(index + 1);
    } else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
      event.preventDefault();
      focusChip(index - 1);
    }
  };

  if (values.length === 0) {
    return <p className={HELP}>{t("widgets.empty")}</p>;
  }
  return (
    <ul
      ref={list}
      className="flex flex-wrap gap-2"
      aria-label={t("widgets.value_set.values", { label })}
    >
      {values.map((value, index) => {
        const noteId = `${idPrefix}-${String(index)}`;
        return (
          <li key={value.key ?? value.id} className="inline-flex items-center gap-0.5">
            <button
              type="button"
              data-chip
              className={CHIP}
              disabled={disabled}
              title={value.scopeNote === "" ? undefined : value.scopeNote}
              aria-label={t(
                value.deprecated ? "widgets.value_set.remove_deprecated" : "widgets.remove",
                { name: value.name },
              )}
              aria-describedby={describing(value) === "" ? undefined : noteId}
              onClick={() => remove(value, index)}
              onKeyDown={(event) => onKeyDown(event, value, index)}
            >
              <span className="min-w-0 wrap-anywhere text-start">{value.name}</span>
              {typeof value.note === "string" && <span className={BADGE}>{value.note}</span>}
              {value.deprecated && (
                <span className={BADGE}>{t("widgets.value_set.deprecated")}</span>
              )}
              <span aria-hidden="true">{t("widgets.value_set.remove_mark")}</span>
            </button>
            {describing(value) !== "" && (
              <span id={noteId} hidden>
                {describing(value)}
              </span>
            )}
            {value.embedded !== true && <ReferenceCardButton uri={value.id} name={value.name} />}
          </li>
        );
      })}
    </ul>
  );
}
