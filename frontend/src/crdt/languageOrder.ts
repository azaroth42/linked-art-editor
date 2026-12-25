/**
 * The one order of languages texts are chosen in (contract 1.19c §2.1, ADR-0082): the languages the
 * reader asks for, a text with no language (`und`), English, then whatever there is. The
 * TypeScript mirror of `lae.labels.order` and of `match_label` in `lae.labels.transclude`; the
 * order is tested with `backend/tests/labels/data/language_order_cases.json` on both sides.
 *
 * This is the only code that builds such a list. Components get it from `useLanguageOrder`
 * (`app/useLanguageOrder.ts`) and choose with {@link matchLabel} or {@link chooseText}. The words of the
 * product itself (slot, section and Value Set titles) follow the interface language instead
 * (`localized` in `widgets/vocab.ts`).
 */
import { normalizeTag, primaryLanguage, UNDETERMINED } from "./langtags.ts";

/** What a reader is shown before a text in any other language. */
export const ENGLISH = "en";

/** The languages a reader asks for. */
export interface Asked {
  /** In canonical case, best first, no repeats, never `und`. */
  ranges: readonly string[];
  /** True: the user's stored list. False: a browser's list. */
  chosen: boolean;
}

/** `tags` as {@link Asked}: without malformed ones, repeats and `und`. */
export function askedFor(tags: readonly string[], chosen: boolean): Asked {
  const ranges = new Set(tags.map(normalizeTag).filter((tag) => tag !== null));
  ranges.delete(UNDETERMINED);
  return { ranges: [...ranges], chosen };
}

/** The shorter forms of `tag`, longest first; none ends in a one-character subtag. */
function shorter(tag: string): string[] {
  const subtags = tag.split("-");
  const forms: string[] = [];
  for (let end = subtags.length - 1; end > 0; end -= 1) {
    if ((subtags[end - 1] ?? "").length > 1) {
      forms.push(subtags.slice(0, end).join("-"));
    }
  }
  return forms;
}

/**
 * Each of `ranges` followed by its shorter forms, without repeats. A shorter form that a later range
 * equals or begins with follows that one: `en-GB en-US` gives `en-GB en-US en`.
 */
export function widen(ranges: readonly string[]): string[] {
  const result = new Set<string>();
  for (const [index, tag] of ranges.entries()) {
    const later = ranges.slice(index + 1);
    result.add(tag);
    for (const form of shorter(tag)) {
      if (!later.some((other) => other === form || other.startsWith(`${form}-`))) {
        result.add(form);
      }
    }
  }
  return [...result];
}

const isEnglish = (tag: string) => primaryLanguage(tag) === ENGLISH;

/**
 * The ranges to choose a text by, best first. English after another language is how a browser's
 * list usually ends, so there it goes after `und`; in a list the user made it stays where they put
 * it. A reader who asks for nothing gets `labelLanguage`.
 */
export function languageOrder({ ranges, chosen }: Asked, labelLanguage: string): string[] {
  const first = ranges[0];
  if (first === undefined) {
    return [...new Set([...widen([labelLanguage]), UNDETERMINED, ENGLISH])];
  }
  const split = !chosen && !isEnglish(first);
  const theirs = split ? ranges.filter((tag) => !isEnglish(tag)) : ranges;
  const backstop = split ? ranges.filter(isEnglish) : [];
  return [...new Set([...widen(theirs), UNDETERMINED, ...widen(backstop), ENGLISH])];
}

/**
 * The first of `tags` that `order` asks for, or `null` (Python's `match_label`): for each range the
 * exact tag, else the alphabetically first longer one; `und` matches only itself.
 */
export function matchTag(tags: Iterable<string>, order: readonly string[]): string | null {
  const sorted = [...tags].sort((a, b) => (a.toLowerCase() < b.toLowerCase() ? -1 : 1));
  for (const range of order) {
    const wanted = range.toLowerCase();
    const match =
      sorted.find((tag) => tag.toLowerCase() === wanted) ??
      (wanted === UNDETERMINED
        ? undefined
        : sorted.find((tag) => tag.toLowerCase().startsWith(`${wanted}-`)));
    if (match !== undefined) {
      return match;
    }
  }
  return null;
}

type Texts = Readonly<Record<string, string>> | null | undefined;

/** The text of `texts` (by language tag) that `order` asks for, or `null`. */
export function matchLabel(texts: Texts, order: readonly string[]): string | null {
  const tag = matchTag(Object.keys(texts ?? {}), order);
  return tag === null ? null : (texts?.[tag] ?? null);
}

/** {@link matchLabel}, else the first text: none is hidden for its language. `""` without any. */
export function chooseText(texts: Texts, order: readonly string[]): string {
  return matchLabel(texts, order) ?? Object.values(texts ?? {})[0] ?? "";
}
