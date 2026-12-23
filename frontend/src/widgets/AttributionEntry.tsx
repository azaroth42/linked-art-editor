import { useTranslation } from "react-i18next";

import type { BundleVocabulary, ProfileSlot } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { AssignedPropertySelect } from "./AssignedPropertySelect.tsx";
import { AssignedValueField } from "./AssignedValueField.tsx";
import { attributionKind, pruneAssigned } from "./assertions.ts";
import { EdtfWidget } from "./EdtfWidget.tsx";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useValue, useWidgetEnv } from "./environment.ts";
import { ASSIGNABLE_CLASSES } from "./events.ts";
import { AGENT_CLASSES, CREATOR_DESCRIPTION } from "./production.ts";
import { ENTRY, REMOVE_BUTTON } from "./styles.ts";
import { TermSelect } from "./TermSelect.tsx";
import { TextNodeList } from "./TextNodeList.tsx";

/** The qualifier is the assignment's type, a `Type` reference. */
const QUALIFIER = "classified_as";
const TYPE = "Type";

interface AttributionEntryProps {
  /** The `production` slot (its id prefixes the sub-slot ids). */
  slot: ProfileSlot;
  /** The `AttributeAssignment`. */
  entry: YMap;
  /** Its accessible name, e.g. "Attribution 1". */
  name: string;
  /** The class of the activity, and of the part an attribution assigns. */
  activityClass: string;
  /** `vocab:attribution_qualifiers`, if the bundle has it. */
  qualifiers: BundleVocabulary | null;
  /** The Value Set of the attribution statement's type. */
  statementSet: string | null;
  onRemove: () => void;
}

/**
 * One uncertain or former attribution of a production or creation (ADR-0067): an
 * `AttributeAssignment` on the activity, as the linked.art Assertion page ("Uncertain or Former
 * Assignments") and LUX write "possibly by" and "formerly attributed to". Its qualifier (the
 * assignment's type, from `vocab:attribution_qualifiers`), the people or groups it names, who made
 * the attribution and when, and statements about it (typed Creator Description when added, as
 * LUX types them).
 *
 * The people or groups are those of the `part` it assigns (`assigned[<class>].carried_out_by`,
 * created by the first pick, removed with its last agent when it holds nothing else), or, when
 * the assignment assigns `carried_out_by`, its `assigned` references themselves. An assignment of
 * any other property shows the property and the value instead. Everything else it has is kept.
 */
export function AttributionEntry({
  slot,
  entry,
  name,
  activityClass,
  qualifiers,
  statementSet,
  onRemove,
}: AttributionEntryProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const property = useValue(env.doc, "assigned_property", entry);
  const kind = attributionKind(property);
  const sub = (key: string, path: string, fields: Partial<ProfileSlot> = {}): ProfileSlot => ({
    id: `${slot.id}_attribution_${key}`,
    label: { en: t(`widgets.attribution.${key}`, { name }) },
    path,
    widget: "entity_ref",
    multiple: true,
    required: false,
    advanced: false,
    ...fields,
  });
  const partAgents = sub("agent", `assigned[${activityClass}].carried_out_by`, {
    allowed_classes: AGENT_CLASSES,
  });
  const assignedAgents = sub("agent", "assigned", { allowed_classes: AGENT_CLASSES });
  const otherProperty = sub("property", "assigned_property", { widget: "text", multiple: false });
  const otherValue = sub("assigned", "assigned", { allowed_classes: [...ASSIGNABLE_CLASSES] });
  const attributedBy = sub("carried_out_by", "carried_out_by", {
    allowed_classes: AGENT_CLASSES,
    help_text: { en: t("widgets.attribution.carried_out_by_help") },
  });
  const date = sub("timespan", "timespan", { widget: "edtf", multiple: false });
  const statement = sub("statement", "referred_to_by[LinguisticObject]", {
    widget: "statement",
    ...(statementSet === null ? {} : { value_set: statementSet }),
  });

  return (
    <div className={ENTRY} data-testid="attribution">
      <TermSelect
        label={t("widgets.attribution.qualifier", { name })}
        vocabulary={qualifiers}
        base={entry}
        property={QUALIFIER}
        referenceType={TYPE}
        claim={() => true}
      />
      {kind === "part" && (
        <EntityRefAutocomplete
          slot={partAgents}
          base={entry}
          afterRemove={() => pruneAssigned(env.doc, entry, activityClass, { origin: env.origin })}
        />
      )}
      {kind === "agents" && <EntityRefAutocomplete slot={assignedAgents} base={entry} />}
      {kind === "other" && (
        <>
          <AssignedPropertySelect slot={otherProperty} base={entry} subjectClass={activityClass} />
          <AssignedValueField
            slot={otherValue}
            base={entry}
            subjectClass={activityClass}
            name={name}
          />
        </>
      )}
      <EntityRefAutocomplete slot={attributedBy} base={entry} />
      <EdtfWidget slot={date} base={entry} />
      <TextNodeList slot={statement} base={entry} defaultType={CREATOR_DESCRIPTION} />
      <div>
        <button type="button" className={REMOVE_BUTTON} disabled={env.disabled} onClick={onRemove}>
          {t("widgets.remove", { name })}
        </button>
      </div>
    </div>
  );
}
