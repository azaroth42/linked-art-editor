import { type ReactNode, useMemo } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import type { UiProfile, VocabBundle } from "../api/hooks/editing.ts";
import { useEditorRecord } from "../api/hooks/records.ts";
import { useAuth } from "../app/useAuth.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { useRecordDoc } from "../crdt/useRecordDoc.ts";
import { type GridColumnSlot, useProfileWidgetEnv } from "../editor/profileSlots.ts";
import { FormReadyContext } from "../editor/valuesFirst.ts";
import { widgetFor } from "../editor/widgets/registry.ts";
import { WidgetEnvContext } from "../widgets/environment.ts";
import { ERROR, HELP, SMALL_BUTTON } from "../widgets/styles.ts";
import { collectReferenceLabels } from "../widgets/vocab.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";

interface GridRowEditorProps {
  recordId: string;
  title: string;
  profile: UiProfile;
  columns: readonly GridColumnSlot[];
  bundle: VocabBundle | null;
  /** What the concept records here state (`useRecognisedConcepts`, read once by the Grid). */
  known: EquivalentsOf;
  profileClasses: ReadonlySet<string> | null;
  /** The row's selection checkbox cell (the same as when the row is closed). */
  selectCell: ReactNode;
  onClose: () => void;
}

interface OpenCellsProps {
  doc: Y.Doc;
  origin: object;
  disabled: boolean;
  profile: UiProfile;
  columns: readonly GridColumnSlot[];
  bundle: VocabBundle | null;
  known: EquivalentsOf;
  refLabels: ReadonlyMap<string, string>;
  profileClasses: ReadonlySet<string> | null;
}

/** The row's cells as slot widgets on the live draft, in the editor's widget environment. */
function OpenCells({ columns, ...options }: OpenCellsProps) {
  const env = useProfileWidgetEnv(options);
  return (
    <WidgetEnvContext.Provider value={env}>
      {columns.map(({ slot }) => {
        const Widget = widgetFor(slot.widget);
        return (
          <td key={slot.id} className="min-w-64">
            <div data-slot={slot.id}>
              <Widget slot={slot} base={null} />
            </div>
          </td>
        );
      })}
    </WidgetEnvContext.Provider>
  );
}

/**
 * An "opened" Grid row (Step 2.8): the record's draft is attached (`useRecordDoc`, the same live
 * session as the editor's) and each column's slot widget is drawn in its cell, so the row is
 * edited in place. Edits go to the draft (with the session's local origin); they are published
 * from the editor or with the Grid's "Batch publish".
 */
export function GridRowEditor({
  recordId,
  title,
  profile,
  columns,
  bundle,
  known,
  profileClasses,
  selectCell,
  onClose,
}: GridRowEditorProps) {
  const { t } = useTranslation("grid");
  const errorMessage = useErrorMessage();
  const { user, can } = useAuth();
  const record = useEditorRecord(recordId);
  const live = useRecordDoc({
    recordId,
    epoch: record.data?.draftEpoch ?? null,
    user: user === null ? null : { id: user.id, displayName: user.display_name },
  });
  const jsonld = record.data?.jsonld;
  const refLabels = useMemo(() => collectReferenceLabels(jsonld ?? null), [jsonld]);
  const doc = live.session?.doc ?? null;
  const ended = live.closeCode !== null;
  const disabled = !can("edit_draft") || live.readOnly || ended || !live.synced;
  const status = record.isError
    ? (errorMessage(record.error) ?? t("row.load_error"))
    : ended
      ? t("row.ended")
      : live.synced
        ? live.readOnly
          ? t("row.read_only")
          : t("row.editing")
        : t("row.connecting");

  return (
    <tr className="bg-accent-tint" data-testid="grid-row" data-record={recordId} data-open="true">
      {selectCell}
      <th scope="row">
        <div className="flex flex-col items-start gap-1">
          <span className="font-medium text-ink">{title}</span>
          <span className={record.isError || ended ? ERROR : HELP} role="status">
            {status}
          </span>
          <button
            type="button"
            className={SMALL_BUTTON}
            aria-label={t("row.close_named", { title })}
            onClick={onClose}
          >
            {t("row.close")}
          </button>
        </div>
      </th>
      {doc !== null && live.session !== null ? (
        <FormReadyContext.Provider value={live.synced}>
          <OpenCells
            doc={doc}
            origin={live.session.localOrigin}
            disabled={disabled}
            profile={profile}
            columns={columns}
            bundle={bundle}
            known={known}
            refLabels={refLabels}
            profileClasses={profileClasses}
          />
        </FormReadyContext.Provider>
      ) : (
        <td colSpan={columns.length} className="text-ink-muted">
          {t("row.connecting")}
        </td>
      )}
    </tr>
  );
}
