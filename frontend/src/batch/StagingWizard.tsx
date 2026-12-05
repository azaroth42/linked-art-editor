import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";

import { ApiError } from "../api/client.ts";
import {
  type BatchView,
  type CommitResult,
  type DecisionRequest,
  type ImportFormat,
  type ImportItem,
  type InspectResult,
  type ItemQuery,
  type RevertResult,
  fetchDuplicateItems,
  useBatch,
  useCommitImport,
  useImportItems,
  useInspectCsv,
  useRevertBatch,
  useSetDecisions,
  useStageImport,
} from "../api/hooks/batches.ts";
import { type ProfileSlot, useProfile, useProfileClasses } from "../api/hooks/editing.ts";
import { PAGE_HEADING, PRIMARY_BUTTON, SECONDARY_BUTTON, STANDALONE_LINK } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { eventParts } from "../editor/eventParts.ts";
import { editorPath } from "../editor/links.ts";
import { ERROR, FIELD, HELP, LABEL, SELECT } from "../widgets/styles.ts";
import { localized } from "../widgets/vocab.ts";

/** Items per page of the review table. */
export const PAGE_SIZE = 50;

/**
 * Widgets whose slots a CSV column cannot fill (`lae.batch.mapping.UNSUPPORTED_WIDGETS`). The
 * date, place and agents of a single event slot are slots of their own (`eventParts.ts`).
 */
export const UNSUPPORTED_WIDGETS: ReadonlySet<string> = new Set([
  "event",
  "digital_object",
  "publication",
  "language",
  "provenance",
  "professional_activity",
  "exhibition",
  "typical_member",
]);

/** The reserved CSV header naming the record a row updates. */
export const ID_HEADER = "id";

/** Digest stale: the import changed since the view on screen was fetched (contract 2.15 §3.4). */
export const DIGEST_STALE = "LAE-IMPORT-005";

const SEVERITIES = ["violation", "warning", "info", "none"] as const;

const FORMATS: readonly ImportFormat[] = ["jsonld", "csv"];

const COLUMNS = ["seq", "source", "kind", "findings", "decision"] as const;

const DECISIONS: readonly DecisionRequest["decision"][] = ["skip", "create", "link"];

const TABLE_CELL = "border-b border-slate-200 px-2 py-1 align-top";

function formatOf(name: string): ImportFormat {
  return /\.csv(\.gz)?$/i.test(name) ? "csv" : "jsonld";
}

/** The mapping sent with a CSV: JSON, which the backend reads as YAML (contract 2.15 §2.7). */
export function mappingText(recordClass: string, columns: Record<string, string>): string {
  const chosen = Object.fromEntries(Object.entries(columns).filter(([, slot]) => slot !== ""));
  return JSON.stringify({ class: recordClass, columns: chosen });
}

/** The Batch Staging Wizard (Step 2.15): upload → mapping → review and decisions → commit. */
export function StagingWizard() {
  const { t } = useTranslation("editor");
  useDocumentTitle(t("import.title"));
  const [params, setParams] = useSearchParams();
  const batchId = params.get("batch");

  return (
    <div className="flex w-full flex-col items-start gap-4">
      <h1 className={PAGE_HEADING}>{t("import.title")}</h1>
      <p className="text-slate-700">{t("import.intro")}</p>
      {batchId === null ? (
        <UploadStep onStaged={(view) => setParams({ batch: view.id })} />
      ) : (
        <BatchStep key={batchId} batchId={batchId} />
      )}
    </div>
  );
}

// -- 1, 2: upload and mapping -------------------------------------------------------------------

