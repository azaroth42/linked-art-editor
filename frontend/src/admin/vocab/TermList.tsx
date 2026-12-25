import {
  type Announcements,
  closestCenter,
  DndContext,
  type DragEndEvent,
  KeyboardSensor,
  PointerSensor,
  type UniqueIdentifier,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import {
  SortableContext,
  sortableKeyboardCoordinates,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../api/client.ts";
import type { BatchView } from "../../api/hooks/batches.ts";
import { CARD, PANEL_HEADING, PRIMARY_BUTTON, SECONDARY_BUTTON } from "../../app/styles.ts";
import { useAuth } from "../../app/useAuth.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { useLanguageOrder } from "../../app/useLanguageOrder.ts";
import { BatchReviewDialog } from "../../grid/BatchReviewDialog.tsx";
import type { VocabBundle } from "../../vocab/useVocabBundle.ts";
import { ERROR, FIELD, HELP, INPUT, LABEL } from "../../widgets/styles.ts";
import { findTerm } from "../../widgets/vocab.ts";
import {
  type AdminValueSet,
  type EditedTerm,
  editedTerms,
  moveItem,
  termBody,
  termTitle,
} from "./editing.ts";
import { ProblemList } from "./ProblemList.tsx";
import { ReplaceTermDialog } from "./ReplaceTermDialog.tsx";
import { SortableTermRow } from "./SortableTermRow.tsx";
import { termUsageKey, useSaveTerms, useTermUsage } from "./useVocabAdmin.ts";

const URI = /^https?:\/\/\S+$/;

/**
 * The ordered terms of a Value Set (every term of an enumerated set, the pinned shortlist of a
 * rule set), edited locally and saved as a whole with `PUT /api/vocab/{id}/terms`: reorder (drag,
 * keyboard drag, Move up / Move down), deprecate, curate labels and scope notes, add by URI,
 * remove. Usage counts come from `GET /api/vocab/{id}/usage`. **Replace Across Records** (with
 * `publish`) stages a `vocab_migrate` batch edit for a saved term and reviews it (Step 2.8).
 */
export function TermList({
  valueSet,
  bundle,
}: {
  valueSet: AdminValueSet;
  bundle: VocabBundle | null;
}) {
  const { t } = useTranslation("vocab_admin");
  const errorMessage = useErrorMessage();
  const order = useLanguageOrder();
  const shownTitle = (term: EditedTerm) =>
    termTitle(term, order, findTerm(bundle, term.uri)?.label);
  const ids = useId();
  const stored = useMemo(() => editedTerms(valueSet), [valueSet]);
  const [terms, setTerms] = useState<EditedTerm[]>(stored);
  const [adding, setAdding] = useState("");
  const [addError, setAddError] = useState<string | null>(null);
  const save = useSaveTerms(valueSet.id);
  const usage = useTermUsage(valueSet.id);
  const queryClient = useQueryClient();
  const mayReplace = useAuth().can("publish");
  const [replacing, setReplacing] = useState<EditedTerm | null>(null);
  const [review, setReview] = useState<BatchView | null>(null);
  const counts = useMemo(
    () => new Map((usage.data ?? []).map((entry) => [entry.uri, entry.count])),
    [usage.data],
  );
  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const dirty = JSON.stringify(terms.map(termBody)) !== JSON.stringify(stored.map(termBody));
  const titleOf = (id: UniqueIdentifier) => {
    const term = terms.find((item) => item.uri === id);
    return term === undefined ? String(id) : shownTitle(term);
  };
  const positionOf = (id: UniqueIdentifier) => terms.findIndex((item) => item.uri === id) + 1;

  const update = (next: EditedTerm[]) => {
    save.reset();
    setTerms(next);
  };
  const onDragEnd = ({ active, over }: DragEndEvent) => {
    if (over !== null && active.id !== over.id) {
      update(moveItem(terms, positionOf(active.id) - 1, positionOf(over.id) - 1));
    }
  };
  const onAdd = (event: FormEvent) => {
    event.preventDefault();
    const uri = adding.trim();
    if (!URI.test(uri)) {
      setAddError(t("terms.add_invalid"));
      return;
    }
    if (terms.some((term) => term.uri === uri)) {
      setAddError(t("terms.add_duplicate"));
      return;
    }
    setAddError(null);
    setAdding("");
    update([
      ...terms,
      {
        uri,
        label: null,
        scope_note: null,
        is_default: false,
        deprecated: false,
        flags: null,
        default_label: uri,
      },
    ]);
  };

  const announcements: Announcements = {
    onDragStart: ({ active }) =>
      t("dnd.picked_up", {
        label: titleOf(active.id),
        position: positionOf(active.id),
        count: terms.length,
      }),
    onDragOver: ({ active, over }) =>
      over === null
        ? t("dnd.not_over", { label: titleOf(active.id) })
        : t("dnd.moved", {
            label: titleOf(active.id),
            position: positionOf(over.id),
            count: terms.length,
          }),
    onDragEnd: ({ active, over }) =>
      over === null
        ? t("dnd.dropped_nowhere", { label: titleOf(active.id) })
        : t("dnd.dropped", {
            label: titleOf(active.id),
            position: positionOf(over.id),
            count: terms.length,
          }),
    onDragCancel: ({ active }) => t("dnd.cancelled", { label: titleOf(active.id) }),
  };

  return (
    <section className={`${CARD} flex flex-col gap-3`} aria-labelledby={`${ids}-heading`}>
      <h3 id={`${ids}-heading`} className={PANEL_HEADING}>
        {valueSet.mode === "rule" ? t("terms.heading_pinned") : t("terms.heading")}
      </h3>
      <p className={HELP}>{t("terms.help")}</p>
      {usage.isError && <p className={HELP}>{t("terms.usage_failed")}</p>}
      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragEnd={onDragEnd}
        accessibility={{
          announcements,
          screenReaderInstructions: { draggable: t("dnd.instructions") },
        }}
      >
        <SortableContext
          items={terms.map((term) => term.uri)}
          strategy={verticalListSortingStrategy}
        >
          <ol className="flex flex-col gap-2" aria-label={t("terms.list", { count: terms.length })}>
            {terms.map((term, index) => (
              <SortableTermRow
                key={term.uri}
                term={term}
                title={shownTitle(term)}
                index={index}
                count={terms.length}
                usage={usage.isSuccess ? (counts.get(term.uri) ?? 0) : undefined}
                onMove={(from, to) => update(moveItem(terms, from, to))}
                onChange={(changed) =>
                  update(terms.map((item) => (item.uri === changed.uri ? changed : item)))
                }
                onRemove={() => update(terms.filter((item) => item.uri !== term.uri))}
                onReplace={
                  mayReplace && stored.some((item) => item.uri === term.uri)
                    ? () => setReplacing(term)
                    : undefined
                }
              />
            ))}
          </ol>
        </SortableContext>
      </DndContext>
      <form className="flex flex-wrap items-end gap-2" onSubmit={onAdd}>
        <div className={`${FIELD} min-w-64 flex-1`}>
          <label htmlFor={`${ids}-add`} className={LABEL}>
            {t("terms.add_label")}
          </label>
          <input
            id={`${ids}-add`}
            className={INPUT}
            type="url"
            value={adding}
            aria-invalid={addError !== null}
            aria-describedby={addError !== null ? `${ids}-add-error` : undefined}
            onChange={(event) => setAdding(event.target.value)}
          />
        </div>
        <button type="submit" className={SECONDARY_BUTTON}>
          {t("terms.add")}
        </button>
        {addError !== null && (
          <p id={`${ids}-add-error`} className={`${ERROR} w-full`}>
            {addError}
          </p>
        )}
      </form>
      {save.error !== null && (
        <div className={ERROR}>
          <p>{errorMessage(save.error) ?? t("terms.save_failed")}</p>
          {save.error instanceof ApiError && <ProblemList params={save.error.params} />}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className={PRIMARY_BUTTON}
          disabled={!dirty || save.isPending}
          onClick={() => save.mutate(terms.map(termBody))}
        >
          {t("terms.save")}
        </button>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={!dirty || save.isPending}
          onClick={() => update(stored)}
        >
          {t("terms.discard")}
        </button>
        {dirty && <p className={HELP}>{t("terms.unsaved")}</p>}
        {!dirty && save.isSuccess && <p className={HELP}>{t("terms.saved")}</p>}
      </div>
      {replacing !== null && (
        <ReplaceTermDialog
          term={{ uri: replacing.uri, title: shownTitle(replacing) }}
          others={stored
            .filter((item) => item.uri !== replacing.uri)
            .map((item) => ({ uri: item.uri, title: shownTitle(item), label: item.default_label }))}
          onStaged={(batch) => {
            setReplacing(null);
            setReview(batch);
          }}
          onClose={() => setReplacing(null)}
        />
      )}
      {review !== null && (
        <BatchReviewDialog
          batch={review}
          onClose={(changed) => {
            setReview(null);
            if (changed) {
              void queryClient.invalidateQueries({ queryKey: termUsageKey(valueSet.id) });
            }
          }}
        />
      )}
    </section>
  );
}
