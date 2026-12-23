import { useState } from "react";
import { useTranslation } from "react-i18next";

import { addNode, removeEntry, type YMap } from "../crdt/paths.ts";
import { parsePath } from "../crdt/pathSyntax.ts";
import { DigitalObjectFields } from "./DigitalObjectFields.tsx";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { IiifPreview } from "./IiifPreview.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ENTRY, REMOVE_BUTTON } from "./styles.ts";
import { subFieldVocabulary } from "./vocab.ts";

/** The React key of the one digital object of a node, whether or not it exists yet. */
const ONLY = "only";

/** The property that links a `VisualItem` to its digital objects (images). */
const IMAGE_CARRIER = "digitally_shown_by";

/** The property that links a `VisualItem` (else a `LinguisticObject`) to its digital objects. */
function carrierProperty(embedClass: string): string {
  return embedClass === "VisualItem" ? IMAGE_CARRIER : "digitally_carried_by";
}

interface EmbedProps {
  slot: WidgetProps["slot"];
  entry: YMap;
  carrier: string;
  name: string;
  typeVocabulary: ReturnType<typeof subFieldVocabulary>;
  focusOnMount: boolean;
  /** The slot's property (`representation`, `subject_of`). */
  own: string | null;
}

/** The digital objects of one embedded `VisualItem` or `LinguisticObject`. */
function EmbedObjects({
  slot,
  entry,
  carrier,
  name,
  typeVocabulary,
  focusOnMount,
  own,
}: EmbedProps) {
  const env = useWidgetEnv();
  const objects = useEntries(env.doc, `${carrier}[DigitalObject]`, entry);
  if (objects.length > 1) {
    return objects.map(([key, object], index) => (
      <DigitalObjectFields
        key={key}
        slot={slot}
        base={object}
        prefix=""
        name={`${name}.${String(index + 1)}`}
        typeVocabulary={typeVocabulary}
        focusOnMount={focusOnMount && index === 0}
        own={own}
        image={carrier === IMAGE_CARRIER}
      />
    ));
  }
  const only = objects[0];
  return (
    <DigitalObjectFields
      key={ONLY}
      slot={slot}
      base={only === undefined ? entry : only[1]}
      prefix={only === undefined ? `${carrier}[DigitalObject].` : ""}
      name={name}
      typeVocabulary={typeVocabulary}
      focusOnMount={focusOnMount}
      own={own}
      image={carrier === IMAGE_CARRIER}
    />
  );
}

/**
 * `digital_object`: images and web pages by URL (spec §6.2). The slot path addresses embedded
 * `VisualItem` nodes (`representation[VisualItem]`) or `LinguisticObject` nodes
 * (`subject_of[LinguisticObject]`); each holds a `DigitalObject` under `digitally_shown_by` or
 * `digitally_carried_by`, whose web address, title, media type, type and standard are edited
 * ({@link DigitalObjectFields}). "Add" creates the node with an empty digital object and moves
 * the focus to its web address. A node with several digital objects shows each; every other
 * property stays in the record untouched. The digital object's type takes the Value Set bound to
 * `<slot path>.<carrier>[DigitalObject].classified_as` (or the slot's `value_set`), else a
 * concept search. An entry whose digital object is a IIIF Manifest or image service can be shown
 * in the IIIF viewer (`IiifPreview`, Step 2.12), and a link dropped on the slot is looked up and
 * added (`useUrlDrop`). The standard (`conforms_to`) is picked from `vocab:digital_standards` or
 * entered as a web address, an image has its IIIF image service, and a IIIF address typed into a
 * web address completes the digital object (issue #206, `digitalStandards.ts`).
 */
export function DigitalObjectWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const entries = useEntries(env.doc, slot.path, base);
  const [added, setAdded] = useState<string | null>(null);
  const last = parsePath(slot.path).at(-1);
  const embedClass = last?.typeFilter ?? "LinguisticObject";
  const carrier = carrierProperty(embedClass);
  const typeVocabulary = subFieldVocabulary(
    env.bundle,
    env.recordClass,
    `${slot.path}.${carrier}[DigitalObject]`,
    "classified_as",
    slot.value_set,
  );
  const add = () =>
    setAdded(
      addNode(
        env.doc,
        slot.path,
        { type: embedClass, [carrier]: [{ type: "DigitalObject" }] },
        { base, origin: env.origin },
      ),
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
      {entries.map(([key, entry], index) => {
        const name = t("widgets.entry", { label, number: index + 1 });
        return (
          <div key={key} className={ENTRY} role="group" aria-label={name}>
            <EmbedObjects
              slot={slot}
              entry={entry}
              carrier={carrier}
              name={name}
              typeVocabulary={typeVocabulary}
              focusOnMount={key === added}
              own={last?.key ?? null}
            />
            <IiifPreview base={entry} carrier={carrier} name={name} />
            <div>
              <button
                type="button"
                className={REMOVE_BUTTON}
                disabled={env.disabled}
                onClick={() => removeEntry(env.doc, slot.path, key, { base, origin: env.origin })}
              >
                {t("widgets.remove", { name })}
              </button>
            </div>
          </div>
        );
      })}
    </SlotFieldset>
  );
}
