import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { ClassificationCards } from "../editor/ClassificationCards.tsx";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { AGENT_CLASSES, CREATOR_DESCRIPTION } from "./production.ts";
import { TextNodeList } from "./TextNodeList.tsx";

interface ContributorFieldsProps {
  /** The `production` slot the contributor belongs to (its id prefixes the sub-slot ids). */
  slot: ProfileSlot;
  /** The contributor's part (`null`: the root of the document in the widget environment). */
  base: YMap | null;
  /** The contributor's accessible name, e.g. "Contributor 2". */
  name: string;
  /** The Value Set of the role, or `null` for a concept search. */
  roleSet: string | null;
  /** Where the role's Value Sets are bound ({@link rolePath}). */
  rolePath: string;
  /** The Value Set of the attribution statement's type. */
  statementSet: string | null;
}

function subSlot(slot: ProfileSlot, field: string, fields: Partial<ProfileSlot>): ProfileSlot {
  return {
    id: `${slot.id}_${field}`,
    label: { en: field },
    path: field,
    widget: "entity_ref",
    multiple: true,
    required: false,
    advanced: false,
    ...fields,
  };
}

/**
 * The fields of one contributor (a `part` of a production or creation): its role (the cards of
 * the roles Value Set), the people or groups who carried it out, "after" (`influenced_by`: the
 * artist whose work it follows) and attribution statements (`referred_to_by`, typed Creator
 * Description when added). Every other property of the part stays in the record untouched.
 */
export function ContributorFields({
  slot,
  base,
  name,
  roleSet,
  rolePath,
  statementSet,
}: ContributorFieldsProps) {
  const { t } = useTranslation("editor");
  const label = (field: string) => ({ en: t(`widgets.production.${field}`, { name }) });
  const role = subSlot(slot, "classified_as", {
    id: `${slot.id}_role`,
    label: label("role"),
    ...(roleSet === null
      ? { allowed_classes: ["Type"] }
      : { widget: "classification", value_set: roleSet }),
  });
  const agent = subSlot(slot, "carried_out_by", {
    label: label("agent"),
    allowed_classes: AGENT_CLASSES,
  });
  const after = subSlot(slot, "influenced_by", {
    label: label("influenced_by"),
    help_text: { en: t("widgets.production.influenced_by_help") },
    allowed_classes: AGENT_CLASSES,
  });
  const statement = subSlot(slot, "referred_to_by[LinguisticObject]", {
    id: `${slot.id}_statement`,
    label: label("statement"),
    widget: "statement",
    ...(statementSet === null ? {} : { value_set: statementSet }),
  });
  return (
    <>
      {role.widget === "classification" ? (
        <ClassificationCards slot={role} base={base} bindingPath={rolePath} />
      ) : (
        <EntityRefAutocomplete slot={role} base={base} />
      )}
      <EntityRefAutocomplete slot={agent} base={base} />
      <EntityRefAutocomplete slot={after} base={base} />
      <TextNodeList slot={statement} base={base} defaultType={CREATOR_DESCRIPTION} />
    </>
  );
}
