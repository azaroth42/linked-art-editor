/**
 * The languages of a Linked Art name or text, as the server reads them: the TypeScript mirror of
 * what `deriveLabel` and `displayLabel` need of `backend/src/lae/labels/langtags.py` (Step 1.19a,
 * contract 1.19c).
 *
 * {@link languageTagOf} equals Python's `language_tag(entry, known)` for every JSON value: the
 * `notation`, if it is a well-formed tag once stripped, decides alone (shortened through
 * {@link ISO_639_2_TO_1}); otherwise the first address the entry stands for that is an AAT
 * language concept of the table (`AAT_LANGUAGE_TAGS` in `widgets/languages.ts`, the frontend's
 * only copy of it); otherwise `"und"`. `derived_label_cases.json` proves both tables equal to
 * Python's.
 */
import { conceptKey, type EquivalentsOf, standsFor } from "../vocab/concepts.ts";
import { AAT_LANGUAGE_TAGS } from "../widgets/languages.ts";
import { isObject, type JsonObject, own } from "./rules.ts";

/** The tag of a language that is not stated or not recognised. */
export const UNDETERMINED = "und";

/**
 * Python's whitespace (`str.isspace`, `str.strip`, `str.split`): exactly these 29 code points,
 * as the body of a character class. JavaScript's `\s` and `trim()` use another set (they include
 * U+FEFF and exclude U+001C–U+001F and U+0085), so they are never used here.
 */
export const WHITESPACE_CLASS =
  "\\u0009-\\u000D\\u001C-\\u001F\\u0020\\u0085\\u00A0\\u1680\\u2000-\\u200A\\u2028\\u2029\\u202F\\u205F\\u3000";

const EDGE_WHITESPACE = new RegExp(`^[${WHITESPACE_CLASS}]+|[${WHITESPACE_CLASS}]+$`, "gu");

/** `text` without leading and trailing whitespace: Python's `str.strip()`. */
export function stripWhitespace(text: string): string {
  return text.replace(EDGE_WHITESPACE, "");
}

/**
 * ISO 639-2 (bibliographic and terminology) codes of the table's languages → their ISO 639-1
 * code: Python's `ISO_639_2_TO_1`.
 */
// prettier-ignore
export const ISO_639_2_TO_1: ReadonlyMap<string, string> = new Map(
  Object.entries({
    afr: "af", alb: "sq", sqi: "sq", ara: "ar", arm: "hy", hye: "hy", baq: "eu", eus: "eu",
    bel: "be", ben: "bn", bul: "bg", cat: "ca", chi: "zh", zho: "zh", hrv: "hr", cze: "cs",
    ces: "cs", dan: "da", dut: "nl", nld: "nl", eng: "en", epo: "eo", est: "et", fin: "fi",
    fre: "fr", fra: "fr", glg: "gl", geo: "ka", kat: "ka", ger: "de", deu: "de", heb: "he",
    hin: "hi", ice: "is", isl: "is", ind: "id", ita: "it", jpn: "ja", kor: "ko", lat: "la",
    lav: "lv", lit: "lt", mac: "mk", mkd: "mk", mlt: "mt", nno: "nn", pol: "pl", por: "pt",
    rum: "ro", ron: "ro", rus: "ru", san: "sa", srp: "sr", slo: "sk", slk: "sk", slv: "sl",
    spa: "es", swe: "sv", tam: "ta", tha: "th", tib: "bo", bod: "bo", tur: "tr", ukr: "uk",
    urd: "ur", vie: "vi", wel: "cy", cym: "cy", yid: "yi", gre: "el", ell: "el", nob: "nb",
    oci: "oc",
  }),
);

/** A well-formed tag (Python's `_TAG_RE`, matched in full). */
const TAG = /^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$/;

/** The first subtag of a tag, lower case (Python's `primary_language`). */
export function primaryLanguage(tag: string): string {
  return (tag.split("-")[0] ?? "").toLowerCase();
}

/** `tag` in canonical BCP-47 form, or `null` if it is malformed (Python's `normalize_tag`). */
export function normalizeTag(tag: string): string | null {
  const stripped = stripWhitespace(tag);
  if (!TAG.test(stripped)) {
    return null;
  }
  const [language = "", ...rest] = stripped.toLowerCase().split("-");
  const subtags = [ISO_639_2_TO_1.get(language) ?? language];
  let afterSingleton = false;
  for (const subtag of rest) {
    if (subtag.length === 1) {
      afterSingleton = true;
    }
    if (!afterSingleton && /^[a-z]{4}$/.test(subtag)) {
      subtags.push(subtag.charAt(0).toUpperCase() + subtag.slice(1));
    } else if (!afterSingleton && /^[a-z]{2}$/.test(subtag)) {
      subtags.push(subtag.toUpperCase());
    } else {
      subtags.push(subtag);
    }
  }
  return subtags.join("-");
}

/** The `conceptKey` of each AAT language of the table → its tag. */
export const TAG_OF: ReadonlyMap<string, string> = new Map(
  [...AAT_LANGUAGE_TAGS].map(([concept, tag]) => [conceptKey(`aat:${concept}`), tag]),
);

/**
 * The BCP-47 tag of one `language` entry (Python's `language_tag`): its notation, else the first
 * of the addresses it stands for that is an AAT language of the table, else `und`.
 */
export function languageTagOf(entry: unknown, known: EquivalentsOf): string {
  if (!isObject(entry)) {
    return UNDETERMINED;
  }
  const notation = own(entry, "notation");
  const tag = typeof notation === "string" ? normalizeTag(notation) : null;
  if (tag !== null) {
    return tag;
  }
  const concept = standsFor(entry, TAG_OF, known);
  return (concept === null ? undefined : TAG_OF.get(concept)) ?? UNDETERMINED;
}

/** Every language of a name or text without repeats, `und` only if none is known (Python's
 * `language_tags`). */
export function languageTagsOf(node: JsonObject, known: EquivalentsOf): string[] {
  const stated = own(node, "language");
  const entries: unknown[] = Array.isArray(stated) ? stated : [stated];
  const tags = new Set(entries.map((entry) => languageTagOf(entry, known)));
  tags.delete(UNDETERMINED);
  return tags.size > 0 ? [...tags] : [UNDETERMINED];
}
