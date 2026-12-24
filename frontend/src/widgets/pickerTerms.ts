/**
 * What the Value Set pickers (`ValueSetPicker` and its parts) show: terms to offer and the values
 * a record already has, each with its label, scope note and deprecation.
 */
import type { BundleTerm, BundleVocabulary } from "../vocab/useVocabBundle.ts";
import { localized, termLabel } from "./vocab.ts";

/** A term a picker offers. */
export interface PickerTerm {
  uri: string;
  label: string;
  /** In the UI language; `""` when the term has none. */
  scopeNote: string;
}

/** A value the record has, as a picker shows it. */
export interface PickerValue {
  /** The entry key at the path (`null` for a single value). */
  key: string | null;
  id: string;
  name: string;
  scopeNote: string;
  /** The Value Set marks the term deprecated: shown with a badge, never offered. */
  deprecated: boolean;
  /** What to say about a value that is not a known entity ("Not known here"), else absent. */
  note?: string | null;
  /** The value is described in the record itself: it has no card, and its address is not shown. */
  embedded?: boolean;
}

/** Most terms shown as segmented pills; more become a searchable list. */
export const MAX_PILLS = 6;

/** A bundle term as a {@link PickerTerm} in `language`. */
export function pickerTerm(term: BundleTerm, language: string): PickerTerm {
  return {
    uri: term.uri,
    label: termLabel(term, language),
    scopeNote: localized(term.scope_note ?? null, language),
  };
}

/** The bundle term of `vocabulary` with `uri`, if any. */
export function bundleTerm(vocabulary: BundleVocabulary, uri: string): BundleTerm | null {
  return vocabulary.terms.find((term) => term.uri === uri) ?? null;
}

/** Whether `label` starts with `q`, or has a word that does, ignoring case (as the server). */
export function labelMatches(label: string, q: string): boolean {
  const wanted = q.trim().toLowerCase();
  if (wanted === "") {
    return true;
  }
  const lowered = label.toLowerCase();
  return lowered.startsWith(wanted) || lowered.includes(` ${wanted}`);
}
