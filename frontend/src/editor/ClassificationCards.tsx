import { Fragment, useContext, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import { addReference } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { useEntityLabels, useRememberMembership } from "../vocab/useEntityLabels.ts";
import { type BundleVocabulary, vocabIndex } from "../vocab/useVocabBundle.ts";
import { bindingGroup, partitionClassifications } from "../widgets/classifications.ts";
import { referencesAt, removeReference } from "../widgets/edits.ts";
import {
  useLanguage,
  useSlotText,
  useWidgetEnv,
  type WidgetProps,
} from "../widgets/environment.ts";
import { bundleTerm, type PickerTerm, type PickerValue } from "../widgets/pickerTerms.ts";
import { SlotFieldset } from "../widgets/SlotFieldset.tsx";
import { ValueChips } from "../widgets/ValueChips.tsx";
import { ValueSetPicker } from "../widgets/ValueSetPicker.tsx";
import { useReferenceNames } from "../widgets/useReferenceNames.ts";
import { localized, type Reference, termLabel, termScopeNote } from "../widgets/vocab.ts";
import { MoreFields } from "./MoreFields.tsx";
import { inOrder, routeReference, SlotListContext, useCardOrder } from "./valuesFirst.ts";

/** A value at the path with its entry key (`null` for a single value). */
type KeyedReference = Reference & { key: string | null };

/** The key of the "Other classifications" card among the cards' Value Set ids. */
const OTHER = "other";

/** Props of {@link ClassificationCards}. */
export interface ClassificationCardsProps extends WidgetProps {
  /**
   * The path from the record root that bindings and routing use when the slot path is relative
   * to a node (`base`): an event's type passes `<event slot path>.classified_as`. Default: the
   * slot path.
   */
  bindingPath?: string;
}

/** The class a new reference of `vocabulary` gets: the rule's one class, else `Type`. */
function referenceClass(vocabulary: BundleVocabulary): string {
  const classes = vocabulary.rule?.classes ?? [];
  return classes.length === 1 && classes[0] !== undefined ? classes[0] : "Type";
}

/**
 * The `classification` widget (Phase 2 Step 2.3): the values at the slot's path in the live
 * draft (the `useRecordDoc` session's document, `WidgetEnv.doc`), split by card with
 * `routeClassification` over their hydrated `entity_labels` facts (`useEntityLabels`) and the
 * metatypes the draft states inline on them.
 *
 * Each `classification` slot renders the card of its own Value Set: a {@link ValueSetPicker}
 * with the values routed to it. The path's owner slot (`classificationGroups`) also renders a
 * card for each Value Set the bundle binds to the path without a slot, and an **Other
 * Classifications** card with the values no card takes (decision C5): removable chips, never
 * dropped on save. A value whose facts are still being fetched waits rather than flashing under
 * Other Classifications.
 *
 * Cards with a value come before empty ones, as they were when the record was opened
 * (`valuesFirst.ts`, issue #361); in a section, `SlotListContext` may name another slot of the
 * path to show the owner's extra cards.
 *
 * The type of a node inside another widget (an event's `classified_as`, issue #213) has no
 * profile slot of its own: given a `bindingPath`, the cards are the slot's Value Set and then
 * every other Value Set bound to `(class, bindingPath)` (`bindingGroup`).
 */
export function ClassificationCards({ slot, base, bindingPath }: ClassificationCardsProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const language = useLanguage();
  const languages = useLanguageOrder();
  const { label, help } = useSlotText(slot);
  const { json } = useYPath(env.doc, slot.path, { base });
  // `json` changes whenever the values do.
  const values = useMemo<KeyedReference[]>(
    () =>
      json.length === 0
        ? []
        : referencesAt(env.doc, slot.path, base).map(({ key, reference }) => ({
            ...reference,
            key,
          })),
    [env.doc, slot.path, base, json],
  );
  const index = useMemo(() => vocabIndex(env.bundle), [env.bundle]);
  const labels = useEntityLabels(useMemo(() => values.map((value) => value.id), [values]));
  const remember = useRememberMembership();
  const vocabulary = index.getVocabulary(slot.value_set);
  const routePath = bindingPath ?? slot.path;
  const group =
    env.classificationGroups.get(routePath) ??
    bindingGroup(env.bundle, env.recordClass, routePath, slot);
  const cards = group.vocabularies;
  const { hosts } = useContext(SlotListContext);
  const owner = (hosts.get(routePath) ?? group.ownerSlotId) === slot.id;

  const partition = partitionClassifications(
    values,
    cards.map((card) => card.id),
    (value) => routeReference(env, labels, routePath, group, value),
    (value) => labels.isError || labels.known.has(value.id),
  );

  const nameOf = useReferenceNames(values, labels);
  const pickerValue = (value: KeyedReference, card: BundleVocabulary | null): PickerValue => {
    const term = card === null ? null : bundleTerm(card, value.id);
    const { name, status } = nameOf(value);
    return {
      key: value.key,
      id: value.id,
      name: term !== null && value.label === null ? termLabel(term, languages) : name,
      scopeNote: termScopeNote(term, languages),
      deprecated: term?.deprecated ?? false,
      embedded: status === "embedded",
      note: status === "named" || status === "unsettled" ? null : t(`widgets.reference.${status}`),
    };
  };
  const add = (card: BundleVocabulary, term: PickerTerm) => {
    remember(term.uri, card.id);
    addReference(env.doc, slot.path, term.uri, {
      base,
      origin: env.origin,
      type: referenceClass(card),
    });
  };
  const remove = (removed: PickerValue[]) => {
    env.doc.transact(() => {
      for (const value of removed) {
        removeReference(env.doc, slot.path, value.key, { base, origin: env.origin });
      }
    }, env.origin);
  };
  const card = (
    vocabulary: BundleVocabulary,
    cardLabel: string,
    cardHelp: string,
    required: boolean,
  ) => (
    <SlotFieldset key={vocabulary.id} label={cardLabel} help={cardHelp} required={required}>
      <ValueSetPicker
        label={cardLabel}
        vocabulary={vocabulary}
        values={(partition.claimed.get(vocabulary.id) ?? []).map((value) =>
          pickerValue(value, vocabulary),
        )}
        path={slot.path}
        held={values}
        disabled={env.disabled}
        onAdd={(term) => add(vocabulary, term)}
        onRemove={remove}
      />
    </SlotFieldset>
  );
  const otherLabel = t("widgets.classification.other");

  const holds = (id: string) => (partition.claimed.get(id) ?? []).length > 0;
  const shown = [
    ...(vocabulary === null
      ? []
      : [
          {
            key: vocabulary.id,
            filled: holds(vocabulary.id),
            element: card(vocabulary, label, help, slot.required),
          },
        ]),
    ...(owner
      ? group.unslotted.map((extra) => ({
          key: extra.id,
          filled: holds(extra.id),
          element: card(
            extra,
            localized(extra.label, language),
            localized(extra.scope_note ?? null, language),
            false,
          ),
        }))
      : []),
    ...(owner
      ? [
          {
            key: OTHER,
            filled: partition.other.length > 0,
            hiddenWhenEmpty: true,
            element:
              partition.other.length === 0 ? null : (
                <SlotFieldset
                  label={otherLabel}
                  help={t("widgets.classification.other_help")}
                  required={false}
                >
                  <ValueChips
                    label={otherLabel}
                    values={partition.other.map((value) => pickerValue(value, null))}
                    disabled={env.disabled}
                    onRemove={(value) => remove([value])}
                  />
                </SlotFieldset>
              ),
          },
        ]
      : []),
  ];
  const order = useCardOrder(shown, partition.pending.length > 0);

  const drawn = inOrder(shown, order.keys, ({ key }) => key).filter(
    ({ element }) => element !== null,
  );

  // Inside an entry more fields of the entry follow the cards, so a divider would mislead.
  return drawn.map(({ key, element }, position) => (
    <Fragment key={key}>
      {base === null && position > 0 && key === order.divideBefore && <MoreFields />}
      {element}
    </Fragment>
  ));
}
