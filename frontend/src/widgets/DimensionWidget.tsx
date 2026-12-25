import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { addNode, removeEntry } from "../crdt/paths.ts";
import { claimsEveryValue } from "../vocab/useVocabBundle.ts";
import { DimensionEntry } from "./DimensionEntry.tsx";
import {
  DIMENSION_STATEMENT,
  isDimensionStatement,
  partPath,
  statementsPath,
} from "./dimensions.ts";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { TextNodeList } from "./TextNodeList.tsx";
import { boundVocabularyIds, findVocabulary, subFieldVocabulary } from "./vocab.ts";

/** The statement types, if the profile binds none to the record's statements. */
const STATEMENT_TYPES = "vocab:statement_types";

/**
 * `dimension`: `Dimension` nodes, each with a value, a unit (the Value Set bound to
 * `<slot path>.unit`), a type (the slot's Value Set) and the part measured (the Value Set bound to
 * `<slot path>.assigned_by[AttributeAssignment].classified_as`, `vocab:dimension_parts`; issue
 * #240). Below them, the Dimensions statements of the entity that has the dimensions: its
 * statements typed Dimensions statement (aat:300435430), which "Add" creates. They are the same
 * statements the Statements slot lists, shown here too so that the text and the measurements are
 * read and corrected together.
 */
export function DimensionWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const entries = useEntries(env.doc, slot.path, base);
  const typeVocabulary = subFieldVocabulary(
    env.bundle,
    env.recordClass,
    slot.path,
    "classified_as",
    slot.value_set,
  );
  const unitVocabulary = subFieldVocabulary(env.bundle, env.recordClass, slot.path, "unit");
  const parts = partPath(slot.path);
  const partVocabulary = findVocabulary(
    env.bundle,
    boundVocabularyIds(env.bundle, env.recordClass, parts)[0],
  );
  const partClaimsAll = claimsEveryValue(env.bundle, env.recordClass, parts);
  const statements = statementsPath(slot.path);
  const statementSlot: ProfileSlot = {
    id: `${slot.id}_statement`,
    label: { en: t("widgets.dimension.statements") },
    help_text: { en: t("widgets.dimension.statements_help") },
    path: statements,
    widget: "statement",
    value_set:
      boundVocabularyIds(env.bundle, env.recordClass, `${statements}.classified_as`)[0] ??
      STATEMENT_TYPES,
    multiple: true,
    required: false,
    advanced: false,
  };
  const add = () =>
    addNode(env.doc, slot.path, { type: "Dimension" }, { base, origin: env.origin });
  return (
    <>
      <SlotFieldset
        label={label}
        help={help}
        required={slot.required}
        onAdd={slot.multiple || entries.length === 0 ? add : null}
        addDisabled={env.disabled}
        empty={entries.length === 0}
      >
        {entries.map(([key, entry], index) => (
          <DimensionEntry
            key={key}
            entry={entry}
            name={t("widgets.entry", { label, number: index + 1 })}
            typeVocabulary={typeVocabulary}
            unitVocabulary={unitVocabulary}
            partVocabulary={partVocabulary}
            partClaimsAll={partClaimsAll}
            onRemove={() => removeEntry(env.doc, slot.path, key, { base, origin: env.origin })}
          />
        ))}
      </SlotFieldset>
      <TextNodeList
        slot={statementSlot}
        base={base}
        defaultType={DIMENSION_STATEMENT}
        only={(entry) => isDimensionStatement(entry, env.known)}
      />
    </>
  );
}
