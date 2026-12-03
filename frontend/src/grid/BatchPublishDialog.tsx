import { useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { SUMMARY_MAX_LENGTH } from "../api/hooks/publishing.ts";
import { PRIMARY_BUTTON, SECONDARY_BUTTON, STANDALONE_LINK } from "../app/styles.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { FIELD, HELP, INPUT, LABEL } from "../widgets/styles.ts";
import { isNoDraft, publishRow, type RowPublishOutcome } from "./batchPublish.ts";
import { GridDialog } from "./GridDialog.tsx";

interface BatchPublishDialogProps {
  /** The rows to publish, in Grid order: record id → what to call it. */
  rows: ReadonlyMap<string, string>;
  /** `published`: at least one record was published (the caller reloads its rows). */
  onClose: (published: boolean) => void;
}

/**
 * "Batch publish" of the Grid (Step 2.8): check and publish each selected row's draft in turn
 * (`batchPublish.ts`), then report every row: published at which version, or why not.
 */
export function BatchPublishDialog({ rows, onClose }: BatchPublishDialogProps) {
  const { t } = useTranslation("grid");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const [summary, setSummary] = useState("");
  const [acceptWarnings, setAcceptWarnings] = useState(false);
  const [running, setRunning] = useState(false);
  const [outcomes, setOutcomes] = useState<ReadonlyMap<string, RowPublishOutcome> | null>(null);
  const published = [...(outcomes?.values() ?? [])].some((o) => o.kind === "published");

  const start = async () => {
    setRunning(true);
    const done = new Map<string, RowPublishOutcome>();
    setOutcomes(new Map(done));
    for (const id of rows.keys()) {
      done.set(id, await publishRow(id, { summary, acceptWarnings }));
      setOutcomes(new Map(done));
    }
    setRunning(false);
  };

  const describe = (outcome: RowPublishOutcome): string => {
    switch (outcome.kind) {
      case "published":
        return t("publish.published", { version: outcome.version });
      case "unchanged":
        return t("publish.unchanged");
      case "violations":
        return t("publish.violations", { codes: outcome.codes.join(", ") });
      case "warnings":
        return t("publish.warnings", { codes: outcome.codes.join(", ") });
      case "failed":
        return isNoDraft(outcome.error)
          ? t("publish.unchanged")
          : (errorMessage(outcome.error) ?? t("publish.failed"));
    }
  };

  return (
    <GridDialog
      title={t("publish.title", { count: rows.size })}
      busy={running}
      onClose={() => onClose(published)}
    >
      <p className="text-slate-800">{t("publish.body")}</p>
      {outcomes === null && (
        <>
          <div className={FIELD}>
            <label htmlFor={`${ids}-summary`} className={LABEL}>
              {t("publish.summary")}
            </label>
            <input
              id={`${ids}-summary`}
              className={INPUT}
              maxLength={SUMMARY_MAX_LENGTH}
              value={summary}
              onChange={(event) => setSummary(event.target.value)}
            />
          </div>
          <label className="inline-flex min-h-6 items-center gap-2">
            <input
              type="checkbox"
              className="size-4"
              checked={acceptWarnings}
              aria-describedby={`${ids}-warnings`}
              onChange={(event) => setAcceptWarnings(event.target.checked)}
            />
            {t("publish.accept_warnings")}
          </label>
          <p id={`${ids}-warnings`} className={HELP}>
            {t("publish.accept_warnings_help")}
          </p>
        </>
      )}
      {outcomes !== null && (
        <ul
          className="max-h-72 list-inside list-disc overflow-auto text-sm"
          aria-live="polite"
          aria-busy={running}
        >
          {[...rows].map(([id, label]) => {
            const outcome = outcomes.get(id);
            return (
              <li key={id} data-testid="publish-outcome" data-record={id} data-kind={outcome?.kind}>
                <Link to={`/edit/${id}`} className={STANDALONE_LINK}>
                  {label}
                </Link>
                {": "}
                {outcome === undefined ? t("publish.waiting") : describe(outcome)}
              </li>
            );
          })}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        {outcomes === null && (
          <button
            type="button"
            className={PRIMARY_BUTTON}
            disabled={rows.size === 0}
            onClick={() => void start()}
          >
            {t("publish.start")}
          </button>
        )}
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={running}
          onClick={() => onClose(published)}
        >
          {outcomes === null ? t("publish.cancel") : t("publish.close")}
        </button>
      </div>
    </GridDialog>
  );
}
