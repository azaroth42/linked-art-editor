import { type KeyboardEvent, useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import type { BundleVocabulary } from "../vocab/useVocabBundle.ts";
import { useVocabTerms } from "../vocab/useVocabTerms.ts";
import { labelMatches, type PickerTerm, pickerTerm } from "./pickerTerms.ts";
import { FIELD, HELP, INPUT, LABEL, LISTBOX, OPTION } from "./styles.ts";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import type { Reference } from "./vocab.ts";

/** Wait this long after the last keystroke before searching a rule Value Set (milliseconds). */
export const TERM_SEARCH_DEBOUNCE = 150;

interface TermComboboxProps {
  /** The card label (the input is "Search terms for {label}"). */
  label: string;
  vocabulary: BundleVocabulary;
  /** The path of the list a pick is added to, and what it holds: not to be picked again. */
  path: string;
  held: readonly Reference[];
  disabled: boolean;
  onPick: (term: PickerTerm) => void;
}

function useDebounced(value: string, delay: number): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/**
 * A combobox that adds a term of one Value Set. An enumerated set's terms are filtered in the
 * browser; a rule set is searched with `GET /api/vocab/{id}/terms?q=` 150 ms after the last
 * keystroke, its pinned terms that match listed first (they are known without a request). On
 * focus, with nothing typed, the list shows the pinned shortlist. Deprecated terms are never
 * offered. A term the list already has, also by another address, is shown but cannot be picked,
 * with the reason (`useAlreadyGiven.ts`); found terms wait until that is known. Keyboard:
 * `ArrowDown`/`ArrowUp` open the list and move through it, `Enter` adds the active term, `Escape`
 * closes the list (and, when it is closed, clears the input). Each option shows its scope note on
 * hover and through `aria-describedby`.
 */
export function TermCombobox({
  label,
  vocabulary,
  path,
  held,
  disabled,
  onPick,
}: TermComboboxProps) {
  const { t } = useTranslation("editor");
  const order = useLanguageOrder();
  const inputId = useId();
  const listId = useId();
  const statusId = useId();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const rule = vocabulary.mode === "rule";
  const debounced = useDebounced(query, TERM_SEARCH_DEBOUNCE);
  const search = useVocabTerms(vocabulary.id, debounced, rule && open);

  const local = vocabulary.terms
    .filter((term) => !term.deprecated)
    .map((term) => pickerTerm(term, order))
    .filter((term) => labelMatches(term.label, query));
  const remote: PickerTerm[] =
    rule && search.data !== undefined
      ? search.data
          .filter((term) => !term.deprecated)
          .map((term) => ({ uri: term.uri, label: term.label, scopeNote: term.scope_note ?? "" }))
      : [];
  const found = [...local, ...remote].filter(
    (term, index, all) => all.findIndex((other) => other.uri === term.uri) === index,
  );
  const given = useAlreadyGiven(path, held, open ? found.map((term) => term.uri) : []);
  const options = found.filter((term) => given.settled(term.uri));
  const expanded = open && options.length > 0;
  const optionId = (index: number) => `${listId}-${String(index)}`;

  const pick = (term: PickerTerm) => {
    if (given.find(term.uri) !== null) {
      return;
    }
    onPick(term);
    setQuery("");
    setActive(-1);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((index) => {
        if (options.length === 0) {
          return -1;
        }
        if (index < 0) {
          return step > 0 ? 0 : options.length - 1;
        }
        return (index + step + options.length) % options.length;
      });
    } else if (event.key === "Enter") {
      const option = expanded ? options[active] : undefined;
      if (option !== undefined) {
        event.preventDefault();
        pick(option);
      }
    } else if (event.key === "Escape") {
      if (expanded) {
        event.preventDefault();
        setOpen(false);
        setActive(-1);
      } else if (query !== "") {
        event.preventDefault();
        setQuery("");
      }
    }
  };

  const typed = query.trim();
  let status = "";
  if (rule && open && search.isError) {
    status = t("widgets.value_set.search_failed");
  } else if (open && options.length < found.length) {
    status = t("widgets.value_set.searching");
  } else if (rule && open && typed !== "" && (search.isFetching || debounced.trim() !== typed)) {
    status = t("widgets.value_set.searching");
  } else if (open && typed !== "" && found.length === 0) {
    status = t("widgets.value_set.no_results");
  }

  return (
    <div className={`${FIELD} relative`}>
      <label htmlFor={inputId} className={LABEL}>
        {t("widgets.value_set.search", { label })}
      </label>
      <input
        id={inputId}
        type="text"
        role="combobox"
        className={INPUT}
        value={query}
        disabled={disabled}
        autoComplete="off"
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={listId}
        aria-activedescendant={expanded && active >= 0 ? optionId(active) : undefined}
        aria-describedby={status === "" ? undefined : statusId}
        onChange={(event) => {
          setQuery(event.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => {
          setOpen(false);
          setActive(-1);
        }}
        onKeyDown={onKeyDown}
      />
      {status !== "" && (
        <p id={statusId} className={HELP}>
          {status}
        </p>
      )}
      <ul
        id={listId}
        role="listbox"
        aria-label={t("widgets.value_set.options", { label })}
        hidden={!expanded}
        className={LISTBOX}
      >
        {options.map((term, index) => {
          const noteId = `${optionId(index)}-note`;
          const reason = given.reason(term.uri);
          return (
            // The input owns the keyboard (arrows, Enter, Escape through aria-activedescendant).
            // eslint-disable-next-line jsx-a11y/click-events-have-key-events
            <li
              key={term.uri}
              id={optionId(index)}
              role="option"
              aria-selected={index === active}
              aria-disabled={reason === null ? undefined : true}
              aria-describedby={term.scopeNote === "" ? undefined : noteId}
              title={term.scopeNote === "" ? undefined : term.scopeNote}
              className={OPTION}
              // Keep the focus in the input so the list does not close before the click.
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => pick(term)}
            >
              {reason === null
                ? term.label
                : t("widgets.term.option", { term: term.label, reason })}
            </li>
          );
        })}
      </ul>
      {/* The options' scope notes, referenced by their aria-describedby. */}
      <div hidden>
        {options.map((term, index) =>
          term.scopeNote === "" ? null : (
            <span key={term.uri} id={`${optionId(index)}-note`}>
              {term.scopeNote}
            </span>
          ),
        )}
      </div>
    </div>
  );
}
