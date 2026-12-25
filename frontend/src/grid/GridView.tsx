import { useQueries, useQueryClient } from "@tanstack/react-query";
import {
  type ColumnDef,
  getCoreRowModel,
  type Row,
  type RowSelectionState,
  useReactTable,
} from "@tanstack/react-table";
import { type ReactNode, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";

import { type BatchView, useSelection } from "../api/hooks/batches.ts";
import { useProfile, useProfileClasses } from "../api/hooks/editing.ts";
import { fetchEditorRecord } from "../api/hooks/records.ts";
import { EMPTY, PAGE_HEADING, SECONDARY_BUTTON, STANDALONE_LINK, TABLE } from "../app/styles.ts";
import { useAuth } from "../app/useAuth.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import type { Reader } from "../crdt/displayLabel.ts";
import { ENGLISH } from "../crdt/languageOrder.ts";
import { type GridColumnSlot, gridColumnsFor } from "../editor/profileSlots.ts";
import { SEARCH_PATH } from "../search/searchParams.ts";
import { useRecognisedConcepts } from "../vocab/useRecognisedConcepts.ts";
import { useVocabBundle } from "../vocab/useVocabBundle.ts";
import { useLanguage } from "../widgets/environment.ts";
import { ERROR, HELP, SMALL_BUTTON } from "../widgets/styles.ts";
import type { PartSummary } from "../widgets/provenance.ts";
import type { PublicationSummary } from "../widgets/publication.ts";
import { collectReferenceLabels, localized, referenceLabel } from "../widgets/vocab.ts";
import { BatchPublishDialog } from "./BatchPublishDialog.tsx";
import { BatchReviewDialog } from "./BatchReviewDialog.tsx";
import {
  cellReferences,
  cellTexts,
  type ContributorSummary,
  contributorSummaries,
  type DimensionSummary,
  dimensionSummaries,
  dominantClass,
  isFillable,
  languageCell,
  provenanceCell,
  publicationCell,
  recordTitle,
} from "./cells.ts";
import { FillDownDialog, type FillValue } from "./FillDownDialog.tsx";
import { FindReplaceDialog, type KnownReference } from "./FindReplaceDialog.tsx";
import { gridSelector } from "./gridParams.ts";
import { GridRowEditor } from "./GridRowEditor.tsx";

/** Rows per page. */
export const PAGE_SIZE = 50;

type Json = Record<string, unknown>;

/** One row: a record of the selection, once loaded. */
interface GridRow {
  id: string;
  record: Json | null;
  failed: boolean;
  title: string;
  labels: ReadonlyMap<string, string>;
  /** What its texts are chosen by. */
  reader: Reader;
}

type Dialog =
  | {
      kind: "fill";
      slot: GridColumnSlot["slot"];
      values: FillValue[];
      targets: Map<string, string[]>;
    }
  | { kind: "replace" }
  | { kind: "publish"; rows: Map<string, string> }
  | { kind: "review"; batch: BatchView };

/**
 * A header or cell of a column definition, called as a plain function. `flexRender` would mount
 * it as a component, and the columns are rebuilt on every render (they close over the page's
 * state), so every cell would be a new component type each time and be remounted, losing the
 * element a click or the focus is on. The cell functions here use no hooks.
 */
function renderCell<C>(content: string | ((context: C) => ReactNode) | undefined, context: C) {
  return typeof content === "function" ? content(context) : content;
}

/** A page's record queries as the rows need them (stable: `combine` keeps the identity). */
function loadedRecords(
  results: { data?: { jsonld: Json; labelLanguage: string } | undefined; isError: boolean }[],
): { record: Json | null; labelLanguage: string; failed: boolean }[] {
  return results.map(({ data, isError }) => ({
    record: data?.jsonld ?? null,
    labelLanguage: data?.labelLanguage ?? ENGLISH,
    failed: isError,
  }));
}

const NOT_LOADED = { record: null, labelLanguage: ENGLISH, failed: false };

/** The query key of a Grid row's record. */
export function gridRecordKey(id: string) {
  return ["grid", "records", id] as const;
}

/**
 * `/grid`: the Grid view (Step 2.8, spec §6). The URL names the records (`gridParams.ts`: a
 * `Set`, a search of the workbench, or ids); `POST /api/batches/selection` resolves them. Rows
 * are paged ({@link PAGE_SIZE}); the columns are the UI Profile's grid columns for the class most
 * rows have. Cells are read-only text of the published record until the row is **opened**: the
 * row then attaches the record's draft and draws each column's slot widget in its cell
 * (`GridRowEditor`).
 *
 * With `publish`, three batch actions: **Fill down** (copy a reference cell to the selected
 * rows), **Find and replace** (in the selected rows or the whole Grid), both staged as a batch
 * edit and committed from a review dialog; and **Batch publish** (each selected row's draft is
 * checked and published in turn, with a report per row).
 */
export function GridView() {
  const { t } = useTranslation("grid");
  useDocumentTitle(t("title"));
  const errorMessage = useErrorMessage();
  const language = useLanguage();
  const order = useLanguageOrder();
  const { known: concepts, settled } = useRecognisedConcepts();
  const queryClient = useQueryClient();
  const { can } = useAuth();
  const mayPublish = can("publish");
  const mayEdit = can("edit_draft");
  const [params] = useSearchParams();
  const selector = useMemo(() => gridSelector(params), [params]);
  const selection = useSelection(selector);
  const ids = useMemo(() => selection.data?.record_ids ?? [], [selection.data]);
  const [page, setPage] = useState(0);
  const pages = Math.max(1, Math.ceil(ids.length / PAGE_SIZE));
  const current = Math.min(page, pages - 1);
  const pageIds = useMemo(
    () => ids.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE),
    [ids, current],
  );
  const loaded = useQueries({
    queries: pageIds.map((id) => ({
      queryKey: gridRecordKey(id),
      queryFn: () => fetchEditorRecord(id),
      retry: false,
      refetchOnWindowFocus: false,
    })),
    combine: loadedRecords,
  });
  // The table's data keeps its identity until a record loads: a new array on every render would
  // make TanStack Table rebuild its row model each time.
  const rows = useMemo(
    () =>
      pageIds.map((id, index): GridRow => {
        const { record, labelLanguage, failed } = loaded[index] ?? NOT_LOADED;
        const reader = { order, labelLanguage, known: concepts };
        return {
          id,
          record,
          failed,
          // Not before the concepts here are known: it could be another name than the server's.
          title: (record === null || !settled ? null : recordTitle(record, reader)) ?? id,
          labels: collectReferenceLabels(record),
          reader,
        };
      }),
    [pageIds, loaded, order, concepts, settled],
  );
  const recordClass = dominantClass(
    rows.flatMap((row) => (row.record === null ? [] : [row.record])),
  );
  const profile = useProfile(recordClass);
  const profileClasses = useProfileClasses();
  const vocab = useVocabBundle();
  const bundle = vocab.bundle;
  const slots = profile.data === undefined ? [] : gridColumnsFor(profile.data);
  const [rowSelection, setRowSelection] = useState<RowSelectionState>({});
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const selectedIds = Object.keys(rowSelection).filter((id) => rowSelection[id] === true);
  const titles = new Map(rows.map((row) => [row.id, row.title]));

  const names = new Intl.ListFormat(language, { type: "conjunction" });
  const listing = new Intl.ListFormat(language, { type: "unit", style: "short" });
  /** A contributor of a `production` cell: "Rembrandt (Artist)", "after Homer". */
  const contributorText = (contributor: ContributorSummary): string => {
    const after =
      contributor.after.length === 0
        ? []
        : [t("cell.after", { names: names.format(contributor.after) })];
    const who = names.format([...contributor.agents, ...after]);
    return contributor.roles.length === 0
      ? who
      : t("cell.contributor", { names: who, roles: names.format(contributor.roles) });
  };
  /** A dimension of a `dimension` cell: "Height 33.5 centimeters (Sheet)". */
  const dimensionText = (dimension: DimensionSummary): string => {
    const measured =
      dimension.types.length === 0
        ? dimension.amount
        : t("cell.dimension", { types: names.format(dimension.types), amount: dimension.amount });
    return dimension.parts.length === 0
      ? measured
      : t("cell.dimension_part", { dimension: measured, parts: names.format(dimension.parts) });
  };
  /**
   * An activity of a `publication` cell: "Meulenhoff International, Amsterdam, 1969"; an
   * activity of another type is prefixed with it ("Editing: M. Gorniak").
   */
  const publicationText = (activity: PublicationSummary): string => {
    const parts = [...activity.agents, ...activity.places];
    if (activity.date !== null) {
      parts.push(activity.date);
    }
    const details = listing.format(parts);
    if (activity.publication || activity.types.length === 0) {
      return details;
    }
    const types = names.format(activity.types);
    return details === "" ? types : t("cell.activity", { types, details });
  };

  const amounts = new Intl.NumberFormat(language);
  /**
   * A part of a `provenance` cell: "Acquisition: Spring, Manet → Proust", "Payment: 3,000 French
   * Francs, Proust → Manet".
   */
  const partText = (part: PartSummary): string => {
    const details: string[] = [];
    if (part.objects.length > 0) {
      details.push(names.format(part.objects));
    }
    if (part.amount !== null) {
      const value = amounts.format(part.amount.value);
      details.push(part.amount.currency === null ? value : `${value} ${part.amount.currency}`);
    }
    if (part.from.length > 0 || part.to.length > 0) {
      details.push(
        t("cell.transfer", { from: names.format(part.from), to: names.format(part.to) }),
      );
    }
    const kind = t(`cell.parts.${part.type}`, { defaultValue: part.type });
    return details.length === 0
      ? kind
      : t("cell.activity", { types: kind, details: listing.format(details) });
  };

  const fillDown = (source: GridRow, slot: GridColumnSlot["slot"]) => {
    if (source.record === null) {
      return;
    }
    const values = cellReferences(source.record, slot).map((reference) => ({
      reference,
      label: referenceLabel(reference, bundle, source.labels, order),
    }));
    const targets = new Map<string, string[]>();
    for (const row of rows) {
      if (row.id !== source.id && rowSelection[row.id] === true && row.record !== null) {
        targets.set(
          row.id,
          cellReferences(row.record, slot).map((reference) => reference.id),
        );
      }
    }
    setDialog({ kind: "fill", slot, values, targets });
  };

  const fillTargets = rows.filter((row) => rowSelection[row.id] === true).length;

  const columns: ColumnDef<GridRow>[] = [
    {
      id: "select",
      header: ({ table }) => (
        <input
          type="checkbox"
          className="size-4"
          aria-label={t("select_page")}
          checked={table.getIsAllRowsSelected()}
          ref={(input) => {
            if (input !== null) {
              input.indeterminate = table.getIsSomeRowsSelected();
            }
          }}
          onChange={table.getToggleAllRowsSelectedHandler()}
        />
      ),
      cell: ({ row }) => (
        <input
          type="checkbox"
          className="size-4"
          aria-label={t("select_row", { title: row.original.title })}
          checked={row.getIsSelected()}
          onChange={row.getToggleSelectedHandler()}
        />
      ),
    },
    {
      id: "record",
      header: () => t("record"),
      cell: ({ row }) => (
        <div className="flex flex-col items-start gap-1">
          <Link to={`/edit/${row.original.id}`} className={STANDALONE_LINK}>
            {row.original.title}
          </Link>
          {row.original.failed && <span className={ERROR}>{t("row.load_error")}</span>}
          {row.original.record !== null &&
            recordClass !== null &&
            row.original.record.type !== recordClass && (
              <span className={HELP}>
                {t("row.other_class", { class: String(row.original.record.type) })}
              </span>
            )}
          {mayEdit && row.original.record !== null && (
            <button
              type="button"
              className={SMALL_BUTTON}
              aria-label={t("row.open_named", { title: row.original.title })}
              onClick={() => setOpened((before) => new Set(before).add(row.original.id))}
            >
              {t("row.open")}
            </button>
          )}
        </div>
      ),
    },
    ...slots.map(({ slot, label }): ColumnDef<GridRow> => ({
      id: slot.id,
      header: () => localized(label, language),
      cell: ({ row }) => {
        const record = row.original.record;
        if (record === null) {
          return null;
        }
        const { labels, reader } = row.original;
        let texts: string[];
        if (slot.widget === "production") {
          texts = contributorSummaries(record, slot, bundle, labels, reader).map(contributorText);
        } else if (slot.widget === "dimension") {
          texts = dimensionSummaries(record, slot, bundle, labels, reader).map(dimensionText);
        } else if (slot.widget === "publication") {
          texts = publicationCell(record, slot, bundle, labels, reader)
            .map(publicationText)
            .filter((text) => text !== "");
        } else if (slot.widget === "provenance") {
          texts = provenanceCell(record, slot, bundle, labels, reader).map(partText);
        } else if (slot.widget === "language") {
          texts = languageCell(record, slot, bundle, labels, reader, language);
        } else {
          texts = cellTexts(record, slot, bundle, labels, reader);
        }
        const fillable = mayPublish && isFillable(slot) && cellReferences(record, slot).length > 0;
        const others = fillTargets - (rowSelection[row.original.id] === true ? 1 : 0);
        return (
          <div className="flex flex-col items-start gap-1">
            {texts.length > 0 && (
              <ul className="flex flex-col">
                {texts.map((text, index) => (
                  <li key={`${String(index)}-${text}`}>{text}</li>
                ))}
              </ul>
            )}
            {fillable && (
              <button
                type="button"
                className={SMALL_BUTTON}
                disabled={others === 0}
                aria-label={t("fill.button_named", {
                  column: localized(label, language),
                  title: row.original.title,
                })}
                onClick={() => fillDown(row.original, slot)}
              >
                {t("fill.button")}
              </button>
            )}
          </div>
        );
      },
    })),
  ];

  const table = useReactTable({
    data: rows,
    columns,
    getRowId: (row) => row.id,
    getCoreRowModel: getCoreRowModel(),
    state: { rowSelection },
    onRowSelectionChange: setRowSelection,
    enableRowSelection: true,
    // The Grid pages itself; the table must never reset a page index of its own.
    manualPagination: true,
    autoResetPageIndex: false,
  });

  const reload = () => {
    setOpened(new Set());
    void queryClient.invalidateQueries({ queryKey: ["grid"] });
    void queryClient.invalidateQueries({ queryKey: ["batches", "selection"] });
  };

  const staged = (batch: BatchView) => setDialog({ kind: "review", batch });

  const known: KnownReference[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    for (const { slot } of slots) {
      for (const reference of row.record === null ? [] : cellReferences(row.record, slot)) {
        if (!seen.has(reference.id)) {
          seen.add(reference.id);
          known.push({
            id: reference.id,
            type: reference.type,
            label: referenceLabel(reference, bundle, row.labels, order),
          });
        }
      }
    }
  }

  const renderRow = (row: Row<GridRow>) => {
    const cells = row.getVisibleCells();
    const selectCell = cells[0];
    if (opened.has(row.id) && profile.data !== undefined) {
      return (
        <GridRowEditor
          key={row.id}
          recordId={row.id}
          title={row.original.title}
          profile={profile.data}
          columns={slots}
          bundle={bundle}
          profileClasses={profileClasses.data ?? null}
          selectCell={
            selectCell === undefined ? null : (
              <td>{renderCell(selectCell.column.columnDef.cell, selectCell.getContext())}</td>
            )
          }
          onClose={() =>
            setOpened((before) => {
              const next = new Set(before);
              next.delete(row.id);
              return next;
            })
          }
        />
      );
    }
    return (
      <tr key={row.id} data-testid="grid-row" data-record={row.id}>
        {cells.map((cell) =>
          cell.column.id === "record" ? (
            <th key={cell.id} scope="row">
              {renderCell(cell.column.columnDef.cell, cell.getContext())}
            </th>
          ) : (
            <td key={cell.id} data-column={cell.column.id}>
              {renderCell(cell.column.columnDef.cell, cell.getContext())}
            </td>
          ),
        )}
      </tr>
    );
  };

  if (selector === null) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className={PAGE_HEADING}>{t("title")}</h1>
        <p className="text-ink">{t("no_selector")}</p>
        <Link to={SEARCH_PATH} className={STANDALONE_LINK}>
          {t("to_search")}
        </Link>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("title")}</h1>
      {selection.isPending && <p className="text-ink-muted">{t("loading")}</p>}
      {selection.isError && (
        <p className={ERROR}>{errorMessage(selection.error) ?? t("unavailable")}</p>
      )}
      {selection.isSuccess && (
        <>
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-ink" role="status" data-testid="grid-count">
              {t("count", { count: ids.length, selected: selectedIds.length })}
            </p>
            {mayPublish && (
              <>
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  disabled={ids.length === 0}
                  onClick={() => setDialog({ kind: "replace" })}
                >
                  {t("replace.open")}
                </button>
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  disabled={selectedIds.length === 0}
                  onClick={() =>
                    setDialog({
                      kind: "publish",
                      rows: new Map(selectedIds.map((id) => [id, titles.get(id) ?? id])),
                    })
                  }
                >
                  {t("publish.open", { count: selectedIds.length })}
                </button>
              </>
            )}
            {selectedIds.length > 0 && (
              <button
                type="button"
                className={SECONDARY_BUTTON}
                onClick={() => setRowSelection({})}
              >
                {t("clear_selection")}
              </button>
            )}
          </div>
          {mayPublish && <p className={HELP}>{t("fill.hint")}</p>}
          {profile.isError && (
            <p className={ERROR}>{errorMessage(profile.error) ?? t("profile_error")}</p>
          )}
          {ids.length === 0 ? (
            <p className={EMPTY}>{t("empty")}</p>
          ) : (
            <div className="max-h-[80vh] overflow-auto rounded-card border border-line bg-surface shadow-card">
              <table className={TABLE} data-testid="grid">
                <caption className="sr-only">{t("caption", { page: current + 1, pages })}</caption>
                <thead>
                  {table.getHeaderGroups().map((group) => (
                    <tr key={group.id}>
                      {group.headers.map((header) => (
                        <th key={header.id} scope="col">
                          {renderCell(header.column.columnDef.header, header.getContext())}
                        </th>
                      ))}
                    </tr>
                  ))}
                </thead>
                <tbody>{table.getRowModel().rows.map(renderRow)}</tbody>
              </table>
            </div>
          )}
          {pages > 1 && (
            <nav aria-label={t("pages")} className="flex items-center gap-2">
              <button
                type="button"
                className={SMALL_BUTTON}
                disabled={current === 0}
                onClick={() => setPage(current - 1)}
              >
                {t("previous")}
              </button>
              <span className="text-ink">{t("page", { page: current + 1, pages })}</span>
              <button
                type="button"
                className={SMALL_BUTTON}
                disabled={current >= pages - 1}
                onClick={() => setPage(current + 1)}
              >
                {t("next")}
              </button>
            </nav>
          )}
        </>
      )}
      {dialog?.kind === "fill" && (
        <FillDownDialog
          slot={dialog.slot}
          values={dialog.values}
          targets={dialog.targets}
          onStaged={staged}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "replace" && (
        <FindReplaceDialog
          columns={slots
            .filter(({ slot }) => isFillable(slot))
            .map(({ slot, label }) => ({ path: slot.path, label: localized(label, language) }))}
          known={known}
          selectedIds={selectedIds}
          gridSelector={selector}
          total={ids.length}
          onStaged={staged}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === "publish" && (
        <BatchPublishDialog
          rows={dialog.rows}
          onClose={(published) => {
            setDialog(null);
            if (published) {
              reload();
            }
          }}
        />
      )}
      {dialog?.kind === "review" && (
        <BatchReviewDialog
          batch={dialog.batch}
          labels={titles}
          onClose={(changed) => {
            setDialog(null);
            if (changed) {
              reload();
            }
          }}
        />
      )}
    </div>
  );
}