function UploadStep({ onStaged }: { onStaged: (view: BatchView) => void }) {
  const { t } = useTranslation("editor");
  const errorMessage = useErrorMessage();
  const fileId = useId();
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState<ImportFormat>("jsonld");
  const [inspected, setInspected] = useState<InspectResult | null>(null);
  const [recordClass, setRecordClass] = useState("");
  const [columns, setColumns] = useState<Record<string, string>>({});
  const inspect = useInspectCsv();
  const stage = useStageImport();
  const failure = inspect.error ?? stage.error;

  const choose = (chosen: File | null) => {
    setFile(chosen);
    setInspected(null);
    setColumns({});
    inspect.reset();
    stage.reset();
    if (chosen !== null) {
      setFormat(formatOf(chosen.name));
    }
  };
  const submit = () => {
    if (file === null) {
      return;
    }
    stage.mutate(
      {
        file,
        format,
        mapping: format === "csv" ? mappingText(recordClass, columns) : null,
      },
      { onSuccess: onStaged },
    );
  };
  const ready =
    file !== null &&
    !stage.isPending &&
    (format === "jsonld" || (inspected !== null && recordClass !== ""));

  return (
    <section aria-labelledby={`${fileId}-heading`} className="flex w-full flex-col gap-3">
      <h2 id={`${fileId}-heading`} className="text-lg font-semibold text-slate-900">
        {t("import.upload_heading")}
      </h2>
      <div className={FIELD}>
        <label htmlFor={fileId} className={LABEL}>
          {t("import.file_label")}
        </label>
        <input
          id={fileId}
          type="file"
          accept=".json,.jsonl,.ndjson,.csv,.gz"
          className="min-h-6 text-sm"
          onChange={(event) => choose(event.target.files?.[0] ?? null)}
        />
      </div>
      <fieldset className="flex flex-wrap gap-4">
        <legend className={LABEL}>{t("import.format_legend")}</legend>
        {FORMATS.map((value) => (
          <label key={value} className="inline-flex min-h-6 items-center gap-2">
            <input
              type="radio"
              name="import-format"
              value={value}
              checked={format === value}
              onChange={() => {
                setFormat(value);
                setInspected(null);
              }}
            />
            {t(`import.format_${value}`)}
          </label>
        ))}
      </fieldset>
      {format === "csv" && inspected === null && (
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={file === null || inspect.isPending}
          onClick={() => file !== null && inspect.mutate(file, { onSuccess: setInspected })}
        >
          {t("import.inspect")}
        </button>
      )}
      {format === "csv" && inspected !== null && (
        <MappingStep
          inspected={inspected}
          recordClass={recordClass}
          columns={columns}
          onClass={(chosen) => {
            setRecordClass(chosen);
            setColumns({});
          }}
          onColumn={(header, slot) => setColumns((before) => ({ ...before, [header]: slot }))}
        />
      )}
      {failure !== null && (
        <p className={ERROR} role="alert">
          {errorMessage(failure) ?? t("import.stage_failed")}
        </p>
      )}
      <button type="button" className={PRIMARY_BUTTON} disabled={!ready} onClick={submit}>
        {stage.isPending ? t("import.staging") : t("import.stage")}
      </button>
    </section>
  );
}

function slotLabel(slot: ProfileSlot, language: string): string {
  return localized(slot.label, language) || slot.id;
}

interface MappingStepProps {
  inspected: InspectResult;
  recordClass: string;
  columns: Record<string, string>;
  onClass: (recordClass: string) => void;
  onColumn: (header: string, slot: string) => void;
}

