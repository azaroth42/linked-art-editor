import { type KeyboardEvent, useEffect, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  AUTOCOMPLETE_MIN_LENGTH,
  type AutocompleteResult,
  useAutocomplete,
} from "../api/hooks/editing.ts";
import { listEntries } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { CreateStubDialog, type CreatedStub } from "./CreateStubDialog.tsx";
import {
  type NewReference,
  removeReference,
  replaceReferences,
  setReference,
  valuesAt,
} from "./edits.ts";
import { useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { ReferenceList } from "./ReferenceList.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { FIELD, HELP, INPUT, LABEL, LISTBOX, OPTION } from "./styles.ts";
import { httpUrl } from "./urls.ts";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";

/** Wait this long after the last keystroke before asking the server (milliseconds). */
export const AUTOCOMPLETE_DEBOUNCE = 250;

/**
 * Classes a slot may refer to that are not record classes of the editor, so that no record of
 * them can be searched or created: they are only linked to by URL. None since `PropositionalObject`
 * (the abstract work a VisualItem is `conceptually_part_of`, issue #205) became a record class with
 * a profile (the concept of an exhibition, issue #208, ADR-0066).
 */
export const LINK_ONLY_CLASSES: ReadonlySet<string> = new Set<string>();

type Option =
  | { kind: "result"; result: AutocompleteResult }
  | { kind: "create"; recordClass: string }
  | { kind: "link"; uri: string; recordClass: string };

function useDebounced(value: string, delay: number): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

interface EntityRefAutocompleteProps extends WidgetProps {
  /**
   * Called inside the transaction that removed a reference, so that a follow-up change (e.g.
   * removing an assignment left empty) is the same undo step.
   */
  afterRemove?: (() => void) | null;
}

/**
 * `entity_ref`: references to records of the slot's `allowed_classes`. The current references
 * are listed, each with its address and a remove button ({@link ReferenceList}); the combobox searches `/api/search/autocomplete` with
 * those classes as `types` and shows each hit's disambiguation context. "Create new …" (one per
 * allowed class that has a UI Profile, `WidgetEnv.profileClasses`) opens {@link CreateStubDialog},
 * which creates a stub record, and the reference to it is inserted. Typing an absolute `http(s)`
 * URL offers "Link to … as <class>" instead (one per allowed class), for records elsewhere such
 * as an `equivalent` authority record. A new reference keeps the picked label as `_label`
 * (publish removes it again once the target has a label of its own, spec §3.2). In a
 * single-valued slot a new reference replaces the old one, written as one reference object
 * unless the property already holds a list. What a list already has is shown but cannot be added
 * again, with the reason: the same address, and in a list of concepts also another address of the
 * same concept (`useAlreadyGiven.ts`; found concepts wait until that is known). Keyboard: arrows
 * move through the options, Enter picks one, Escape closes the list.
 */
export function EntityRefAutocomplete({
  slot,
  base,
  afterRemove = null,
}: EntityRefAutocompleteProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const inputId = useId();
  const listId = useId();
  const statusId = useId();
  const classes = useMemo(() => slot.allowed_classes ?? [], [slot.allowed_classes]);
  const searchable = useMemo(
    () => classes.filter((recordClass) => !LINK_ONLY_CLASSES.has(recordClass)),
    [classes],
  );
  const { json } = useYPath(env.doc, slot.path, { base });
  // `json` changes whenever the references do.
  const values = useMemo(
    () => (json.length === 0 ? [] : valuesAt(env.doc, slot.path, base)),
    [env.doc, slot.path, base, json],
  );
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [creating, setCreating] = useState<string | null>(null);
  const debounced = useDebounced(query, AUTOCOMPLETE_DEBOUNCE);
  const typed = query.trim();
  const link = httpUrl(typed);
  // A typed URL is linked to, not searched for; a slot of link-only classes is never searched.
  const search = useAutocomplete(
    link === null && searchable.length > 0 ? debounced : "",
    searchable,
  );
  const creatable = searchable.filter(
    (recordClass) => env.profileClasses?.has(recordClass) === true,
  );

  let options: Option[];
  if (link !== null) {
    options = classes.map((recordClass): Option => ({ kind: "link", uri: link, recordClass }));
  } else {
    options = [
      ...(typed.length >= AUTOCOMPLETE_MIN_LENGTH && debounced.trim() === typed
        ? (search.data ?? []).map((result): Option => ({ kind: "result", result }))
        : []),
      ...(typed === ""
        ? []
        : creatable.map((recordClass): Option => ({ kind: "create", recordClass }))),
    ];
  }
  const addressOf = (option: Option): string | null =>
    option.kind === "result" ? option.result.id : option.kind === "link" ? option.uri : null;
  // A choice is added to a list; it replaces the value of a single-valued slot.
  const given = useAlreadyGiven(
    slot.path,
    slot.multiple ? values.flatMap(({ reference }) => (reference === null ? [] : [reference])) : [],
    link !== null
      ? debounced.trim() === typed
        ? [link]
        : []
      : options.map(addressOf).filter((uri): uri is string => uri !== null),
  );
  const offered = options.length;
  options = options.filter((option) => {
    const uri = addressOf(option);
    return uri === null || given.settled(uri);
  });
  const waiting = options.length < offered;
  const reasonOf = (option: Option): string | null => {
    const uri = addressOf(option);
    return uri === null ? null : given.reason(uri);
  };
  const expanded = open && options.length > 0;
  const optionId = (index: number) => `${listId}-${String(index)}`;
  const className = (recordClass: string) =>
    t(`classes.${recordClass}`, { defaultValue: recordClass });
  /** A sidecar dataset's hit (Step 2.14) names its dataset after the context line. */
  const withSource = (line: string, source: string) =>
    source === "local"
      ? line
      : t("widgets.entity_ref.with_source", {
          line,
          source: t(`widgets.entity_ref.source.${source}`, { defaultValue: source }),
        });

  const insert = (reference: NewReference) => {
    if (!slot.multiple && listEntries(env.doc, slot.path, { base }).length === 0) {
      // A single-valued property (`current_location`): one reference object, not a list.
      setReference(env.doc, slot.path, reference, { base, origin: env.origin });
    } else {
      replaceReferences(env.doc, slot.path, {
        base,
        origin: env.origin,
        remove: () => !slot.multiple,
        add: reference,
      });
    }
    setQuery("");
    setOpen(false);
    setActive(-1);
  };

  const choose = (option: Option) => {
    if (reasonOf(option) !== null) {
      return;
    }
    if (option.kind === "result") {
      insert({ id: option.result.id, type: option.result.type, label: option.result.label });
    } else if (option.kind === "link") {
      insert({ id: option.uri, type: option.recordClass });
    } else {
      setOpen(false);
      setCreating(option.recordClass);
    }
  };

  const onCreated = (stub: CreatedStub) => {
    setCreating(null);
    insert({ id: stub.uri, type: stub.type, label: stub.name });
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setOpen(true);
      setActive((index) => (options.length === 0 ? -1 : (index + 1) % options.length));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      setActive((index) =>
        options.length === 0 ? -1 : (index - 1 + options.length) % options.length,
      );
    } else if (event.key === "Enter") {
      const option = expanded ? options[active] : undefined;
      if (option !== undefined) {
        event.preventDefault();
        choose(option);
      }
    } else if (event.key === "Escape" && expanded) {
      event.preventDefault();
      setOpen(false);
      setActive(-1);
    }
  };

  const remove = (key: string | null) =>
    env.doc.transact(() => {
      removeReference(env.doc, slot.path, key, { base, origin: env.origin });
      afterRemove?.();
    }, env.origin);

  let status: string;
  if (typed.length > 0 && link === null && searchable.length === 0) {
    status = t("widgets.entity_ref.url_only");
  } else if (typed.length > 0 && typed.length < AUTOCOMPLETE_MIN_LENGTH) {
    status = t("widgets.entity_ref.too_short", { count: AUTOCOMPLETE_MIN_LENGTH });
  } else if (waiting) {
    status = t("widgets.entity_ref.searching");
  } else if (link !== null) {
    status = "";
  } else if (typed.length > 0 && (search.isFetching || debounced.trim() !== typed)) {
    status = t("widgets.entity_ref.searching");
  } else if (search.isError) {
    status = t("widgets.entity_ref.search_failed");
  } else if (typed.length > 0 && search.data?.length === 0) {
    status = t(
      creatable.length > 0
        ? "widgets.entity_ref.no_results"
        : "widgets.entity_ref.no_results_no_create",
    );
  } else {
    status = "";
  }

  return (
    <SlotFieldset label={label} help={help} required={slot.required} empty={false}>
      {values.length === 0 ? (
        <p className={HELP}>{t("widgets.empty")}</p>
      ) : (
        <ReferenceList
          label={t("widgets.reference.values", { label })}
          values={values}
          disabled={env.disabled}
          onRemove={remove}
        />
      )}
      <div className={`${FIELD} relative`}>
        <label htmlFor={inputId} className={LABEL}>
          {t("widgets.entity_ref.search", { label })}
        </label>
        <input
          id={inputId}
          type="text"
          role="combobox"
          className={INPUT}
          value={query}
          disabled={env.disabled}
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
          onKeyDown={onKeyDown}
          onBlur={() => setOpen(false)}
        />
        {status !== "" && (
          <p id={statusId} className={HELP}>
            {status}
          </p>
        )}
        <ul
          id={listId}
          role="listbox"
          aria-label={t("widgets.entity_ref.options", { label })}
          hidden={!expanded}
          className={LISTBOX}
        >
          {options.map((option, index) => {
            const reason = reasonOf(option);
            return (
              // The input owns the keyboard (arrows, Enter, Escape through aria-activedescendant).
              // eslint-disable-next-line jsx-a11y/click-events-have-key-events
              <li
                key={
                  option.kind === "result"
                    ? option.result.id
                    : `${option.kind}-${option.recordClass}`
                }
                id={optionId(index)}
                role="option"
                aria-selected={index === active}
                aria-disabled={reason === null ? undefined : true}
                className={OPTION}
                // Keep the focus in the input so the list does not close before the click.
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(option)}
              >
                {option.kind === "result" ? (
                  <span className="flex flex-col">
                    <span>{option.result.label}</span>
                    <span className="text-sm text-ink-muted">
                      {withSource(
                        option.result.context === null
                          ? className(option.result.type)
                          : t("widgets.entity_ref.context", {
                              class: className(option.result.type),
                              context: option.result.context,
                            }),
                        option.result.source,
                      )}
                    </span>
                  </span>
                ) : option.kind === "link" ? (
                  t("widgets.entity_ref.link", {
                    class: className(option.recordClass),
                    uri: option.uri,
                  })
                ) : (
                  t("widgets.entity_ref.create", {
                    class: className(option.recordClass),
                    name: typed,
                  })
                )}
                {reason !== null && <span className="block text-sm">{reason}</span>}
              </li>
            );
          })}
        </ul>
      </div>
      {creating !== null && (
        <CreateStubDialog
          recordClass={creating}
          initialName={typed}
          onCreated={onCreated}
          onCancel={() => setCreating(null)}
        />
      )}
    </SlotFieldset>
  );
}
