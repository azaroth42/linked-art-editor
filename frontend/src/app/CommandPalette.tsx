import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router";

import { useAutocomplete, useProfileClasses } from "../api/hooks/editing.ts";
import { useCreateRecord } from "../api/hooks/search.ts";
import {
  type TemplateSummary,
  useCreateFromTemplate,
  useTemplates,
} from "../api/hooks/templates.ts";
import { editorPath } from "../editor/links.ts";
import { SEARCH_PATH, textSearchPath } from "../search/searchParams.ts";
import { ERROR, HELP, INPUT, LABEL } from "../widgets/styles.ts";
import { localized } from "../widgets/vocab.ts";
import type { Permission } from "./permissions.ts";
import { HEADER_BUTTON, SECTION_HEADING } from "./styles.ts";
import { useAuth } from "./useAuth.ts";
import { useErrorMessage } from "./useErrorMessage.ts";

/** Wait this long after the last keystroke before asking for records (milliseconds). */
export const PALETTE_DEBOUNCE = 200;

/** Whether a key event is the palette's shortcut: `Cmd+K` (macOS) or `Ctrl+K`. */
export function isPaletteShortcut(event: {
  key: string;
  metaKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
}): boolean {
  return (
    (event.metaKey || event.ctrlKey) &&
    !event.altKey &&
    !event.shiftKey &&
    event.key.toLowerCase() === "k"
  );
}

interface Option {
  key: string;
  group: "actions" | "records" | "classes" | "templates";
  label: string;
  detail?: string;
  /** Not there yet (a later step builds it); listed, but does nothing. */
  unavailable?: boolean;
  run: () => void;
}

interface Action {
  id: "new_record" | "search" | "inbox" | "vocab_manager" | "admin";
  permission?: Permission;
  path?: string;
}

/** The static actions, in order. Inbox (Step 2.9) and Admin (Phase 4) do not exist yet. */
const ACTIONS: readonly Action[] = [
  { id: "new_record", permission: "edit_draft" },
  { id: "search", path: SEARCH_PATH },
  { id: "inbox" },
  { id: "vocab_manager", permission: "manage_vocabularies", path: "/admin/vocab" },
  { id: "admin" },
];

