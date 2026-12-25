/**
 * A record's display label for this reader: the TypeScript mirror of what the server does for
 * search results, references and the Public Reader (`labels_from_record`, `match_label` and
 * `resolve_label` in `lae.labels`, `record_title` in `lae.reader.view`), so that the live draft is
 * named by the same rule as the published record.
 *
 * The label is the record's name for the first language range of the reader's locale chain that
 * matches a name (of its primary names, if it has any); else the installation's
 * default ({@link deriveLabel}); else the stored root `_label`; else none.
 */
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { deriveLabel, LABEL_KEY, normalizeLabel, usableNames } from "./derivedLabel.ts";
import { normalizeTag, UNDETERMINED } from "./langtags.ts";
import { type JsonObject, own } from "./rules.ts";

/** The range that ends every chain (Python's `FALLBACK_LOCALE`). */
const FALLBACK_LOCALE = "en";

export interface DisplayLabel {
  text: string;
  /** The BCP-47 tag of the name it came from, or `null` when that is not known. */
  language: string | null;
}

/**
 * The ranges the server gets for this browser (`locale_chain` in `lae/api/deps.py`): the languages
 * the browser asks for, each followed by its base language as browsers do in `Accept-Language`,
 * then `en`.
 */
export function localeChain(languages: readonly string[] = navigator.languages): string[] {
  const tags = languages.map(normalizeTag).filter((tag) => tag !== null);
  const chain: string[] = [];
  for (const [index, tag] of tags.entries()) {
    const base = tag.split("-")[0] ?? tag;
    // The base follows the last of a run of its variants: en-GB, en-US, en.
    const last = !tags.slice(index + 1).some((other) => other.split("-")[0] === base);
    for (const range of last ? [tag, base] : [tag]) {
      if (!chain.includes(range)) {
        chain.push(range);
      }
    }
  }
  if (chain.at(-1) !== FALLBACK_LOCALE) {
    chain.push(FALLBACK_LOCALE);
  }
  return chain;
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

/** RFC 4647 basic filtering, an exact match before a longer tag (Python's `match_label`). */
function matchTag(tags: readonly string[], chain: readonly string[]): string | null {
  for (const range of chain) {
    const wanted = range.toLowerCase();
    const match =
      tags.find((tag) => tag.toLowerCase() === wanted) ??
      tags.find((tag) => tag.toLowerCase().startsWith(`${wanted}-`));
    if (match !== undefined) {
      return match;
    }
  }
  return null;
}

/** The label of `jsonld` for `chain`, or `null` for a record that has none yet. */
export function displayLabel(
  jsonld: JsonObject,
  labelLanguage: string,
  chain: readonly string[],
  known: EquivalentsOf,
): DisplayLabel | null {
  const labels = labelsByLanguage(jsonld, known);
  const tags = [...labels.keys()].sort((a, b) => (a.toLowerCase() < b.toLowerCase() ? -1 : 1));
  const matched = matchTag(tags, chain);
  if (matched !== null) {
    return { text: normalizeLabel(labels.get(matched) ?? ""), language: matched };
  }
  const derived = deriveLabel(jsonld, labelLanguage, known);
  if (derived !== null) {
    const tag = tags.find((key) => normalizeLabel(labels.get(key) ?? "") === derived);
    return { text: derived, language: tag === undefined || tag === UNDETERMINED ? null : tag };
  }
  const stored = own(jsonld, LABEL_KEY);
  const text = typeof stored === "string" ? normalizeLabel(stored) : "";
  return text === "" ? null : { text, language: null };
}
