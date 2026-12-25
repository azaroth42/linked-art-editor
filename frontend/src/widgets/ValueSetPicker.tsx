import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import type { BundleVocabulary } from "../vocab/useVocabBundle.ts";
import { MAX_PILLS, type PickerTerm, type PickerValue, pickerTerm } from "./pickerTerms.ts";
import { TermCombobox } from "./TermCombobox.tsx";
import { TermPills } from "./TermPills.tsx";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import { ValueChips } from "./ValueChips.tsx";
import type { Reference } from "./vocab.ts";

interface ValueSetPickerProps {
  /** The card label: names the controls. */
  label: string;
  vocabulary: BundleVocabulary;
  /** The values of the record this Value Set's card shows. */
  values: PickerValue[];
  /** The path of the list the values are in, and all it holds (also what other cards show). */
  path: string;
  held: readonly Reference[];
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
 * A term the list already has, on this card or another, also by another address (a local record of
 * the same AAT concept), is shown disabled with the reason (`useAlreadyGiven.ts`).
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
  path,
  held,
  disabled,
  onAdd,
  onRemove,
}: ValueSetPickerProps) {
  const order = useLanguageOrder();
  const offered = vocabulary.terms
    .filter((term) => !term.deprecated)
    .map((term) => pickerTerm(term, order));
  const pills = vocabulary.mode === "enumerated" && offered.length <= MAX_PILLS;
  const given = useAlreadyGiven(path, held, pills ? offered.map((term) => term.uri) : []);
  if (pills) {
    return (
      <TermPills
        label={label}
        terms={offered}
        values={values}
        given={given}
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
        path={path}
        held={held}
        disabled={disabled}
        onPick={onAdd}
      />
    </div>
  );
}
