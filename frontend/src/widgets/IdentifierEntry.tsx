import { useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import type { BundleVocabulary, ProfileSlot } from "../api/hooks/editing.ts";
import { setScalar, type YMap } from "../crdt/paths.ts";
import { useDropZone, zoneClass } from "../editor/dropContext.ts";
import { AssignerField } from "./AssignerField.tsx";
import { useValue, useWidgetEnv } from "./environment.ts";
import { ENTRY, FIELD, INPUT, LABEL, ROW, REMOVE_BUTTON } from "./styles.ts";
import { TermSelect } from "./TermSelect.tsx";
import { useBoundText } from "./useBoundText.ts";
import { TYPE_FIELD } from "./vocab.ts";

interface IdentifierEntryProps {
  /** The `identifier` slot. */
  slot: ProfileSlot;
  entry: YMap;
  /** The entry's accessible name, e.g. "Identifiers 1". */
  name: string;
  typeVocabulary: BundleVocabulary | null;
  /** Show "Assigned by" (identifiers of the entity, not contact points). */
  assigner: boolean;
  /**
   * The key of the identifier's "Assigned by" as a drop target of the Entity Workbench
   * (`dropTargets.ts`), or `null` when it is not one.
   */
  dropKey?: string | null;
  onRemove: () => void;
}

/**
 * One `Identifier`: its `content`, its type and who assigned it ({@link AssignerField}). With a
 * `dropKey`, a Person or Group dragged from the Entity Workbench can be dropped on it as who
 * assigned it.
 */
export function IdentifierEntry({
  slot,
  entry,
  name,
  typeVocabulary,
  assigner,
  dropKey = null,
  onRemove,
}: IdentifierEntryProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const id = useId();
  const content = useValue(env.doc, "content", entry);
  const text = typeof content === "string" ? content : "";
  const field = useRef<HTMLInputElement>(null);
  useBoundText(field, text);
  const zone = useDropZone(assigner ? dropKey : null);
  const target = zone.dragging && zone.valid;
  return (
    <div
      ref={zone.setNodeRef}
      className={`${ENTRY} ${zoneClass(target, true, zone.isOver)}`}
      data-drop-valid={target ? "true" : undefined}
      onDragOver={zone.handlers.onDragOver}
      onDrop={zone.handlers.onDrop}
    >
      <div className={ROW}>
        <div className={FIELD}>
          <label htmlFor={id} className={LABEL}>
            {name}
          </label>
          <input
            id={id}
            type="text"
            ref={field}
            className={INPUT}
            defaultValue={text}
            disabled={env.disabled}
            onChange={(event) =>
              setScalar(env.doc, "content", event.target.value, {
                base: entry,
                origin: env.origin,
              })
            }
          />
        </div>
        <TermSelect
          label={t("widgets.text.type", { name })}
          vocabulary={typeVocabulary}
          base={entry}
          {...TYPE_FIELD}
        />
        <button type="button" className={REMOVE_BUTTON} disabled={env.disabled} onClick={onRemove}>
          {t("widgets.remove", { name })}
        </button>
      </div>
      {assigner && <AssignerField slot={slot} entry={entry} name={name} />}
    </div>
  );
}
