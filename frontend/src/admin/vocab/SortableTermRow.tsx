import { useSortable } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { BADGE, HELP, REMOVE_BUTTON, SMALL_BUTTON } from "../../widgets/styles.ts";
import type { EditedTerm } from "./editing.ts";
import { LangMapField } from "./LangMapField.tsx";

interface SortableTermRowProps {
  term: EditedTerm;
  /** What the row shows as the term's name. */
  title: string;
  index: number;
  count: number;
  /** How often published records use the term; `undefined` while unknown. */
  usage: number | undefined;
  onMove: (from: number, to: number) => void;
  onChange: (term: EditedTerm) => void;
  onRemove: () => void;
  /** Open Replace Across Records; without it the button is disabled (no `publish`, or unsaved). */
  onReplace?: (() => void) | undefined;
}

/** A six-dot grip: the drag handle's icon. */
function GripIcon() {
  return (
    <svg aria-hidden="true" viewBox="0 0 12 16" className="size-4 fill-current">
      {[3, 9].flatMap((x) =>
        [3, 8, 13].map((y) => <circle key={`${String(x)}-${String(y)}`} cx={x} cy={y} r={1.5} />),
      )}
    </svg>
  );
}

/**
 * One term of the Vocabulary Manager's term list (spec §7.4). It can be reordered three ways:
 * dragged by its handle (`@dnd-kit`, pointer), moved with the keyboard through the same handle
 * (Space or Enter picks it up, arrows move it, Space or Enter drops it, Escape cancels), or moved
 * one place with **Move up** / **Move down** (a single pointer, SC 2.5.7). The deprecate toggle
 * shows how often published records use the term; **Replace Across Records** (Step 2.8) replaces
 * it in every published record that refers to it, through a reviewed batch edit; it needs
 * `publish` and a saved term. The curated label and scope note
 * open below the row.
 */
export function SortableTermRow({
  term,
  title,
  index,
  count,
  usage,
  onMove,
  onChange,
  onRemove,
  onReplace,
}: SortableTermRowProps) {
  const { t } = useTranslation("vocab_admin");
  const ids = useId();
  const [open, setOpen] = useState(false);
  const up = useRef<HTMLButtonElement>(null);
  const down = useRef<HTMLButtonElement>(null);
  const {
    attributes,
    listeners,
    setNodeRef,
    setActivatorNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    id: term.uri,
    attributes: { roleDescription: t("terms.sortable") },
  });
  const style = { transform: CSS.Transform.toString(transform), transition };
  const usageText =
    usage === undefined ? t("terms.usage_unknown") : t("terms.usage", { count: usage });

  const move = (to: number) => {
    onMove(index, to);
    // A button that the move disables would drop the focus; keep it on the row.
    if (to === 0) {
      down.current?.focus();
    } else if (to === count - 1) {
      up.current?.focus();
    }
  };

  return (
    <li
      ref={setNodeRef}
      style={style}
      className={`flex flex-col gap-2 rounded-control border border-line bg-paper p-3 ${isDragging ? "shadow-popover" : ""}`}
      data-testid="vocab-term"
      data-uri={term.uri}
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          ref={setActivatorNodeRef}
          className={`${SMALL_BUTTON} cursor-grab`}
          aria-label={t("terms.drag", { label: title })}
          {...attributes}
          {...listeners}
        >
          <GripIcon />
        </button>
        <div className="flex min-w-0 flex-1 flex-col">
          <span className="font-medium text-ink" data-testid="vocab-term-title">
            {title}
            {term.deprecated === true && (
              <span className={`${BADGE} ms-2`}>{t("terms.deprecated_badge")}</span>
            )}
            {term.is_default === true && (
              <span className={`${BADGE} ms-2`}>{t("terms.default_badge")}</span>
            )}
          </span>
          <span className="truncate text-xs text-ink-muted">{term.uri}</span>
        </div>
        <button
          ref={up}
          type="button"
          className={SMALL_BUTTON}
          disabled={index === 0}
          aria-label={t("terms.move_up_named", { label: title })}
          onClick={() => move(index - 1)}
        >
          {t("terms.move_up")}
        </button>
        <button
          ref={down}
          type="button"
          className={SMALL_BUTTON}
          disabled={index === count - 1}
          aria-label={t("terms.move_down_named", { label: title })}
          onClick={() => move(index + 1)}
        >
          {t("terms.move_down")}
        </button>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <label className="inline-flex min-h-6 items-center gap-2">
          <input
            type="checkbox"
            className="size-4"
            checked={term.deprecated === true}
            aria-label={t("terms.deprecated_named", { label: title })}
            aria-describedby={`${ids}-usage`}
            onChange={(event) =>
              onChange({
                ...term,
                deprecated: event.target.checked,
                is_default: event.target.checked ? false : term.is_default,
              })
            }
          />
          {t("terms.deprecated")}
        </label>
        <span id={`${ids}-usage`} className={HELP} data-testid="vocab-term-usage">
          {usageText}
        </span>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={onReplace === undefined}
          aria-label={t("terms.replace_named", { label: title })}
          aria-describedby={onReplace === undefined ? `${ids}-replace` : undefined}
          onClick={onReplace}
        >
          {t("terms.replace")}
        </button>
        {onReplace === undefined && (
          <span id={`${ids}-replace`} className="sr-only">
            {t("terms.replace_unavailable")}
          </span>
        )}
        <button
          type="button"
          className={SMALL_BUTTON}
          aria-label={t("terms.edit_named", { label: title })}
          aria-expanded={open}
          aria-controls={`${ids}-details`}
          onClick={() => setOpen((value) => !value)}
        >
          {t("terms.edit")}
        </button>
        <button
          type="button"
          className={REMOVE_BUTTON}
          aria-label={t("terms.remove_named", { label: title })}
          onClick={onRemove}
        >
          {t("terms.remove")}
        </button>
      </div>
      <div id={`${ids}-details`} hidden={!open} className="flex flex-col gap-3 ps-2">
        {open && (
          <>
            <LangMapField
              label={t("terms.label_override")}
              value={term.label ?? null}
              onChange={(label) => onChange({ ...term, label })}
            />
            <LangMapField
              label={t("terms.scope_note")}
              value={term.scope_note ?? null}
              multiline
              onChange={(scopeNote) => onChange({ ...term, scope_note: scopeNote })}
            />
            <label className="inline-flex min-h-6 items-center gap-2">
              <input
                type="checkbox"
                className="size-4"
                checked={term.is_default === true}
                disabled={term.deprecated === true}
                onChange={(event) => onChange({ ...term, is_default: event.target.checked })}
              />
              {t("terms.is_default")}
            </label>
          </>
        )}
      </div>
    </li>
  );
}
