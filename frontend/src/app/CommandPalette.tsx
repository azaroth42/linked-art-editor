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
import { INBOX_PATH } from "../inbox/inboxPaths.ts";
import { SEARCH_PATH, textSearchPath } from "../search/searchParams.ts";
import { ERROR, HELP, INPUT, LABEL } from "../widgets/styles.ts";
import { localized } from "../widgets/vocab.ts";
import type { Permission } from "./permissions.ts";
import { HEADER_BUTTON, HEADER_PRIMARY_BUTTON, SECTION_HEADING } from "./styles.ts";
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
  run: () => void;
}

interface Action {
  id: "new_record" | "search" | "inbox" | "vocab_manager";
  permission?: Permission;
  path?: string;
}

/** The static actions, in order: each goes to a page that exists, for a user who may open it. */
const ACTIONS: readonly Action[] = [
  { id: "new_record", permission: "edit_draft" },
  { id: "search", path: SEARCH_PATH },
  { id: "inbox", permission: "publish", path: INBOX_PATH },
  { id: "vocab_manager", permission: "manage_vocabularies", path: "/admin/vocab" },
];

/** Classes in the order people reach for them; the rest follow by name. */
const CLASS_ORDER: readonly string[] = [
  "HumanMadeObject",
  "Person",
  "Group",
  "Place",
  "Type",
  "LinguisticObject",
  "VisualItem",
  "Set",
  "Activity",
];

function classRank(recordClass: string): number {
  const at = CLASS_ORDER.indexOf(recordClass);
  return at < 0 ? CLASS_ORDER.length : at;
}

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

/** Whether the typed text is how the label begins: such an action is what Enter should run. */
function begins(label: string, typed: string): boolean {
  return typed !== "" && label.toLocaleLowerCase().startsWith(typed.toLocaleLowerCase());
}

/**
 * The command palette (Step 2.7, spec §6): `Cmd+K` / `Ctrl+K` anywhere, or the header's "Go to"
 * button, opens a modal with one combobox. Typing filters the actions (New record, Search, Review
 * Inbox, Vocabulary Manager; each only for a user with its permission) and lists published records
 * from `GET /api/search/autocomplete` (local records only: those with a `record_id`), and offers a
 * full search for the text. An action whose name the text begins comes first, so "new" and Enter
 * starts a record; otherwise Enter searches for the text. Fully keyboard operable: arrows move
 * through the options (wrapping), Enter runs the active one, Escape leaves "New record"'s class
 * list and otherwise closes; focus returns where it was.
 *
 * "New record" lists the classes that have a UI Profile, the common ones first, each with a few
 * words on what it is for (people who know their collection do not all know "Linguistic Object"),
 * and creates an empty record of the chosen one (`POST /api/records`), then opens it. The header
 * also has a "New record" button of its own (issue #383: under "Commands" nobody found it), which
 * opens the palette at that list; Escape then closes it.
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
  /** Opened by the header's "New record": Escape closes it; there is no list to go back to. */
  const [direct, setDirect] = useState(false);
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
  const mayCreate = can("edit_draft");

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
    setDirect(false);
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
        .map((recordClass) => ({
          recordClass,
          label: className(recordClass),
          detail: t(`palette.class_hints.${recordClass}`, { defaultValue: "" }),
        }))
        .filter(({ label }) => matches(label, typed))
        .sort(
          (a, b) =>
            classRank(a.recordClass) - classRank(b.recordClass) || a.label.localeCompare(b.label),
        )
        .map(({ recordClass, label, detail }) => ({
          key: `class:${recordClass}`,
          group: "classes",
          label,
          detail: detail === "" ? undefined : detail,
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
    /** Actions the typed text begins: they go before "Search for", so that Enter runs them. */
    const first: Option[] = [];
    for (const action of ACTIONS) {
      // With text typed, "Search for …" is the search.
      if (action.id === "search" && typed !== "") {
        continue;
      }
      if (action.permission !== undefined && !can(action.permission)) {
        continue;
      }
      const label = t(`palette.actions.${action.id}`);
      if (!matches(label, typed)) {
        continue;
      }
      const path = action.path;
      (begins(label, typed) ? first : found).push({
        key: `action:${action.id}`,
        group: "actions",
        label,
        run:
          path === undefined
            ? () => {
                setMode("new");
                setText("");
                setActive(0);
              }
            : () => go(path),
      });
    }
    if (typed !== "") {
      found.unshift({
        key: "search-text",
        group: "actions",
        label: t("palette.search_for", { text: typed }),
        run: () => go(textSearchPath(typed)),
      });
    }
    found.unshift(...first);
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
      options[current]?.run();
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
    } else if (mode === "new" && !direct) {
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
      {mayCreate && (
        <button
          type="button"
          className={HEADER_PRIMARY_BUTTON}
          onClick={() => {
            setMode("new");
            setDirect(true);
            setOpen(true);
          }}
        >
          <svg
            viewBox="0 0 20 20"
            className="size-4"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M10 4v12M4 10h12" />
          </svg>
          {t("palette.new_record")}
        </button>
      )}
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
                  ? t(direct ? "palette.new_hint_direct" : "palette.new_hint")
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
                      className="flex min-h-6 cursor-pointer flex-wrap items-baseline gap-x-2 rounded-control px-2 py-1.5 text-ink hover:bg-accent-tint aria-selected:bg-accent-tint-strong"
                      // Keep the focus in the input.
                      onMouseDown={(event) => event.preventDefault()}
                      onClick={() => {
                        setActive(index);
                        option.run();
                      }}
                    >
                      <span>{option.label}</span>
                      {option.detail !== undefined && (
                        <span className="text-sm text-ink-muted">{option.detail}</span>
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
