/**
 * A record's display label for this reader: the TypeScript mirror of what the server does for
 * search results, references and the Public Reader (`labels_from_record`, `match_label` and
 * `resolve_label` in `lae.labels`, `record_title` in `lae.reader.view`), so that the live draft is
 * named by the same rule as the published record.
 *
 * The label is the record's name for the first language range of the reader's order
 * (`languageOrder.ts`) that matches a name (of its primary names, if it has any); else the installation's
 * default ({@link deriveLabel}); else the stored root `_label`; else none.
 */
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { deriveLabel, LABEL_KEY, normalizeLabel, usableNames } from "./derivedLabel.ts";
import { UNDETERMINED } from "./langtags.ts";
import { matchTag } from "./languageOrder.ts";
import { type JsonObject, own } from "./rules.ts";

export interface DisplayLabel {
  text: string;
  /** The BCP-47 tag of the name it came from, or `null` when that is not known. */
  language: string | null;
}

/** The names by language tag, the first of each: of the primary names, if there are any. */
function labelsByLanguage(jsonld: JsonObject, known: EquivalentsOf): Map<string, string> {
  const names = usableNames(jsonld, known);
  const primaries = names.filter((name) => name.primary);
  const labels = new Map<string, string>();
  for (const { languages, content } of primaries.length > 0 ? primaries : names) {
    for (const tag of languages) {
      if (!labels.has(tag)) {
        labels.set(tag, content);
      }
    }
  }
  return labels;
}

/**
 * The language of `text`, as `label_language` in `lae.labels.transclude`: `und` is none. A name in
 * several languages has the first that `order` asks for.
 */
function languageOf(
  labels: ReadonlyMap<string, string>,
  text: string,
  order: readonly string[],
): string | null {
  const tags = [...labels.keys()].filter((tag) => tag !== UNDETERMINED && labels.get(tag) === text);
  return matchTag(tags, order);
}

/** The label of `jsonld` for `order`, or `null` for a record that has none yet. */
export function displayLabel(
  jsonld: JsonObject,
  labelLanguage: string,
  order: readonly string[],
  known: EquivalentsOf,
): DisplayLabel | null {
  const labels = labelsByLanguage(jsonld, known);
  const matched = matchTag(labels.keys(), order);
  if (matched !== null) {
    const text = labels.get(matched) ?? "";
    return { text: normalizeLabel(text), language: languageOf(labels, text, order) };
  }
  const derived = deriveLabel(jsonld, labelLanguage, known);
  if (derived !== null) {
    const tag = [...labels.keys()]
      .filter((key) => key !== UNDETERMINED && normalizeLabel(labels.get(key) ?? "") === derived)
      .sort((a, b) => (a.toLowerCase() < b.toLowerCase() ? -1 : 1))[0];
    return { text: derived, language: tag ?? null };
  }
  const stored = own(jsonld, LABEL_KEY);
  const text = typeof stored === "string" ? normalizeLabel(stored) : "";
  return text === "" ? null : { text, language: null };
}

/** What the name of a thing is chosen by, for one reader. */
export interface Reader {
  /** The reader's order of languages (`useLanguageOrder`). */
  order: readonly string[];
  /** The installation's label language, for a name in none of them. */
  labelLanguage: string;
  /** What the concept records here state (`useRecognisedConcepts`). */
  known: EquivalentsOf;
}

/** The name `identifiedBy` gives a thing, by the rule of a record's label; `null` without a `Name`. */
export function nameFrom(identifiedBy: unknown, reader: Reader): string | null {
  const node = { identified_by: identifiedBy } as JsonObject;
  return displayLabel(node, reader.labelLanguage, reader.order, reader.known)?.text ?? null;
}
