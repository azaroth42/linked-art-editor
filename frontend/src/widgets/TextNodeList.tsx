import { useTranslation } from "react-i18next";

import { addNode, removeEntry, type YMap } from "../crdt/paths.ts";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { TextNodeEntry } from "./TextNodeEntry.tsx";
import { defaultClassification, subFieldVocabulary } from "./vocab.ts";

interface TextNodeListProps extends WidgetProps {
  /** The type of a new entry instead of the Value Set's default term (a statement's role). */
  defaultType?: string | null;
  /** Show only the entries this accepts (e.g. the statements of one type); `null`: all. */
  only?: ((entry: YMap) => boolean) | null;
}

/**
 * The `Name` or `LinguisticObject` nodes a slot path addresses (`identified_by[Name]`,
 * `referred_to_by[LinguisticObject]`), one {@link TextNodeEntry} each, or those `only` accepts.
 * A new entry takes the class of the path's filter and `defaultType`, else the type Value Set's
 * default term.
 */
export function TextNodeList({ slot, base, defaultType = null, only = null }: TextNodeListProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const all = useEntries(env.doc, slot.path, base);
  const entries = only === null ? all : all.filter(([, entry]) => only(entry));
  const typeVocabulary = subFieldVocabulary(
    env.bundle,
    env.recordClass,
    slot.path,
    "classified_as",
    slot.value_set,
  );

  const add = () =>
    addNode(
      env.doc,
      slot.path,
      {
        content: "",
        ...(defaultType === null
          ? defaultClassification(typeVocabulary)
          : { classified_as: [{ id: defaultType, type: "Type" }] }),
      },
      { base, origin: env.origin },
    );

  return (
    <SlotFieldset
      label={label}
      help={help}
      required={slot.required}
      onAdd={slot.multiple || entries.length === 0 ? add : null}
      addDisabled={env.disabled}
      empty={entries.length === 0}
    >
      {entries.map(([key, entry], index) => (
        <TextNodeEntry
          key={key}
          entry={entry}
          name={t("widgets.entry", { label, number: index + 1 })}
          typeVocabulary={typeVocabulary}
          onRemove={() => removeEntry(env.doc, slot.path, key, { base, origin: env.origin })}
        />
      ))}
    </SlotFieldset>
  );
}
