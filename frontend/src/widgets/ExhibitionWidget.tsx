import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { type ProfileSlot, useCreateRecordWith } from "../api/hooks/editing.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { addReference } from "../crdt/paths.ts";
import { recordMap } from "../crdt/project.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useWidgetEnv, useSlotText, type WidgetProps } from "./environment.ts";
import {
  CONCEPT_PATH,
  conceptFor,
  EXHIBITION,
  hasExhibitionType,
  hasTravellingType,
  OBJECTS_PATH,
  objectSetFor,
  TRAVELLING_EXHIBITION,
} from "./exhibition.ts";
import { ExhibitionRecordLinks } from "./ExhibitionRecordLinks.tsx";
import { ExhibitionVenues } from "./ExhibitionVenues.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { ERROR, HELP, SMALL_BUTTON } from "./styles.ts";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import { readReference } from "./vocab.ts";

/** A reference sub-slot of the widget (the concept, the objects). */
function subSlot(
  id: string,
  path: string,
  allowed: string,
  label: string,
  help: string,
): ProfileSlot {
  return {
    id,
    label: { en: label },
    help_text: { en: help },
    path,
    widget: "entity_ref",
    allowed_classes: [allowed],
    multiple: true,
    required: false,
    advanced: false,
  };
}

/** The text of a name's `content` (a `Y.Text` is read as its JSON, a string). */
function firstText(values: readonly unknown[]): string {
  const first = values.find((value) => typeof value === "string" && value.trim() !== "");
  return typeof first === "string" ? first.trim() : "";
}

/**
 * `exhibition` (issue #208): an exhibition as the linked.art Exhibitions page models it
 * (`exhibition.ts`). On an activity typed Exhibition (or Exhibition at Several Venues) it edits:
 *
 * - **Exhibition concept**: the abstract works (`PropositionalObject`) the activity is
 *   `influenced_by`, as references; "Create exhibition concept" creates one (named like the
 *   exhibition, typed Exhibition, aat:300417531) and refers to it;
 * - **Objects exhibited**: the sets the activity `used_specific_object`, as references; "Create
 *   set of exhibited objects" creates one (typed Exhibition Collection) and refers to it. Each
 *   local set links to its own editor and to its members in the Grid; an object joins the set
 *   through its own `member_of`, never from here;
 * - **Venues** of an exhibition at several venues ({@link ExhibitionVenues}).
 *
 * Creating a record uses `POST /api/records` with a template; the reference to it is then one
 * write with the editor's local origin, so one undo step (undoing it leaves the new record
 * unreferenced, as a draft). On any other activity the widget offers "Make this an exhibition",
 * which adds the type in one write.
 *
 * The slot's path (`used_specific_object[Set]`) is the objects'; the concept's path is
 * `influenced_by[PropositionalObject]`. Both properties also have their general reference slot
 * behind "Add details", which shows every reference, of any class.
 */
