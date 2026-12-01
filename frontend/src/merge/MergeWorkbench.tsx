import { useQuery } from "@tanstack/react-query";
import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router";

import {
  type FieldChoice,
  type MergePlan,
  type MergeResult,
  useExecuteMerge,
  useMergePlan,
} from "../api/hooks/merge.ts";
import { fetchEditorRecord } from "../api/hooks/records.ts";
import { DualPane } from "../app/DualPane.tsx";
import { PAGE_HEADING, PRIMARY_BUTTON, SECONDARY_BUTTON, STANDALONE_LINK } from "../app/styles.ts";
import { useAuth } from "../app/useAuth.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ConfirmDialog } from "../editor/ConfirmDialog.tsx";
import { editorPath } from "../editor/links.ts";

/** Keys of a record that are not properties of the field plan (contract 2.6 §2.2 M1). */
const ROOT_KEYS = new Set(["@context", "id", "type", "_label"]);

const CHOICES: readonly FieldChoice[] = ["source", "target", "both"];

type Json = Record<string, unknown>;

/** The record as the workbench shows it (`GET /api/records/{id}`, not cached). */
function useRecordForMerge(id: string) {
  return useQuery({
    queryKey: ["records", id, "merge"],
    queryFn: () => fetchEditorRecord(id),
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/** The properties of either record, the target's in its order first (M1). */
function properties(source: Json, target: Json): string[] {
  const keys = Object.keys(target).filter((key) => !ROOT_KEYS.has(key));
  for (const key of Object.keys(source)) {
    if (!ROOT_KEYS.has(key) && !(key in target)) {
      keys.push(key);
    }
  }
  return keys;
}

/** M1's default: both for a property of both records, else the side that has it. */
function defaultChoice(key: string, source: Json, target: Json): FieldChoice {
  if (key in source && key in target) {
    return "both";
  }
  return key in target ? "target" : "source";
}

function preview(value: unknown): string {
  return value === undefined ? "" : JSON.stringify(value, null, 2);
}

function samePlan(a: Record<string, FieldChoice>, b: Record<string, FieldChoice>): boolean {
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((key) => a[key] === b[key]);
}

function label(record: Json, fallback: string): string {
  return typeof record._label === "string" && record._label !== "" ? record._label : fallback;
}

/**
 * The merge workbench (`/merge/{sourceId}/{targetId}`, Step 2.6): the source and the target side
 * by side, a `source | target | both` choice per property, a preview of the merged record from
 * the server (`?plan=1`: the blocking problems and the warnings), and Merge, which is enabled only
 * for a preview without blocking problems whose choices are still the ones on screen, asks for
 * confirmation, and sends the versions that were previewed.
 */
export function MergeWorkbench() {
  const previewHeading = useId();
  const { t } = useTranslation(["editor", "errors"]);
  const { sourceId = "", targetId = "" } = useParams();
  useDocumentTitle(t("merge.title"));
  const { can } = useAuth();
  const errorMessage = useErrorMessage();
  const source = useRecordForMerge(sourceId);
  const target = useRecordForMerge(targetId);
  const [choices, setChoices] = useState<Record<string, FieldChoice>>({});
  const [confirming, setConfirming] = useState(false);
  const planning = useMergePlan(sourceId, targetId);
  const executing = useExecuteMerge(sourceId, targetId);
  const tableCaption = useId();

  const sourceData = source.data?.jsonld ?? null;
  const targetData = target.data?.jsonld ?? null;
  const keys = useMemo(
    () => (sourceData && targetData ? properties(sourceData, targetData) : []),
    [sourceData, targetData],
  );
  const fieldPlan = useMemo(() => {
    const plan: Record<string, FieldChoice> = {};
    if (sourceData && targetData) {
      for (const key of keys) {
        plan[key] = choices[key] ?? defaultChoice(key, sourceData, targetData);
      }
    }
    return plan;
  }, [keys, choices, sourceData, targetData]);
  const plan: MergePlan | undefined = planning.data;
  const stale = plan !== undefined && !samePlan(plan.field_plan, fieldPlan);
  const done: MergeResult | undefined = executing.data;
  const executable =
    can("merge") && plan !== undefined && plan.blocking.length === 0 && !stale && !done;

  if (source.isPending || target.isPending) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className={PAGE_HEADING}>{t("merge.title")}</h1>
        <p className="text-slate-700">{t("merge.loading")}</p>
      </div>
    );
  }
  if (sourceData === null || targetData === null) {
    return (
      <div className="flex flex-col gap-4">
        <h1 className={PAGE_HEADING}>{t("merge.title")}</h1>
        <p className="text-red-800">
          {errorMessage(source.error ?? target.error) ?? t("merge.load_error")}
        </p>
      </div>
    );
  }
  const warnings = plan?.diagnostics.filter((item) => item.severity === "warning") ?? [];

  return (
    <div className="flex w-full flex-col items-start gap-4">
      <h1 className={PAGE_HEADING}>{t("merge.title")}</h1>
      <p className="text-slate-700">{t("merge.intro")}</p>
      <DualPane
        startLabel={t("merge.source_pane")}
        endLabel={t("merge.target_pane")}
        start={
          <RecordSummary
            heading={t("merge.source_heading")}
            link={t("merge.open_source")}
            id={sourceId}
            record={sourceData}
          />
        }
        end={
          <RecordSummary
            heading={t("merge.target_heading")}
            link={t("merge.open_target")}
            id={targetId}
            record={targetData}
          />
        }
      />
      <table
        className="w-full table-fixed border-collapse text-start"
        aria-describedby={tableCaption}
      >
        <caption id={tableCaption} className="mb-2 text-start text-slate-700">
          {t("merge.table_caption")}
        </caption>
        <thead>
          <tr className="border-b border-slate-300">
            <th scope="col" className="w-1/6 p-2 text-start">
              {t("merge.property")}
            </th>
            <th scope="col" className="p-2 text-start">
              {t("merge.source_value")}
            </th>
            <th scope="col" className="p-2 text-start">
              {t("merge.target_value")}
            </th>
            <th scope="col" className="w-1/5 p-2 text-start">
              {t("merge.keep")}
            </th>
          </tr>
        </thead>
        <tbody>
          {keys.map((key) => (
            <tr key={key} className="border-b border-slate-200 align-top">
              <th scope="row" className="p-2 text-start font-mono text-sm">
                {key}
              </th>
              <td className="p-2">
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap text-xs text-slate-800">
                  {preview(sourceData[key])}
                </pre>
              </td>
              <td className="p-2">
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap text-xs text-slate-800">
                  {preview(targetData[key])}
                </pre>
              </td>
              <td className="p-2">
                <fieldset>
                  <legend className="sr-only">{t("merge.choice_legend", { property: key })}</legend>
                  {CHOICES.map((choice) => {
                    const available =
                      choice === "both"
                        ? key in sourceData && key in targetData
                        : key in (choice === "source" ? sourceData : targetData);
                    return (
                      <label key={choice} className="flex min-h-6 items-center gap-2">
                        <input
                          type="radio"
                          name={`choice-${key}`}
                          value={choice}
                          className="min-h-6 min-w-6"
                          checked={fieldPlan[key] === choice}
                          disabled={!available || done !== undefined}
                          onChange={() => setChoices((current) => ({ ...current, [key]: choice }))}
                        />
                        {t(`merge.choice_${choice}`)}
                      </label>
                    );
                  })}
                </fieldset>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={planning.isPending || done !== undefined}
          onClick={() => planning.mutate(fieldPlan)}
        >
          {t("merge.preview")}
        </button>
        <button
          type="button"
          className={PRIMARY_BUTTON}
          disabled={!executable || executing.isPending}
          onClick={() => setConfirming(true)}
        >
          {t("merge.execute")}
        </button>
      </div>
      {planning.isError && (
        <p className="text-red-800">{errorMessage(planning.error) ?? t("merge.preview_failed")}</p>
      )}
      {stale && <p className="text-slate-700">{t("merge.stale")}</p>}
      {plan !== undefined && (
        <section
          aria-labelledby={previewHeading}
          className="flex w-full flex-col gap-2"
          data-testid="merge-preview"
        >
          <h2 id={previewHeading} className="text-xl font-semibold text-slate-900">
            {t("merge.preview_heading")}
          </h2>
          {plan.blocking.length > 0 ? (
            <div
              className="rounded border border-red-300 bg-red-50 px-3 py-2 text-red-900"
              data-testid="merge-blocking"
            >
              <p className="font-semibold">{t("merge.blocked")}</p>
              <ul className="list-disc ps-6">
                {plan.blocking.map((problem) => (
                  <li key={problem.code}>{t(`errors:${problem.code}`, problem.params)}</li>
                ))}
              </ul>
            </div>
          ) : (
            <p className="text-slate-700">{t("merge.ready")}</p>
          )}
          <p className="text-slate-700">{t("merge.referrers", { count: plan.referrers })}</p>
          <p className="text-slate-700" data-testid="merge-drafts-note">
            {t("merge.drafts_note")}
          </p>
          {(warnings.length > 0 ||
            plan.value_set_warnings.length > 0 ||
            plan.self_references.length > 0) && (
            <div
              className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-slate-900"
              data-testid="merge-warnings"
            >
              <p className="font-semibold">{t("merge.warnings")}</p>
              <ul className="list-disc ps-6">
                {warnings.map((item) => (
                  <li key={`${item.code} ${item.path}`}>
                    {t(`errors:${item.code}`, { ...item.params, defaultValue: item.code })} (
                    {item.path})
                  </li>
                ))}
                {plan.value_set_warnings.length > 0 && (
                  <li>{t("merge.value_sets", { sets: plan.value_set_warnings.join(", ") })}</li>
                )}
                {plan.self_references.length > 0 && (
                  <li>{t("merge.self_references", { paths: plan.self_references.join(", ") })}</li>
                )}
              </ul>
            </div>
          )}
          <details className="w-full">
            <summary className="min-h-6 cursor-pointer">{t("merge.merged_record")}</summary>
            <pre className="max-h-96 overflow-auto whitespace-pre-wrap text-xs text-slate-800">
              {JSON.stringify(plan.merged, null, 2)}
            </pre>
          </details>
        </section>
      )}
      {done !== undefined && (
        <p
          className="rounded border border-green-300 bg-green-50 px-3 py-2 text-slate-900"
          data-testid="merge-done"
        >
          {t("merge.done", { count: done.referrers.length })}{" "}
          <Link to={editorPath(targetId)} className={STANDALONE_LINK}>
            {t("merge.open_target")}
          </Link>
        </p>
      )}
      {confirming && plan !== undefined && (
        <ConfirmDialog
          title={t("merge.confirm_title")}
          body={t("merge.confirm_body", {
            source: label(sourceData, sourceId),
            target: label(targetData, targetId),
            count: plan.referrers,
          })}
          confirmLabel={t("merge.confirm")}
          cancelLabel={t("merge.cancel")}
          pending={executing.isPending}
          error={
            executing.error === null ? null : (errorMessage(executing.error) ?? t("merge.failed"))
          }
          onConfirm={() => executing.mutate(plan, { onSuccess: () => setConfirming(false) })}
          onCancel={() => setConfirming(false)}
        />
      )}
    </div>
  );
}

function RecordSummary({
  heading,
  link,
  id,
  record,
}: {
  heading: string;
  link: string;
  id: string;
  record: Json;
}) {
  const { t } = useTranslation("editor");
  return (
    <div className="flex flex-col gap-1">
      <h2 className="text-lg font-semibold text-slate-900">{heading}</h2>
      <p className="text-slate-900">{label(record, id)}</p>
      <p className="break-all text-sm text-slate-700">
        {t("merge.record_meta", { type: String(record.type), uri: String(record.id) })}
      </p>
      <Link to={editorPath(id)} className={STANDALONE_LINK}>
        {link}
      </Link>
    </div>
  );
}