/** Each CSV header bound to a slot of the class's UI Profile (or not imported). */
function MappingStep({ inspected, recordClass, columns, onClass, onColumn }: MappingStepProps) {
  const { t, i18n } = useTranslation("editor");
  const headingId = useId();
  const classId = useId();
  const classes = useProfileClasses();
  const profile = useProfile(recordClass === "" ? null : recordClass);
  const slots = useMemo(
    () =>
      (profile.data?.sections.flatMap((section) => section.slots) ?? []).flatMap((slot) => [
        slot,
        ...eventParts(slot, (field) => ({
          en: t(`import.event_part.${field}`, { label: slotLabel(slot, i18n.language) }),
        })).map((part) => part.slot),
      ]),
    [profile.data, t, i18n.language],
  );
  const sortedClasses = [...(classes.data ?? [])].sort();

  return (
    <section aria-labelledby={headingId} className="flex w-full flex-col gap-3">
      <h2 id={headingId} className="text-lg font-semibold text-slate-900">
        {t("import.mapping_heading")}
      </h2>
      <div className={FIELD}>
        <label htmlFor={classId} className={LABEL}>
          {t("import.class_label")}
        </label>
        <select
          id={classId}
          className={SELECT}
          value={recordClass}
          onChange={(event) => onClass(event.target.value)}
        >
          <option value="">{t("import.class_choose")}</option>
          {sortedClasses.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      {recordClass !== "" && (
        <div className="grid gap-2 sm:grid-cols-2">
          {inspected.headers.map((header) => (
            <ColumnChoice
              key={header}
              header={header}
              slots={slots}
              value={columns[header] ?? ""}
              language={i18n.language}
              onChange={(slot) => onColumn(header, slot)}
            />
          ))}
        </div>
      )}
      <div className="w-full overflow-auto">
        <table className="text-sm">
          <caption className="text-start text-slate-700">{t("import.preview_caption")}</caption>
          <thead>
            <tr>
              {inspected.headers.map((header) => (
                <th key={header} scope="col" className={`${TABLE_CELL} text-start`}>
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {inspected.rows.map((row, index) => (
              <tr key={index}>
                {row.map((cell, column) => (
                  <td key={column} className={TABLE_CELL}>
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

interface ColumnChoiceProps {
  header: string;
  slots: readonly ProfileSlot[];
  value: string;
  language: string;
  onChange: (slot: string) => void;
}

function ColumnChoice({ header, slots, value, language, onChange }: ColumnChoiceProps) {
  const { t } = useTranslation("editor");
  const id = useId();
  if (header === ID_HEADER) {
    return (
      <p className={HELP} data-testid="import-id-column">
        {t("import.id_column", { header })}
      </p>
    );
  }
  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {t("import.column_label", { header })}
      </label>
      <select
        id={id}
        className={SELECT}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{t("import.not_imported")}</option>
        {slots.map((slot) => {
          const unsupported = UNSUPPORTED_WIDGETS.has(slot.widget);
          const label = slotLabel(slot, language);
          return (
            <option key={slot.id} value={slot.id} disabled={unsupported}>
              {unsupported ? t("import.unsupported", { label }) : label}
            </option>
          );
        })}
      </select>
    </div>
  );
}

// -- 3, 4: review, decisions, commit, revert ----------------------------------------------------

function BatchStep({ batchId }: { batchId: string }) {
  const { t } = useTranslation("editor");
  const errorMessage = useErrorMessage();
  const view = useBatch(batchId);
  const [result, setResult] = useState<CommitResult | null>(null);

  if (view.isPending) {
    return <p className="text-slate-700">{t("import.loading")}</p>;
  }
  if (view.data === undefined) {
    return <p className={ERROR}>{errorMessage(view.error) ?? t("import.load_error")}</p>;
  }
  const batch = view.data;
  if (batch.kind !== "import") {
    return <p className={ERROR}>{t("import.not_an_import")}</p>;
  }
  return batch.status === "staged" && result === null ? (
    <ReviewStep batch={batch} onCommitted={setResult} />
  ) : (
    <DoneStep batch={batch} result={result} />
  );
}

function Counts({ title, entries }: { title: string; entries: [string, number][] }) {
  return (
    <div>
      <h3 className="font-medium text-slate-900">{title}</h3>
      <ul className="list-inside list-disc text-sm" aria-label={title}>
        {entries.map(([name, count]) => (
          <li key={name}>
            {name}: {count}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ReviewStep({
  batch,
  onCommitted,
}: {
  batch: BatchView;
  onCommitted: (result: CommitResult) => void;
}) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const queryClient = useQueryClient();
  const acceptId = useId();
  const [accept, setAccept] = useState(false);
  const [onlyDuplicates, setOnlyDuplicates] = useState(false);
  const [severity, setSeverity] = useState<ItemQuery["severity"]>(undefined);
  const [offset, setOffset] = useState(0);
  const decisions = useSetDecisions(batch.id);
  const commit = useCommitImport(batch.id);
  const query: ItemQuery = {
    offset,
    limit: PAGE_SIZE,
    ...(onlyDuplicates ? { duplicates: true } : {}),
    ...(severity === undefined ? {} : { severity }),
  };
  const items = useImportItems(batch.id, query);
  const started = useImportItems(batch.id, { offset: 0, limit: 1, outcome: "written" });
  const summary = batch.import_summary;
  const digest = batch.review_digest ?? "";
  const busy = decisions.isPending || commit.isPending;

  const reload = async () => {
    await queryClient.invalidateQueries({ queryKey: ["batches", batch.id] });
  };
  const decideMany = (requests: DecisionRequest[]) => {
    if (requests.length === 0) {
      return;
    }
    decisions.mutate(requests, {
      onSuccess: (fresh) => {
        setAccept(false); // a new view: the tick was for the old one
        queryClient.setQueryData(["batches", batch.id], fresh);
        void queryClient.invalidateQueries({ queryKey: ["batches", batch.id, "items"] });
      },
    });
  };
  const decide = (request: DecisionRequest) => decideMany([request]);
  const decideAll = async (decision: DecisionRequest["decision"]) => {
    const found = await fetchDuplicateItems(batch.id);
    decideMany(
      found.map((item) => ({
        seq: item.seq,
        decision,
        duplicate_of: decision === "link" ? (item.candidates[0]?.uri ?? null) : null,
      })),
    );
  };
  const submit = () => {
    commit.mutate(
      { reviewDigest: digest, acceptWarnings: accept },
      {
        onSuccess: (done) => {
          onCommitted(done);
          void reload();
        },
        onError: (error) => {
          if (error instanceof ApiError && error.code === DIGEST_STALE) {
            setAccept(false); // reload what changed and ask again; never retried by itself
            void reload();
          }
        },
      },
    );
  };

  return (
    <section aria-label={t("import.review_heading")} className="flex w-full flex-col gap-4">
      <h2 className="text-lg font-semibold text-slate-900">{t("import.review_heading")}</h2>
      <p className="text-slate-800" data-testid="import-batch-id">
        {t("import.batch_id", { id: batch.id })}
      </p>
      {summary && (
        <div className="flex flex-wrap gap-8" data-testid="import-summary">
          <p className="text-slate-900">{t("import.items", { count: summary.items })}</p>
          <Counts
            title={t("import.by_severity_heading")}
            entries={SEVERITIES.filter((name) => (summary.by_severity[name] ?? 0) > 0).map(
              (name) => [t(`import.severity_${name}`), summary.by_severity[name] ?? 0],
            )}
          />
          <Counts
            title={t("import.by_code_heading")}
            entries={Object.entries(summary.by_code).sort(([a], [b]) => a.localeCompare(b))}
          />
          <p className="text-slate-900">{t("import.duplicates", { count: summary.duplicates })}</p>
        </div>
      )}
      <a className={STANDALONE_LINK} href={`/api/batches/${batch.id}/diagnostics.csv`} download>
        {t("import.export")}
      </a>
      <div className="flex flex-wrap items-end gap-4">
        <label className="inline-flex min-h-6 items-center gap-2">
          <input
            type="checkbox"
            checked={onlyDuplicates}
            onChange={(event) => {
              setOnlyDuplicates(event.target.checked);
              setOffset(0);
            }}
          />
          {t("import.only_duplicates")}
        </label>
        <SeverityFilter
          value={severity}
          onChange={(chosen) => {
            setSeverity(chosen);
            setOffset(0);
          }}
        />
      </div>
      {summary !== undefined && summary !== null && summary.duplicates > 0 && (
        <AllDuplicates busy={busy} onApply={(decision) => void decideAll(decision)} />
      )}
      {items.data !== undefined && (
        <ItemsTable
          items={items.data.items}
          total={items.data.total}
          offset={offset}
          busy={busy}
          onDecide={decide}
          onPage={setOffset}
        />
      )}
      {items.isError && (
        <p className={ERROR}>{errorMessage(items.error) ?? t("import.load_error")}</p>
      )}
      {decisions.error !== null && (
        <p className={ERROR} role="alert">
          {errorMessage(decisions.error) ?? t("import.decision_failed")}
        </p>
      )}
      <div className="flex flex-col gap-2">
        <label htmlFor={acceptId} className="inline-flex min-h-6 items-center gap-2">
          <input
            id={acceptId}
            type="checkbox"
            checked={accept}
            onChange={(event) => setAccept(event.target.checked)}
          />
          {t("import.accept_warnings")}
        </label>
        {commit.error !== null && (
          <p className={ERROR} role="alert">
            {errorMessage(commit.error) ?? t("import.commit_failed")}
          </p>
        )}
        <button
          type="button"
          className={PRIMARY_BUTTON}
          disabled={busy || digest === ""}
          onClick={submit}
        >
          {commit.isPending
            ? t("import.committing")
            : (started.data?.total ?? 0) > 0
              ? t("import.resume")
              : t("import.commit")}
        </button>
      </div>
    </section>
  );
}

/** One decision for every item with probable duplicates ("link": to its first candidate). */
function AllDuplicates({
  busy,
  onApply,
}: {
  busy: boolean;
  onApply: (decision: DecisionRequest["decision"]) => void;
}) {
  const { t } = useTranslation("editor");
  const id = useId();
  const [decision, setDecision] = useState<DecisionRequest["decision"]>("create");
  return (
    <div className="flex flex-wrap items-end gap-2">
      <div className={FIELD}>
        <label htmlFor={id} className={LABEL}>
          {t("import.all_duplicates")}
        </label>
        <select
          id={id}
          className={SELECT}
          value={decision}
          onChange={(event) => setDecision(event.target.value as DecisionRequest["decision"])}
        >
          {DECISIONS.map((name) => (
            <option key={name} value={name}>
              {t(`import.decision_${name}`)}
            </option>
          ))}
        </select>
      </div>
      <button
        type="button"
        className={SECONDARY_BUTTON}
        disabled={busy}
        onClick={() => onApply(decision)}
      >
        {t("import.apply_all")}
      </button>
    </div>
  );
}

function SeverityFilter({
  value,
  onChange,
}: {
  value: ItemQuery["severity"];
  onChange: (value: ItemQuery["severity"]) => void;
}) {
  const { t } = useTranslation("editor");
  const id = useId();
  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {t("import.severity_filter")}
      </label>
      <select
        id={id}
        className={SELECT}
        value={value ?? ""}
        onChange={(event) =>
          onChange(
            event.target.value === "" ? undefined : (event.target.value as ItemQuery["severity"]),
          )
        }
      >
        <option value="">{t("import.severity_all")}</option>
        {SEVERITIES.map((name) => (
          <option key={name} value={name}>
            {t(`import.severity_${name}`)}
          </option>
        ))}
      </select>
    </div>
  );
}

interface ItemsTableProps {
  items: readonly ImportItem[];
  total: number;
  offset: number;
  busy: boolean;
  onDecide: (request: DecisionRequest) => void;
  onPage: (offset: number) => void;
}

function ItemsTable({ items, total, offset, busy, onDecide, onPage }: ItemsTableProps) {
  const { t } = useTranslation("editor");
  return (
    <div className="flex w-full flex-col gap-2">
      <div className="w-full overflow-auto">
        <table className="w-full text-sm">
          <caption className="text-start text-slate-700">{t("import.rows_caption")}</caption>
          <thead>
            <tr>
              {COLUMNS.map((name) => (
                <th key={name} scope="col" className={`${TABLE_CELL} text-start`}>
                  {t(`import.col_${name}`)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <ItemRow key={item.seq} item={item} busy={busy} onDecide={onDecide} />
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <p className={HELP}>
          {t("import.page", {
            from: total === 0 ? 0 : offset + 1,
            to: Math.min(offset + PAGE_SIZE, total),
            total,
          })}
        </p>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={offset === 0}
          onClick={() => onPage(Math.max(0, offset - PAGE_SIZE))}
        >
          {t("import.previous")}
        </button>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={offset + PAGE_SIZE >= total}
          onClick={() => onPage(offset + PAGE_SIZE)}
        >
          {t("import.next")}
        </button>
      </div>
    </div>
  );
}

/** A finding as its code and the English message of `errors.json` (never the server's text). */
function Finding({ code, params, path }: { code: string; params: object; path?: string }) {
  const { t } = useTranslation("errors");
  return (
    <li data-testid="import-finding" data-code={code}>
      <code>{code}</code> {t(code, { ...params })}
      {path ? <span className="text-slate-600"> ({path})</span> : null}
    </li>
  );
}

function ItemRow({
  item,
  busy,
  onDecide,
}: {
  item: ImportItem;
  busy: boolean;
  onDecide: (request: DecisionRequest) => void;
}) {
  const { t } = useTranslation("editor");
  return (
    <tr data-testid="import-item" data-seq={item.seq}>
      <td className={TABLE_CELL}>{item.seq + 1}</td>
      <td className={`${TABLE_CELL} break-all`}>{item.source}</td>
      <td className={TABLE_CELL}>{t(`import.kind_${item.kind}`)}</td>
      <td className={TABLE_CELL}>
        {item.diagnostics.length === 0 ? (
          t("import.no_findings")
        ) : (
          <ul className="list-inside list-disc">
            {item.diagnostics.map((diagnostic, index) => (
              <Finding
                key={index}
                code={diagnostic.code}
                params={diagnostic.params}
                path={diagnostic.path}
              />
            ))}
          </ul>
        )}
      </td>
      <td className={TABLE_CELL}>
        {item.kind === "create" && item.candidates.length > 0 ? (
          <DecisionControl item={item} busy={busy} onDecide={onDecide} />
        ) : (
          item.decision !== null && t(`import.decision_${item.decision}`)
        )}
      </td>
    </tr>
  );
}

function DecisionControl({
  item,
  busy,
  onDecide,
}: {
  item: ImportItem;
  busy: boolean;
  onDecide: (request: DecisionRequest) => void;
}) {
  const { t } = useTranslation("editor");
  const decisionId = useId();
  const candidateId = useId();
  const decision = item.decision ?? "create";
  const linked = item.duplicate_of ?? item.candidates[0]?.uri ?? null;
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={decisionId} className="sr-only">
        {t("import.decision_label", { seq: item.seq + 1 })}
      </label>
      <select
        id={decisionId}
        className={SELECT}
        value={decision}
        disabled={busy}
        onChange={(event) => {
          const chosen = event.target.value as DecisionRequest["decision"];
          onDecide({
            seq: item.seq,
            decision: chosen,
            duplicate_of: chosen === "link" ? linked : null,
          });
        }}
      >
        {DECISIONS.map((name) => (
          <option key={name} value={name}>
            {t(`import.decision_${name}`)}
          </option>
        ))}
      </select>
      {decision === "link" && (
        <>
          <label htmlFor={candidateId} className="sr-only">
            {t("import.candidate_label", { seq: item.seq + 1 })}
          </label>
          <select
            id={candidateId}
            className={SELECT}
            value={item.duplicate_of ?? ""}
            disabled={busy}
            onChange={(event) =>
              onDecide({ seq: item.seq, decision: "link", duplicate_of: event.target.value })
            }
          >
            {item.candidates.map((candidate) => (
              <option key={candidate.uri} value={candidate.uri}>
                {candidate.label} ({candidate.source})
              </option>
            ))}
          </select>
        </>
      )}
    </div>
  );
}

function DoneStep({ batch, result }: { batch: BatchView; result: CommitResult | null }) {
  const { t } = useTranslation(["editor", "errors"]);
  const errorMessage = useErrorMessage();
  const queryClient = useQueryClient();
  const revert = useRevertBatch();
  const [reverted, setReverted] = useState<RevertResult | null>(null);
  const written = useImportItems(batch.id, { offset: 0, limit: 1, outcome: "written" });
  const writtenCount = result?.written.length ?? written.data?.total ?? 0;
  const firstWritten = result?.written[0];
  const status = reverted?.status ?? batch.status;

  let body: ReactNode = null;
  if (reverted !== null) {
    body = (
      <div role="status" className="flex flex-col gap-2">
        <p className="font-medium text-slate-900" data-testid="import-restored">
          {t("import.reverted", { count: reverted.restored.length })}
        </p>
        {reverted.left.length > 0 && (
          <>
            <p className="text-amber-900">{t("import.left", { count: reverted.left.length })}</p>
            <ul className="list-inside list-disc text-sm">
              {reverted.left.map((outcome, index) => (
                <Finding
                  key={outcome.record_id ?? index}
                  code={outcome.code ?? ""}
                  params={outcome.params}
                />
              ))}
            </ul>
          </>
        )}
      </div>
    );
  }

  return (
    <section aria-label={t("import.committed_heading")} className="flex w-full flex-col gap-3">
      <h2 className="text-lg font-semibold text-slate-900">{t("import.committed_heading")}</h2>
      <p className="text-slate-800" data-testid="import-batch-id">
        {t("import.batch_id", { id: batch.id })}
      </p>
      <div role="status" className="flex flex-col gap-1">
        <p className="font-medium text-slate-900" data-testid="import-written">
          {t("import.written", { count: writtenCount })}
        </p>
        {result !== null && result.refused.length > 0 && (
          <p className="text-amber-900" data-testid="import-not-written">
            {t("import.not_written", { count: result.refused.length })}
          </p>
        )}
        {status === "reverted" && reverted === null && (
          <p className="text-slate-800">{t("import.status_reverted")}</p>
        )}
      </div>
      {firstWritten !== undefined && (
        <Link to={editorPath(firstWritten)} className={STANDALONE_LINK}>
          {t("import.open_first")}
        </Link>
      )}
      <a className={STANDALONE_LINK} href={`/api/batches/${batch.id}/diagnostics.csv`} download>
        {t("import.export")}
      </a>
      {body}
      {revert.error !== null && (
        <p className={ERROR} role="alert">
          {errorMessage(revert.error) ?? t("import.revert_failed")}
        </p>
      )}
      {status === "committed" && (
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={revert.isPending}
          onClick={() =>
            revert.mutate(batch.id, {
              onSuccess: (done) => {
                setReverted(done);
                void queryClient.invalidateQueries({ queryKey: ["batches", batch.id] });
              },
            })
          }
        >
          {revert.isPending ? t("import.reverting") : t("import.revert")}
        </button>
      )}
    </section>
  );
}