export function ExhibitionWidget({ slot }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const errorMessage = useErrorMessage();
  const { label, help } = useSlotText(slot);
  const { json: types } = useYPath(env.doc, "classified_as", { base: null });
  const { json: names } = useYPath(env.doc, "identified_by[Name].content", { base: null });
  const { json: concepts } = useYPath(env.doc, CONCEPT_PATH, { base: null });
  const { json: sets } = useYPath(env.doc, OBJECTS_PATH, { base: null });
  const createConcept = useCreateRecordWith();
  const createObjects = useCreateRecordWith();
  // Also by a local record of the concept: the buttons would add the same type again.
  const given = useAlreadyGiven(
    "classified_as",
    types.map(readReference).filter((type) => type !== null),
    [EXHIBITION, TRAVELLING_EXHIBITION],
  );
  const travelling = hasTravellingType(types) || given.find(TRAVELLING_EXHIBITION) !== null;
  const exhibition = hasExhibitionType(types) || travelling || given.find(EXHIBITION) !== null;
  const title = firstText(names);
  const recordUri = String(recordMap(env.doc).get("id") ?? "");

  const conceptSlot = useMemo(
    () =>
      subSlot(
        `${slot.id}-concept`,
        CONCEPT_PATH,
        "PropositionalObject",
        t("widgets.exhibition.concept"),
        t("widgets.exhibition.concept_help"),
      ),
    [slot.id, t],
  );
  const objectsSlot = useMemo(
    () =>
      subSlot(
        `${slot.id}-objects`,
        OBJECTS_PATH,
        "Set",
        t("widgets.exhibition.objects"),
        t("widgets.exhibition.objects_help"),
      ),
    [slot.id, t],
  );

  const addType = (uri: string) =>
    addReference(env.doc, "classified_as", uri, { origin: env.origin, type: "Type" });

  /** Create a record from `template` and refer to it at `path`, in one write. */
  const create = (
    mutation: ReturnType<typeof useCreateRecordWith>,
    type: string,
    template: Record<string, unknown>,
    path: string,
  ) => {
    mutation.mutate(
      { type, template },
      {
        onSuccess: (created) =>
          addReference(env.doc, path, created.uri, {
            origin: env.origin,
            type,
            label: title === "" ? null : title,
          }),
      },
    );
  };

  if (!exhibition) {
    return (
      <SlotFieldset label={label} help={help} required={slot.required}>
        <div className="flex flex-col items-start gap-2">
          <p className={HELP}>{t("widgets.exhibition.not_exhibition")}</p>
          <button
            type="button"
            className={SMALL_BUTTON}
            disabled={env.disabled}
            onClick={() => addType(EXHIBITION)}
          >
            {t("widgets.exhibition.make_exhibition")}
          </button>
        </div>
      </SlotFieldset>
    );
  }

  const creating = createConcept.isPending || createObjects.isPending;
  const failure = createConcept.error ?? createObjects.error;
  return (
    <SlotFieldset label={label} help={help} required={slot.required}>
      <div className="flex flex-col gap-2" data-testid="exhibition-concept">
        <EntityRefAutocomplete slot={conceptSlot} base={null} />
        <ExhibitionRecordLinks path={CONCEPT_PATH} recordUri={recordUri} grid={false} />
        {concepts.length === 0 && (
          <div>
            <button
              type="button"
              className={SMALL_BUTTON}
              disabled={env.disabled || creating || recordUri === ""}
              onClick={() =>
                create(createConcept, "PropositionalObject", conceptFor(title), CONCEPT_PATH)
              }
            >
              {t("widgets.exhibition.create_concept")}
            </button>
          </div>
        )}
      </div>
      <div className="flex flex-col gap-2" data-testid="exhibition-objects">
        <EntityRefAutocomplete slot={objectsSlot} base={null} />
        <ExhibitionRecordLinks path={OBJECTS_PATH} recordUri={recordUri} grid />
        {sets.length === 0 && (
          <div>
            <button
              type="button"
              className={SMALL_BUTTON}
              disabled={env.disabled || creating || recordUri === ""}
              onClick={() => create(createObjects, "Set", objectSetFor(title), OBJECTS_PATH)}
            >
              {t("widgets.exhibition.create_objects")}
            </button>
          </div>
        )}
      </div>
      {failure !== null && (
        <p className={ERROR} role="alert">
          {errorMessage(failure) ?? t("widgets.exhibition.create_failed")}
        </p>
      )}
      {travelling ? (
        <ExhibitionVenues recordUri={recordUri} title={title} />
      ) : (
        <div className="flex flex-col items-start gap-2">
          <p className={HELP}>{t("widgets.exhibition.not_travelling")}</p>
          <button
            type="button"
            className={SMALL_BUTTON}
            disabled={env.disabled}
            onClick={() => addType(TRAVELLING_EXHIBITION)}
          >
            {t("widgets.exhibition.make_travelling")}
          </button>
        </div>
      )}
    </SlotFieldset>
  );
}