function useDebounced(value: string, delay: number): string {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function matches(label: string, typed: string): boolean {
  return typed === "" || label.toLocaleLowerCase().includes(typed.toLocaleLowerCase());
}

/**
 * The command palette (Step 2.7, spec §6): `Cmd+K` / `Ctrl+K` anywhere, or the header button,
 * opens a modal with one combobox. Typing filters the static actions (New record, Search, Inbox,
 * Vocab Manager, Admin; each only for a user with its permission) and lists published records from
 * `GET /api/search/autocomplete` (local records only: those with a `record_id`), and offers a full
 * search for the text. Fully keyboard operable: arrows move through the options (wrapping), Enter
 * runs the active one, Escape leaves "New record"'s class list and otherwise closes; focus returns
 * where it was. "New record" lists the classes that have a UI Profile and creates an empty record
 * of the chosen one (`POST /api/records`), then opens it. Inbox and Admin are listed but marked
 * unavailable until their steps exist.
 *
 * Step 2.10: "New record" also lists the starter templates of those classes (`GET
 * /api/templates`), sorted by class, each with the classes of the records it creates. A template
 * of one record creates it at once (`POST /api/records/from-template/{name}`). A composite (an
 * object with its visual item) first asks for the title its records start with, since only the
 * record that opens has a form; Escape goes back to the list.
 */
export function CommandPalette() {
  const { t, i18n } = useTranslation(["common", "editor"]);
  const { can } = useAuth();
  const navigate = useNavigate();
  const errorMessage = useErrorMessage();
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"main" | "new" | "title">("main");
  /** The composite template whose title is being asked for (mode "title"). */
  const [pending, setPending] = useState<TemplateSummary | null>(null);
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const titleId = useId();
  const inputId = useId();
  const listId = useId();
  const hintId = useId();
  const typed = text.trim();
  const debounced = useDebounced(typed, PALETTE_DEBOUNCE);
  const records = useAutocomplete(open && mode === "main" ? debounced : "", []);
  const profileClasses = useProfileClasses();
  const create = useCreateRecord();
  const templates = useTemplates(open && mode !== "main" && can("edit_draft"));
  const fromTemplate = useCreateFromTemplate();
  const failure = create.error ?? fromTemplate.error;
  const titleMode = mode === "title";

  useEffect(() => {
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (isPaletteShortcut(event)) {
        event.preventDefault();
        setOpen(true);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (dialog === null) {
      return;
    }
    if (open && !dialog.open) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
      // The palette exists to be typed into the moment it opens.
      inputRef.current?.focus();
    } else if (!open && dialog.open) {
      if (typeof dialog.close === "function") {
        dialog.close();
      } else {
        dialog.removeAttribute("open");
      }
    }
  }, [open]);

  function close() {
    setOpen(false);
    setMode("main");
    setText("");
    setActive(0);
    setPending(null);
    create.reset();
    fromTemplate.reset();
  }

  function go(path: string) {
    close();
    void navigate(path);
  }

  function className(recordClass: string): string {
    return t(`editor:classes.${recordClass}`, { defaultValue: recordClass });
  }

  function chooseTemplate(template: TemplateSummary) {
    if (template.classes.length > 1) {
      setPending(template);
      setMode("title");
      setText("");
      setActive(0);
      return;
    }
    fromTemplate.mutate(
      { name: template.name },
      { onSuccess: (created) => go(editorPath(created.id)) },
    );
  }

  function createPending() {
    if (pending === null || typed === "" || fromTemplate.isPending) {
      return;
    }
    fromTemplate.mutate(
      { name: pending.name, title: typed },
      { onSuccess: (created) => go(editorPath(created.id)) },
    );
  }

  function buildOptions(): Option[] {
    if (mode === "title") {
      return [];
    }
    if (mode === "new") {
      const classes = profileClasses.data ?? new Set<string>();
      const classOptions: Option[] = [...classes]
        .map((recordClass) => ({ recordClass, label: className(recordClass) }))
        .filter(({ label }) => matches(label, typed))
        .sort((a, b) => a.label.localeCompare(b.label))
        .map(({ recordClass, label }) => ({
          key: `class:${recordClass}`,
          group: "classes",
          label,
          run: () =>
            create.mutate(recordClass, {
              onSuccess: (created) => go(editorPath(created.id)),
            }),
        }));
      // Templates of the classes that have a form, by class, then by label.
      const templateOptions: Option[] = (templates.data ?? [])
        .filter((template) => classes.has(template.class))
        .map((template) => ({
          template,
          group: className(template.class),
          label: localized(template.label, i18n.language),
          detail: template.classes.map(className).join(" + "),
        }))
        .filter(({ label, detail }) => matches(label, typed) || matches(detail, typed))
        .sort((a, b) => a.group.localeCompare(b.group) || a.label.localeCompare(b.label))
        .map(({ template, label, detail }) => ({
          key: `template:${template.name}`,
          group: "templates",
          label,
          detail,
          run: () => chooseTemplate(template),
        }));
      return [...classOptions, ...templateOptions];
    }
    const found: Option[] = [];
    if (typed !== "") {
      found.push({
        key: "search-text",
        group: "actions",
        label: t("palette.search_for", { text: typed }),
        run: () => go(textSearchPath(typed)),
      });
    }
    for (const action of ACTIONS) {
      if (action.permission !== undefined && !can(action.permission)) {
        continue;
      }
      const label = t(`palette.actions.${action.id}`);
      if (!matches(label, typed)) {
        continue;
      }
      const path = action.path;
      found.push({
        key: `action:${action.id}`,
        group: "actions",
        label,
        unavailable: action.id === "inbox" || action.id === "admin",
        run:
          action.id === "new_record"
            ? () => {
                setMode("new");
                setText("");
                setActive(0);
              }
            : path === undefined
              ? () => undefined
              : () => go(path),
      });
    }
    for (const result of records.data ?? []) {
      const recordId = result.record_id;
      if (recordId === null || recordId === undefined) {
        continue;
      }
      const recordClass = t(`editor:classes.${result.type}`, { defaultValue: result.type });
      found.push({
        key: `record:${recordId}`,
        group: "records",
        label: result.label,
        detail: result.context === null ? recordClass : `${recordClass} · ${result.context}`,
        run: () => go(editorPath(recordId)),
      });
    }
    return found;
  }

  const options = buildOptions();
  const current = Math.min(active, Math.max(0, options.length - 1));
  const optionId = (index: number) => `${listId}-${String(index)}`;

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (options.length > 0) {
        const step = event.key === "ArrowDown" ? 1 : -1;
        setActive((current + step + options.length) % options.length);
      }
    } else if (event.key === "Home" && options.length > 0) {
      event.preventDefault();
      setActive(0);
    } else if (event.key === "End" && options.length > 0) {
      event.preventDefault();
      setActive(options.length - 1);
    } else if (event.key === "Escape") {
      // Handled here rather than by the dialog's cancel event alone, so that it also works where
      // <dialog> is not modal (and the keydown's default, the cancel, does not happen twice).
      event.preventDefault();
      onCancel(event);
    } else if (event.key === "Enter" && titleMode) {
      event.preventDefault();
      createPending();
    } else if (event.key === "Enter") {
      event.preventDefault();
      const option = options[current];
      if (option !== undefined && option.unavailable !== true) {
        option.run();
      }
    }
  }

  function onCancel(event: { preventDefault: () => void }) {
    event.preventDefault();
    if (mode === "title") {
      setMode("new");
      setPending(null);
      setText("");
      setActive(0);
      fromTemplate.reset();
    } else if (mode === "new") {
      setMode("main");
      setText("");
      setActive(0);
      create.reset();
      fromTemplate.reset();
    } else {
      close();
    }
  }

  const groups = (["classes", "templates", "actions", "records"] as const)
    .map((group) => ({
      group,
      items: options
        .map((option, index) => ({ option, index }))
        .filter(({ option }) => option.group === group),
    }))
    .filter(({ items }) => items.length > 0);

  return (
    <>
      <button
        type="button"
        className={HEADER_BUTTON}
        aria-keyshortcuts="Control+K Meta+K"
        onClick={() => setOpen(true)}
      >
        <svg
          viewBox="0 0 20 20"
          className="size-4"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <circle cx="8.5" cy="8.5" r="5" />
          <path d="m12.500 12.500 4 4" />
        </svg>
        {t("palette.open")}
      </button>
      <dialog
        ref={dialogRef}
        aria-labelledby={titleId}
        className="m-auto mt-24 w-full max-w-xl rounded-card bg-surface p-0 text-ink shadow-dialog [--focus-ring:var(--color-focus)] backdrop:bg-ink/50"
        onCancel={onCancel}
        onClose={() => {
          // The close event is queued: one from an earlier close can arrive after the palette
          // was opened again, and must not close it.
          if (open && dialogRef.current?.open !== true) {
            close();
          }
        }}
      >
        {open && (
          <div className="flex flex-col gap-2 p-5">
            <h2 id={titleId} className={SECTION_HEADING}>
              {titleMode && pending !== null
                ? t("palette.title_heading", { template: localized(pending.label, i18n.language) })
                : mode === "new"
                  ? t("palette.new_title")
                  : t("palette.title")}
            </h2>
            <label htmlFor={inputId} className={LABEL}>
              {titleMode
                ? t("palette.title_label")
                : mode === "new"
                  ? t("palette.class_label")
                  : t("palette.input_label")}
            </label>
            <input
              id={inputId}
              type="text"
              role={titleMode ? undefined : "combobox"}
              aria-autocomplete={titleMode ? undefined : "list"}
              aria-expanded={titleMode ? undefined : options.length > 0}
              aria-controls={titleMode ? undefined : listId}
              aria-activedescendant={options.length > 0 ? optionId(current) : undefined}
              aria-describedby={hintId}
              autoComplete="off"
              ref={inputRef}
              className={INPUT}
              value={text}
              onChange={(event) => {
                setText(event.target.value);
                setActive(0);
              }}
              onKeyDown={onKeyDown}
            />
            <p id={hintId} className={HELP}>
              {titleMode
                ? t("palette.title_hint")
                : mode === "new"
                  ? t("palette.new_hint")
                  : t("palette.hint")}
            </p>
            {failure !== null && (
              <p className={ERROR}>{errorMessage(failure) ?? t("palette.create_failed")}</p>
            )}
            {fromTemplate.isPending && <p className={HELP}>{t("palette.creating")}</p>}
            <div
              hidden={titleMode}
              id={listId}
              role="listbox"
              aria-label={t("palette.options")}
              className="flex max-h-96 flex-col gap-2 overflow-y-auto"
            >
              {groups.map(({ group, items }) => (
                <ul key={group} role="group" aria-label={t(`palette.groups.${group}`)}>
                  <li aria-hidden="true" className="px-2 py-1 text-xs font-semibold text-ink-muted">
                    {t(`palette.groups.${group}`)}
                  </li>
                  {items.map(({ option, index }) => (
                    // The input owns the keyboard (arrows, Enter, Escape through
                    // aria-activedescendant); a click runs the option too.
                    // eslint-disable-next-line jsx-a11y/click-events-have-key-events
                    <li
                      key={option.key}
                      id={optionId(index)}
                      role="option"
                      aria-selected={index === current}
                      aria-disabled={option.unavailable === true ? true : undefined}
                      className="flex min-h-6 cursor-pointer flex-wrap items-baseline gap-x-2 rounded-control px-2 py-1.5 text-ink hover:bg-accent-tint aria-disabled:cursor-not-allowed aria-disabled:text-ink-muted aria-selected:bg-accent-tint-strong"
                      // Keep the focus in the input.
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => {
                        setActive(index);
                        if (option.unavailable !== true) {
                          option.run();
                        }
                      }}
                    >
                      <span>{option.label}</span>
                      {option.detail !== undefined && (
                        <span className="text-sm text-ink-muted">{option.detail}</span>
                      )}
                      {option.unavailable === true && (
                        <span className="text-sm">{t("palette.unavailable")}</span>
                      )}
                    </li>
                  ))}
                </ul>
              ))}
            </div>
            {mode === "main" && records.isFetching && (
              <p className={HELP}>{t("palette.searching")}</p>
            )}
          </div>
        )}
      </dialog>
    </>
  );
}
