import type { BundleVocabulary } from "../vocab/useVocabBundle.ts";
import { useLanguage } from "./environment.ts";
import { MAX_PILLS, type PickerTerm, type PickerValue, pickerTerm } from "./pickerTerms.ts";
import { TermCombobox } from "./TermCombobox.tsx";
import { TermPills } from "./TermPills.tsx";
import { ValueChips } from "./ValueChips.tsx";

interface ValueSetPickerProps {
  /** The card label: names the controls. */
  label: string;
  vocabulary: BundleVocabulary;
  /** The values of the record this Value Set's card shows. */
  values: PickerValue[];
  disabled: boolean;
  onAdd: (term: PickerTerm) => void;
  onRemove: (values: PickerValue[]) => void;
}

/**
 * Picks terms of one Value Set (Phase 2 Step 2.3; spec §7.1, §7.3):
 *
 * - **enumerated**, at most {@link MAX_PILLS} offered terms: segmented toggle pills
 *   (`TermPills`);
 * - **enumerated** with more terms: the values as removable chips (`ValueChips`) and a
 *   searchable list of the terms (`TermCombobox`, filtered in the browser);
 * - **rule**: chips and a combobox that searches `GET /api/vocab/{id}/terms?q=` (150 ms
 *   debounce) and shows the pinned shortlist on focus.
 *
 * Deprecated terms are never offered; a value that is one is still shown, with a "deprecated"
 * badge, and can be removed. Every option and value shows its scope note on hover and through
 * `aria-describedby`. All of it works with arrow keys, `Enter` and `Escape`; chips go with
 * `Delete`.
 */
export function ValueSetPicker({
  label,
  vocabulary,
  values,
  disabled,
  onAdd,
  onRemove,
}: ValueSetPickerProps) {
  const language = useLanguage();
  const offered = vocabulary.terms
    .filter((term) => !term.deprecated)
    .map((term) => pickerTerm(term, language));
  if (vocabulary.mode === "enumerated" && offered.length <= MAX_PILLS) {
    return (
      <TermPills
        label={label}
        terms={offered}
        values={values}
        disabled={disabled}
        onAdd={onAdd}
        onRemove={onRemove}
      />
    );
  }
  return (
    <div className="flex flex-col gap-2">
      <ValueChips
        label={label}
        values={values}
        disabled={disabled}
        onRemove={(value) => onRemove([value])}
      />
      <TermCombobox
        label={label}
        vocabulary={vocabulary}
        present={new Set(values.map((value) => value.id))}
        disabled={disabled}
        onPick={onAdd}
      />
    </div>
  );
}
