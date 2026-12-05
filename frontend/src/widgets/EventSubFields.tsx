import type { ProfileSlot } from "../api/hooks/editing.ts";
import { parsePath } from "../crdt/pathSyntax.ts";
import type { YMap } from "../crdt/paths.ts";
import { ClassificationCards } from "../editor/ClassificationCards.tsx";
import { EdtfWidget } from "./EdtfWidget.tsx";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { NameField } from "./NameField.tsx";
import { TextWidget } from "./TextWidget.tsx";

interface EventSubFieldsProps {
  /** The sub-slots of the node (`eventSubSlots`). */
  slots: ProfileSlot[];
  /** The node's map, or the base its sub-slot paths start from. */
  base: YMap | null;
  /** The path of the nodes' `classified_as` from the record root, where its Value Sets are bound. */
  typePath: string;
}

/** Whether a sub-slot path addresses names (`…identified_by[Name]`). */
function isNamePath(path: string): boolean {
  const last = parsePath(path).at(-1);
  return last?.key === "identified_by" && last.typeFilter === "Name";
}

/**
 * The sub-widgets of one event node (or another embedded node the `event` and `publication`
 * widgets edit): a `classification` sub-slot is the cards of its Value Sets, routed on
 * `typePath`; a `text` sub-slot on `identified_by[Name]` is the node's first name
 * ({@link NameField}, a right's display name); the others are date, text and reference fields.
 */
export function EventSubFields({ slots, base, typePath }: EventSubFieldsProps) {
  return slots.map((sub) => {
    if (sub.widget === "classification") {
      return <ClassificationCards key={sub.id} slot={sub} base={base} bindingPath={typePath} />;
    }
    if (sub.widget === "edtf") {
      return <EdtfWidget key={sub.id} slot={sub} base={base} />;
    }
    if (sub.widget === "text" && isNamePath(sub.path)) {
      return <NameField key={sub.id} label={sub.label.en ?? ""} base={base} namesPath={sub.path} />;
    }
    if (sub.widget === "text") {
      return <TextWidget key={sub.id} slot={sub} base={base} />;
    }
    return <EntityRefAutocomplete key={sub.id} slot={sub} base={base} />;
  });
}
