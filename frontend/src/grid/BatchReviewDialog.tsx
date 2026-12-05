import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import {
  type BatchView,
  type CommitResult,
  type RevertResult,
  type RowOutcome,
  useCommitBatch,
  useRevertBatch,
} from "../api/hooks/batches.ts";
import { PRIMARY_BUTTON, SECONDARY_BUTTON, STANDALONE_LINK } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, HELP } from "../widgets/styles.ts";
import { GridDialog } from "./GridDialog.tsx";

/** How many of a batch's records the dialog lists by name. */
export const LISTED = 50;

/** The diagnostic codes in a refusal's `records` param (`LAE-PUB-003`), for the report. */
export function diagnosticCodes(params: Record<string, unknown>): string[] {
  const records = params.records;
  if (typeof records !== "object" || records === null) {
    return [];
  }
  const codes = new Set<string>();
  for (const items of Object.values(records as Record<string, unknown>)) {
    for (const item of Array.isArray(items) ? (items as unknown[]) : []) {
      if (typeof item === "object" && item !== null) {
        const { code, severity } = item as Record<string, unknown>;
        if (typeof code === "string" && severity === "violation") {
          codes.add(code);
        }
      }
    }
  }
  return [...codes].sort();
}

/** One refused or left record, with the reason. */
function OutcomeItem({ outcome, label }: { outcome: RowOutcome; label: string }) {
  const { t } = useTranslation(["grid", "errors"]);
  const codes = diagnosticCodes(outcome.params);
  return (
    <li data-testid="batch-outcome" data-record={outcome.record_id}>
      <Link to={`/edit/${outcome.record_id}`} className={STANDALONE_LINK}>
        {label}
      </Link>
      {": "}
      {outcome.code === null || outcome.code === undefined
        ? t("grid:review.unknown_reason")
        : t(`errors:${outcome.code}`, { ...outcome.params })}
      {codes.length > 0 && <span className={HELP}> ({codes.join(", ")})</span>}
    </li>
  );
}

interface BatchReviewDialogProps {
  batch: BatchView;
  /** What to call a record (its title in the Grid); its id otherwise. */
  labels?: ReadonlyMap<string, string>;
  /** `changed`: something was committed or reverted (the caller reloads what it shows). */
  onClose: (changed: boolean) => void;
}

/**
 * The review of a staged batch edit (Step 2.8): what it replaces, in how many records, which of
 * them have unpublished edits (refused at commit), and the records with the places that change.
 * Nothing is written until **Commit**; its answer lists the records written and those refused,
 * each with the reason. A committed batch can be **reverted** from here: records nobody changed
 * since are restored as new versions; the others are listed, left as they are.
 */
export function BatchReviewDialog({ batch, labels, onClose }: BatchReviewDialogProps) {
  const { t } = useTranslation("grid");
  const errorMessage = useErrorMessage();
  const commit = useCommitBatch();
  const revert = useRevertBatch();
  const [committed, setCommitted] = useState<CommitResult | null>(null);
  const [reverted, setReverted] = useState<RevertResult | null>(null);
  const busy = commit.isPending || revert.isPending;
  const changed = committed !== null;
  const label = (id: string) => labels?.get(id) ?? id;
  const close = () => onClose(changed);
  const { operation } = batch;
  if (operation === null) {
    return null; // an import (Step 2.15) is reviewed in the Batch Staging Wizard
  }
  const newLabel = operation.new.label ?? operation.new.id;
  const where = operation.path ?? t("review.anywhere");
  const failure = commit.error ?? revert.error;

  return (
    <GridDialog title={t("review.title")} busy={busy} onClose={close}>
      <p className="text-slate-800" data-testid="batch-operation">
        {operation.add_missing
          ? t("review.fill", { path: where, value: newLabel, count: batch.records.length })
          : t("review.replace", {
              path: where,
              old: operation.old_uris.join(", "),
              value: newLabel,
              count: batch.records.length,
            })}
      </p>
      <p className={HELP}>{t("review.selected", { count: batch.selected })}</p>
      {batch.active_drafts.length > 0 && committed === null && (
        <div>
          <p className="text-amber-900">
            {t("review.active_drafts", { count: batch.active_drafts.length })}
          </p>
          <ul className="list-inside list-disc text-sm">
            {batch.active_drafts.slice(0, LISTED).map((id) => (
              <li key={id}>{label(id)}</li>
            ))}
          </ul>
        </div>
      )}
      {committed === null && batch.records.length > 0 && (
        <details>
          <summary className="min-h-6 cursor-pointer text-slate-900">
            {t("review.records", { count: batch.records.length })}
          </summary>
          <ul className="max-h-60 list-inside list-disc overflow-auto text-sm">
            {batch.records.slice(0, LISTED).map((record) => (
              <li key={record.record_id} data-testid="batch-record">
                {label(record.record_id)} — {record.paths.join(", ")}
              </li>
            ))}
          </ul>
          {batch.records.length > LISTED && (
            <p className={HELP}>{t("review.more", { count: batch.records.length - LISTED })}</p>
          )}
        </details>
      )}
      {committed !== null && (
        <div role="status" className="flex flex-col gap-2">
          <p className="font-medium text-slate-900" data-testid="batch-written">
            {t("review.written", { count: committed.written.length, chunks: committed.chunks })}
          </p>
          {committed.refused.length > 0 && (
            <>
              <p className="text-amber-900">
                {t("review.refused", { count: committed.refused.length })}
              </p>
              <ul className="max-h-60 list-inside list-disc overflow-auto text-sm">
                {committed.refused.map((outcome) => (
                  <OutcomeItem
                    key={outcome.record_id}
                    outcome={outcome}
                    label={label(outcome.record_id ?? "")}
                  />
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      {reverted !== null && (
        <div role="status" className="flex flex-col gap-2">
          <p className="font-medium text-slate-900" data-testid="batch-restored">
            {t("review.restored", { count: reverted.restored.length })}
          </p>
          {reverted.left.length > 0 && (
            <>
              <p className="text-amber-900">{t("review.left", { count: reverted.left.length })}</p>
              <ul className="max-h-60 list-inside list-disc overflow-auto text-sm">
                {reverted.left.map((outcome) => (
                  <OutcomeItem
                    key={outcome.record_id}
                    outcome={outcome}
                    label={label(outcome.record_id ?? "")}
                  />
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      {failure !== null && <p className={ERROR}>{errorMessage(failure) ?? t("review.failed")}</p>}
      <div className="flex flex-wrap gap-2">
        {committed === null && (
          <button
            type="button"
            className={PRIMARY_BUTTON}
            disabled={busy || batch.status !== "staged" || batch.records.length === 0}
            onClick={() => commit.mutate(batch.id, { onSuccess: setCommitted })}
          >
            {commit.isPending ? t("review.committing") : t("review.commit")}
          </button>
        )}
        {committed !== null && committed.written.length > 0 && reverted === null && (
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={busy}
            onClick={() => revert.mutate(batch.id, { onSuccess: setReverted })}
          >
            {revert.isPending ? t("review.reverting") : t("review.revert")}
          </button>
        )}
        <button type="button" className={SECONDARY_BUTTON} disabled={busy} onClick={close}>
          {committed === null ? t("review.cancel") : t("review.close")}
        </button>
      </div>
    </GridDialog>
  );
}
