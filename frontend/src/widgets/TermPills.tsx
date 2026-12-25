import { type KeyboardEvent, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { PickerTerm, PickerValue } from "./pickerTerms.ts";
import { ReferenceCardButton } from "./ReferenceCardButton.tsx";
import { BADGE, PILL } from "./styles.ts";
import type { AlreadyGiven } from "./useAlreadyGiven.ts";

interface TermPillsProps {
  /** Names the group ("{label} terms"). */
  label: string;
  /** The terms offered (never deprecated ones). */
  terms: PickerTerm[];
  /** The values the record has; those that are not offered get a pressed pill of their own. */
  values: PickerValue[];
  /** Which terms the list already has, on another card or by another address. */
  given: AlreadyGiven;
  disabled: boolean;
  onAdd: (term: PickerTerm) => void;
  onRemove: (values: PickerValue[]) => void;
}

interface Pill {
  uri: string;
  label: string;
  scopeNote: string;
  deprecated: boolean;
  /** As `PickerValue.note`. */
  note?: string | null;
  pressed: PickerValue[];
  /** Why it cannot be pressed: the list has the same concept already. */
  reason: string | null;
}

/**
 * Segmented toggle pills for a small enumerated Value Set: one per offered term, pressed when
 * the record has it, and a pressed pill for every other value (a deprecated term, with its
 * badge). Pressing toggles. One pill is in the tab order (roving `tabindex`); arrow keys move
 * between pills, `Home`/`End` to the first and last, `Enter`/`Space` toggle, and `Delete` or
 * `Backspace` un-presses a pressed pill. Each pill shows its scope note on hover and to assistive
 * technology (`aria-describedby`). A pill whose concept the list already has by another address
 * says so and cannot be pressed (`aria-disabled`, still reached by the arrow keys). A pressed one
 * has a control beside it that opens a card about the term.
 */
export function TermPills({
  label,
  terms,
  values,
  given,
  disabled,
  onAdd,
  onRemove,
}: TermPillsProps) {
  const { t } = useTranslation("editor");
  const idPrefix = useId();
  const list = useRef<HTMLUListElement>(null);
  const [current, setCurrent] = useState(0);
  const pills: Pill[] = [
    ...terms.map((term) => ({
      ...term,
      deprecated: false,
      pressed: values.filter((value) => value.id === term.uri),
      reason: values.some((value) => value.id === term.uri) ? null : given.reason(term.uri),
    })),
    ...values
      .filter(
        (value, index) =>
          !terms.some((term) => term.uri === value.id) &&
          values.findIndex((other) => other.id === value.id) === index,
      )
      .map((value) => ({
        uri: value.id,
        label: value.name,
        scopeNote: value.scopeNote,
        deprecated: value.deprecated,
        note: value.note ?? null,
        pressed: values.filter((other) => other.id === value.id),
        reason: null,
      })),
  ];
  const focused = Math.min(current, Math.max(0, pills.length - 1));

  const move = (index: number) => {
    const next = (index + pills.length) % pills.length;
    setCurrent(next);
    list.current?.querySelectorAll<HTMLElement>("[data-pill]")[next]?.focus();
  };
  const toggle = (pill: Pill) => {
    if (pill.pressed.length > 0) {
      onRemove(pill.pressed);
    } else if (pill.reason === null) {
      onAdd({ uri: pill.uri, label: pill.label, scopeNote: pill.scopeNote });
    }
  };
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, pill: Pill, index: number) => {
    const keys: Record<string, number> = {
      ArrowRight: index + 1,
      ArrowDown: index + 1,
      ArrowLeft: index - 1,
      ArrowUp: index - 1,
      Home: 0,
      End: pills.length - 1,
    };
    const target = keys[event.key];
    if (target !== undefined) {
      event.preventDefault();
      move(target);
    } else if ((event.key === "Delete" || event.key === "Backspace") && pill.pressed.length > 0) {
      event.preventDefault();
      onRemove(pill.pressed);
    }
  };

  return (
    <ul
      ref={list}
      className="flex flex-wrap gap-2"
      aria-label={t("widgets.classification.terms", { label })}
    >
      {pills.map((pill, index) => {
        const noteId = `${idPrefix}-${String(index)}`;
        return (
          <li key={pill.uri} className="inline-flex items-center gap-0.5">
            <button
              type="button"
              data-pill
              className={PILL}
              tabIndex={index === focused ? 0 : -1}
              aria-pressed={pill.pressed.length > 0}
              aria-disabled={pill.reason === null ? undefined : true}
              aria-describedby={pill.scopeNote === "" ? undefined : noteId}
              title={pill.scopeNote === "" ? undefined : pill.scopeNote}
              disabled={disabled}
              onFocus={() => setCurrent(index)}
              onClick={() => toggle(pill)}
              onKeyDown={(event) => onKeyDown(event, pill, index)}
            >
              <span className="min-w-0 wrap-anywhere text-start">{pill.label}</span>
              {typeof pill.note === "string" && (
                <span className={`${BADGE} ms-1`}>{pill.note}</span>
              )}
              {pill.reason !== null && (
                <>
                  {" "}
                  <span className={`${BADGE} ms-1`}>{pill.reason}</span>
                </>
              )}
              {pill.deprecated && (
                <>
                  {" "}
                  <span className={`${BADGE} ms-1`}>{t("widgets.value_set.deprecated")}</span>
                </>
              )}
            </button>
            {pill.scopeNote !== "" && (
              <span id={noteId} hidden>
                {pill.scopeNote}
              </span>
            )}
            {pill.pressed.some((value) => value.embedded !== true) && (
              <ReferenceCardButton uri={pill.uri} name={pill.label} />
            )}
          </li>
        );
      })}
    </ul>
  );
}
