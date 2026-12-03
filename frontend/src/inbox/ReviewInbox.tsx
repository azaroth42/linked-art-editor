import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import {
  type DraftSummary,
  type InboxFilters,
  NO_FILTERS,
  useDrafts,
  useExtendDraft,
  useInvalidateDrafts,
  type ValidationFilter,
} from "../api/hooks/collab.ts";
import { PAGE_HEADING, PRIMARY_BUTTON, SECONDARY_BUTTON, STANDALONE_LINK } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { DiscardButton } from "../editor/DiscardButton.tsx";
import { useFormatters } from "../i18n/useFormatters.ts";

const VALIDATION_FILTERS: readonly ValidationFilter[] = [
  "ok",
  "warnings",
  "violations",
  "blocked",
  "unchecked",
];

const EXPIRY_FORMAT: Intl.DateTimeFormatOptions = { dateStyle: "medium", timeStyle: "short" };

/** `?contributor=` values: some contributor is a person, or an AI agent. */
const HUMAN = "human";
const AGENT = "agent";

/** Largest `expires_within` (hours) the form offers: the default TTL, five days. */
const MAX_EXPIRES_WITHIN = 120;

const LABEL = "text-sm font-medium text-slate-900";
const INPUT = "min-h-6 rounded border border-slate-400 bg-white px-2 py-1 text-slate-900";

/** The draft's validation summary in words; `null`: not checked since its last edit. */
function ValidationCell({ draft }: { draft: DraftSummary }) {
  const { t } = useTranslation("common");
  const summary = draft.validation ?? null;
  if (summary === null) {
    return <span className="text-slate-700">{t("inbox.validation.unchecked")}</span>;
  }
  return (
    <span data-validation={summary.status}>
      {t(`inbox.validation.${summary.status}`, {
        violations: summary.violations,
        warnings: summary.warnings,
      })}
    </span>
  );
}

function DraftRow({ draft }: { draft: DraftSummary }) {
  const { t } = useTranslation(["common", "errors"]);
  const errorMessage = useErrorMessage();
  const { formatDate, formatList } = useFormatters();
  const extend = useExtendDraft();
  const invalidate = useInvalidateDrafts();
  const [failure, setFailure] = useState<string | null>(null);
  const people = draft.contributors.map(
    (person) => person.display_name ?? t("common:inbox.someone"),
  );
  return (
    <tr className="border-t border-slate-200 align-top" data-record={draft.record_id}>
      <th scope="row" className="py-2 pe-3 text-start font-normal">
        <Link to={`/edit/${draft.record_id}`} className={STANDALONE_LINK}>
          {draft.label}
        </Link>
        <span className="block text-sm text-slate-700">{draft.type}</span>
      </th>
      <td className="py-2 pe-3">
        {people.length > 0 ? formatList(people) : t("common:inbox.no_contributors")}
      </td>
      <td className="py-2 pe-3">
        <ValidationCell draft={draft} />
      </td>
      <td className="py-2 pe-3">{formatDate(draft.expires_at, EXPIRY_FORMAT)}</td>
      <td className="py-2">
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={extend.isPending}
            onClick={() => {
              setFailure(null);
              extend.mutate(draft.record_id, {
                onError: (error) => setFailure(errorMessage(error) ?? t("common:inbox.failed")),
              });
            }}
          >
            {t("common:inbox.extend")}
          </button>
          <Link to={`/edit/${draft.record_id}`} className={PRIMARY_BUTTON}>
            {t("common:inbox.inspect")}
          </Link>
          <DiscardButton
            recordId={draft.record_id}
            draftEpoch={draft.draft_epoch}
            disabled={false}
            onStart={() => setFailure(null)}
            onDiscarded={() => void invalidate()}
            onFailed={() => void invalidate()}
          />
        </div>
        {failure !== null && (
          <p role="alert" className="mt-1 text-red-800">
            {failure}
          </p>
        )}
      </td>
    </tr>
  );
}

/**
 * `/inbox`: the Review Inbox (Step 2.9; Editor-only). Every open draft, closest to expiry first,
 * with its contributors, the validation summary of its current state (or "not checked since the
 * last edit") and when it expires; filters by contributor, validation and expiry; and the
 * actions Extend TTL, Inspect & Publish (the editor, whose Publish dialog validates afresh) and
 * Discard.
 */
