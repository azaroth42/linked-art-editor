/**
 * From a date as people write it to the EDTF the date field takes (issue #383): "c. 1905" is
 * `1905~`, "1905-1910" is `1905/1910`. The field offers the result; nothing is rewritten unasked.
 * Only forms with one reading are known here; anything else has no suggestion.
 */
import { parseEdtf } from "./edtfBounds.ts";

const YEAR = String.raw`(\d{4})`;
const DASH = String.raw`\s*(?:-|–|—|to|until)\s*`;

const FORMS: readonly [RegExp, (...groups: string[]) => string][] = [
  // about a year: c. 1905, ca 1905, circa 1905, around 1905, about 1905, 1905 circa
  [
    new RegExp(`^(?:c\\.?|ca\\.?|circa|around|about|approx\\.?|approximately)\\s*${YEAR}$`),
    (y) => `${y}~`,
  ],
  [new RegExp(`^${YEAR}\\s*(?:c\\.?|ca\\.?|circa)$`), (y) => `${y}~`],
  // perhaps a year: 1905 (?), probably 1905
  [new RegExp(`^${YEAR}\\s*\\(\\?\\)$`), (y) => `${y}?`],
  [new RegExp(`^(?:probably|possibly|perhaps)\\s+${YEAR}$`), (y) => `${y}?`],
  // from one year to another: 1905-1910, 1905 – 1910, 1905 to 1910, between 1905 and 1910
  [new RegExp(`^(?:from\\s+)?${YEAR}${DASH}${YEAR}$`), (a, b) => `${a}/${b}`],
  [new RegExp(`^between\\s+${YEAR}\\s+and\\s+${YEAR}$`), (a, b) => `${a}/${b}`],
  // open at one end: before 1905, after 1905
  [new RegExp(`^(?:before|until)\\s+${YEAR}$`), (y) => `../${y}`],
  [new RegExp(`^(?:after|since|from)\\s+${YEAR}$`), (y) => `${y}/..`],
  // a decade or a century: 1900s is not offered (decade or century?); 1920s, 19th century
  [/^(\d{2})([1-9])0s$/, (century, decade) => `${century}${decade}X`],
  [
    /^(\d{1,2})(?:st|nd|rd|th)\s+century$/,
    (ordinal) => `${String(Number(ordinal) - 1).padStart(2, "0")}XX`,
  ],
  // a day or a month the other way round: 15.07.1642, 15/07/1642 are left alone (day or month
  // first?); 1642.07.15 and 1642/07/15 have one reading.
  [/^(\d{4})[./](\d{2})[./](\d{2})$/, (y, m, d) => `${y}-${m}-${d}`],
];

/** The EDTF `text` most likely means, or `null`: unknown form, or the result is not a date. */
export function suggestEdtf(text: string): string | null {
  const normal = text.trim().toLowerCase().replaceAll(/\s+/g, " ");
  for (const [form, build] of FORMS) {
    const match = form.exec(normal);
    if (match !== null) {
      const suggestion = build(...match.slice(1));
      return suggestion !== "" && suggestion !== text.trim() && parseEdtf(suggestion).ok
        ? suggestion
        : null;
    }
  }
  return null;
}
