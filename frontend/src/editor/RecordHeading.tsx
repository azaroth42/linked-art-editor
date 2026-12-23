import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { BADGE_NEUTRAL, PAGE_HEADING, RECORD_ADDRESS } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { displayLabel, localeChain } from "../crdt/displayLabel.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { useYPath } from "../crdt/useYPath.ts";

/**
 * The heading of the editor page: the record's label as the `<h1>`, with "Editing" and the class
 * above it and the record id below, and the document title "Edit: <label>".
 *
 * The label is chosen as in search results and the Public Reader ({@link displayLabel}) and
 * follows the names of the live draft (the root `_label` is only ever derived from them, so the
 * loaded one stands); until the draft is there, the names are the loaded record's. A record
 * without a label shows "Untitled record". While no record is loaded (loading, not found, deleted)
 * the heading and the title are "Edit record". The component subscribes to the names itself, so
 * typing a title does not render the whole page again.
 */
export function RecordHeading({
  id,
  jsonld,
  doc,
  labelLanguage,
}: {
  id: string;
  /** The record as loaded, or `null` when there is none. */
  jsonld: JsonObject | null;
  /** The live draft once it is synced, else `null`. */
  doc: Y.Doc | null;
  labelLanguage: string | null;
}) {
  const { t } = useTranslation("editor");
  const names = useYPath(doc, "identified_by");
  const chain = useMemo(() => localeChain(), []);
  const source =
    doc === null || names.error !== null ? jsonld : { ...jsonld, identified_by: names.json };
  const loaded = jsonld !== null && labelLanguage !== null;
  const label = loaded && source !== null ? displayLabel(source, labelLanguage, chain) : null;
  const recordClass = typeof jsonld?.type === "string" ? jsonld.type : null;
  const text = label?.text ?? t(loaded ? "page.untitled" : "page.title");
  useDocumentTitle(loaded ? t("page.title_of", { label: text }) : text);

  return (
    <hgroup className="flex max-w-full min-w-0 flex-col gap-1.5">
      {loaded && (
        <p className="flex flex-wrap items-center gap-2 text-sm text-ink-muted">
          {t("page.editing")}
          {recordClass !== null && (
            <span className={BADGE_NEUTRAL}>
              {t(`classes.${recordClass}`, { defaultValue: recordClass })}
            </span>
          )}
        </p>
      )}
      <h1
        className={`${PAGE_HEADING} line-clamp-4 wrap-anywhere [unicode-bidi:plaintext] sm:line-clamp-3 ${
          loaded && label === null ? "text-ink-subtle italic" : "text-ink"
        }`}
        title={label?.text}
        lang={label?.language ?? undefined}
      >
        {text}
      </h1>
      <p className={RECORD_ADDRESS}>{t("page.record_id", { id })}</p>
    </hgroup>
  );
}
