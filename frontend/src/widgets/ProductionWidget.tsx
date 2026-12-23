import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { addNode } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { AgentContributor } from "./AgentContributor.tsx";
import {
  ATTRIBUTION_QUALIFIERS,
  ATTRIBUTIONS,
  newAttribution,
  partClass,
  removeAttribution,
} from "./assertions.ts";
import { AttributionEntry } from "./AttributionEntry.tsx";
import { ContributorFields } from "./ContributorFields.tsx";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useEntries, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import {
  activityClass,
  addContributor,
  moveContributor,
  PRODUCTION_STATEMENT,
  contributorsOf,
  removeContributor,
  rolePath,
} from "./production.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ENTRY, ROW, REMOVE_BUTTON, SMALL_BUTTON } from "./styles.ts";
import { TextNodeList } from "./TextNodeList.tsx";
import { boundVocabularyIds, findVocabulary } from "./vocab.ts";

/** The record's statement types, if its profile binds none (e.g. a Type's creation). */
const STATEMENT_TYPES = "vocab:statement_types";

/**
 * `production` (issue #236): one `Production` or `Creation` (`produced_by`, `created_by`): its
 * contributors, then the technique, the period (`during`) and statements about the activity
 * (typed Production Statement when added). Each contributor is a `part` with a role, people or
 * groups, "after" and an attribution statement ({@link ContributorFields}); "Add" adds a part
 * with no role, and each contributor can be moved up or down and removed. Agents directly on the
 * activity (the shape the Creator slot wrote before) are listed as contributors and become parts
 * at the first edit of the contributors, in the same undo step (`production.ts`). The date and
 * place of the activity are slots of their own (`produced_by.timespan`,
 * `produced_by.took_place_at`); every other property stays in the record untouched.
 *
 * Uncertain and former attributions (ADR-0067) follow the contributors: the activity's
 * `attributed_by` assignments, each with its qualifier ("Possibly by", "Formerly attributed to"),
 * the people or groups of the part it assigns, who made it and when ({@link AttributionEntry}).
 * "Add uncertain or former attribution" adds one typed Possibly by that assigns a `part`, in one
 * write, as the linked.art Assertion page and LUX write it.
 *
 * The role takes the slot's `value_set`, else the Value Sets bound to {@link rolePath}
 * (`vocab:production_roles`).
 */
export function ProductionWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const { label, help } = useSlotText(slot);
  const path = slot.path;
  // Read through the hooks, which never throw on a document that cannot be projected.
  const parts = useEntries(env.doc, `${path}.part`, base);
  const agentEntries = useEntries(env.doc, `${path}.carried_out_by`, base);
  const { json: agentValues } = useYPath(env.doc, `${path}.carried_out_by`, { base });
  const contributors = useMemo(
    () => contributorsOf(parts, agentEntries, agentValues),
    [parts, agentEntries, agentValues],
  );
  const roles = rolePath(path);
  const roleSet =
    slot.value_set ?? boundVocabularyIds(env.bundle, env.recordClass, roles)[0] ?? null;
  const statementSet =
    boundVocabularyIds(
      env.bundle,
      env.recordClass,
      "referred_to_by[LinguisticObject].classified_as",
    )[0] ?? STATEMENT_TYPES;
  const options = { base, origin: env.origin };
  const sub = (field: string, key: string, fields: Partial<ProfileSlot>): ProfileSlot => ({
    id: `${slot.id}_${key}`,
    label: { en: t(`widgets.production.${key}`, { name: label }) },
    path: `${path}.${field}`,
    widget: "entity_ref",
    multiple: true,
    required: false,
    advanced: false,
    ...fields,
  });
  const technique = sub("technique", "technique", { allowed_classes: ["Type"] });
  const period = sub("during", "during", { allowed_classes: ["Period"] });
  const statement = sub("referred_to_by[LinguisticObject]", "statement_activity", {
    widget: "statement",
    value_set: statementSet,
  });
  const contributorsLabel = t("widgets.production.contributors", { name: label });
  const attributionsPath = `${path}.${ATTRIBUTIONS}`;
  const attributions = useEntries(env.doc, attributionsPath, base);
  const qualifiers = findVocabulary(env.bundle, ATTRIBUTION_QUALIFIERS);
  const assignedClass = partClass(activityClass(path));

  return (
    <SlotFieldset label={label} help={help} required={slot.required}>
      <SlotFieldset
        label={contributorsLabel}
        help={t("widgets.production.contributors_help")}
        required={false}
        onAdd={() => addContributor(env.doc, path, options)}
        addDisabled={env.disabled}
        empty={contributors.length === 0}
      >
        {contributors.map((contributor, index) => {
          const name = t("widgets.production.contributor", { number: index + 1 });
          const fields = (
            <ContributorFields
              slot={slot}
              base={contributor.kind === "part" ? contributor.entry : null}
              name={name}
              roleSet={roleSet}
              rolePath={roles}
              statementSet={statementSet}
            />
          );
          return (
            <div
              key={
                contributor.kind === "part" ? contributor.key : `agent ${String(contributor.key)}`
              }
              className={ENTRY}
              data-testid="contributor"
            >
              {contributor.kind === "part" ? (
                fields
              ) : (
                <AgentContributor
                  path={path}
                  base={base}
                  agentKey={contributor.key}
                  reference={contributor.reference}
                >
                  {fields}
                </AgentContributor>
              )}
              <div className={ROW}>
                <button
                  type="button"
                  className={SMALL_BUTTON}
                  disabled={env.disabled || index === 0}
                  onClick={() => moveContributor(env.doc, path, index, -1, options)}
                >
                  {t("widgets.production.move_up", { name })}
                </button>
                <button
                  type="button"
                  className={SMALL_BUTTON}
                  disabled={env.disabled || index === contributors.length - 1}
                  onClick={() => moveContributor(env.doc, path, index, 1, options)}
                >
                  {t("widgets.production.move_down", { name })}
                </button>
                <button
                  type="button"
                  className={REMOVE_BUTTON}
                  disabled={env.disabled}
                  onClick={() => removeContributor(env.doc, path, index, options)}
                >
                  {t("widgets.remove", { name })}
                </button>
              </div>
            </div>
          );
        })}
      </SlotFieldset>
      <SlotFieldset
        label={t("widgets.attribution.list", { name: label })}
        help={t("widgets.attribution.list_help")}
        required={false}
        onAdd={() => addNode(env.doc, attributionsPath, newAttribution(), options)}
        addLabel={t("widgets.attribution.add")}
        addDisabled={env.disabled}
        empty={attributions.length === 0}
      >
        {attributions.map(([key, entry], index) => (
          <AttributionEntry
            key={key}
            slot={slot}
            entry={entry}
            name={t("widgets.attribution.entry", { number: index + 1 })}
            activityClass={assignedClass}
            qualifiers={qualifiers}
            statementSet={statementSet}
            onRemove={() => removeAttribution(env.doc, path, key, options)}
          />
        ))}
      </SlotFieldset>
      <EntityRefAutocomplete slot={technique} base={base} />
      <EntityRefAutocomplete slot={period} base={base} />
      <TextNodeList slot={statement} base={base} defaultType={PRODUCTION_STATEMENT} />
    </SlotFieldset>
  );
}