export function ReviewInbox() {
  const { t } = useTranslation(["common", "errors"]);
  useDocumentTitle(t("common:inbox.title"));
  const errorMessage = useErrorMessage();
  const formId = useId();
  const [filters, setFilters] = useState<InboxFilters>(NO_FILTERS);
  const [contributor, setContributor] = useState("");
  const [validation, setValidation] = useState<ValidationFilter[]>([]);
  const [hours, setHours] = useState("");
  const drafts = useDrafts(filters);
  const list = drafts.data ?? [];

  const apply = (event: FormEvent) => {
    event.preventDefault();
    const within = Number.parseInt(hours, 10);
    setFilters({
      contributor: contributor === "" ? null : contributor,
      validation,
      expiresWithin: Number.isFinite(within) ? within : null,
    });
  };
  const toggle = (value: ValidationFilter, checked: boolean) =>
    setValidation((current) =>
      checked ? [...current, value] : current.filter((item) => item !== value),
    );

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("common:inbox.title")}</h1>
      <p className="text-slate-700">{t("common:inbox.intro")}</p>
      <form
        id={formId}
        onSubmit={apply}
        aria-label={t("common:inbox.filters")}
        className="flex flex-wrap items-end gap-4 rounded border border-slate-300 p-3"
      >
        <label className="flex flex-col gap-1">
          <span className={LABEL}>{t("common:inbox.contributor")}</span>
          <select
            className={INPUT}
            value={contributor}
            onChange={(event) => setContributor(event.target.value)}
          >
            <option value="">{t("common:inbox.contributor_any")}</option>
            <option value={HUMAN}>{t("common:inbox.contributor_human")}</option>
            <option value={AGENT}>{t("common:inbox.contributor_agent")}</option>
          </select>
        </label>
        <fieldset className="flex flex-col gap-1">
          <legend className={LABEL}>{t("common:inbox.validation_filter")}</legend>
          <div className="flex flex-wrap gap-3">
            {VALIDATION_FILTERS.map((value) => (
              <label key={value} className="inline-flex min-h-6 items-center gap-1">
                <input
                  type="checkbox"
                  checked={validation.includes(value)}
                  onChange={(event) => toggle(value, event.target.checked)}
                />
                {t(`common:inbox.filter.${value}`)}
              </label>
            ))}
          </div>
        </fieldset>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>{t("common:inbox.expires_within")}</span>
          <input
            type="number"
            min={1}
            max={MAX_EXPIRES_WITHIN}
            className={INPUT}
            value={hours}
            onChange={(event) => setHours(event.target.value)}
          />
        </label>
        <button type="submit" className={PRIMARY_BUTTON}>
          {t("common:inbox.apply")}
        </button>
      </form>
      {drafts.isError && (
        <p role="alert" className="text-red-800">
          {errorMessage(drafts.error) ?? t("common:inbox.load_error")}
        </p>
      )}
      {drafts.isPending && <p className="text-slate-700">{t("common:status.loading")}</p>}
      {drafts.isSuccess && list.length === 0 && (
        <p className="text-slate-700">{t("common:inbox.empty")}</p>
      )}
      {list.length > 0 && (
        <table className="w-full text-start" data-testid="inbox-table">
          <caption className="sr-only">{t("common:inbox.caption")}</caption>
          <thead>
            <tr className="text-start text-sm text-slate-700">
              <th scope="col" className="pe-3 text-start">
                {t("common:inbox.column.record")}
              </th>
              <th scope="col" className="pe-3 text-start">
                {t("common:inbox.column.contributors")}
              </th>
              <th scope="col" className="pe-3 text-start">
                {t("common:inbox.column.validation")}
              </th>
              <th scope="col" className="pe-3 text-start">
                {t("common:inbox.column.expires")}
              </th>
              <th scope="col" className="text-start">
                {t("common:inbox.column.actions")}
              </th>
            </tr>
          </thead>
          <tbody>
            {list.map((draft) => (
              <DraftRow key={draft.record_id} draft={draft} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
