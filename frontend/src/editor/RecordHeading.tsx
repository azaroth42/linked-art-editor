import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { CLASS_LABEL, PAGE_HEADING, RECORD_ADDRESS } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import { displayLabel } from "../crdt/displayLabel.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { useYPath } from "../crdt/useYPath.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";

/**
 * The heading of the editor page: the record's label as the `<h1>`, with "Editing" and the class
 * above it and the record id below, and the document title "Edit: <label> (<class>)". The class is
 * also in the `<h1>` for screen readers, which move from heading to heading.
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
  known,
}: {
  id: string;
  /** The record as loaded, or `null` when there is none. */
  jsonld: JsonObject | null;
  /** The live draft once it is synced, else `null`. */
  doc: Y.Doc | null;
  labelLanguage: string | null;
  /** What the concept records here state (`useRecognisedConcepts`). */
  known: EquivalentsOf;
}) {
  const { t } = useTranslation("editor");
  const names = useYPath(doc, "identified_by");
  const order = useLanguageOrder(labelLanguage ?? undefined);
  const source =
    doc === null || names.error !== null ? jsonld : { ...jsonld, identified_by: names.json };
  const loaded = jsonld !== null && labelLanguage !== null;
  const label =
    loaded && source !== null ? displayLabel(source, labelLanguage, order, known) : null;
  const recordClass = typeof jsonld?.type === "string" ? jsonld.type : null;
  const text = label?.text ?? t(loaded ? "page.untitled" : "page.title");
  const className =
    loaded && recordClass !== null
      ? t(`classes.${recordClass}`, { defaultValue: recordClass })
      : null;
  let title = text;
  if (className !== null) {
    title = t("page.title_of_class", { label: text, class: className });
  } else if (loaded) {
    title = t("page.title_of", { label: text });
  }
  useDocumentTitle(title);

  return (
    <hgroup className="flex max-w-full min-w-0 flex-col gap-1.5">
      {loaded && (
        <p className="flex flex-wrap items-center gap-2 text-ink-muted">
          {t("page.editing")}
          {className !== null && <span className={CLASS_LABEL}>{className}</span>}
        </p>
      )}
      <h1
        className={`${PAGE_HEADING} line-clamp-4 wrap-anywhere [unicode-bidi:plaintext] sm:line-clamp-3 ${
          loaded && label === null ? "text-ink-subtle italic" : "text-ink"
        }`}
        title={label?.text}
      >
        <span lang={label?.language ?? undefined}>{text}</span>
        {className !== null && (
          <span className="sr-only">{t("page.heading_class", { class: className })}</span>
        )}
      </h1>
      <p className={RECORD_ADDRESS}>{t("page.record_id", { id })}</p>
    </hgroup>
  );
}
