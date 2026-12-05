import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { BundleVocabulary, ProfileSlot } from "../api/hooks/editing.ts";
import { useIntrospect } from "../api/hooks/introspect.ts";
import { removeValue, setScalar, type YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { useEditorDrop } from "../editor/dropContext.ts";
import {
  ACCESS_POINT_TYPE,
  afterServiceWrite,
  completeFromLookup,
  DIGITAL_STANDARDS,
  digitalObjectAt,
  hasStandardOrService,
  SERVICE,
  serviceAddress,
} from "./digitalStandards.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useWidgetEnv } from "./environment.ts";
import { NameField } from "./NameField.tsx";
import { StandardField } from "./StandardField.tsx";
import { FIELD, HELP, INPUT, LABEL, ROW } from "./styles.ts";
import { TermSelect } from "./TermSelect.tsx";
import { UrlReferenceField } from "./UrlReferenceField.tsx";
import { findVocabulary, TYPE_FIELD } from "./vocab.ts";

interface DigitalObjectFieldsProps {
  /** The slot of the `digital_object` widget (ids of the sub-slots derive from it). */
  slot: ProfileSlot;
  /** The `DigitalObject` node, or the node that will hold it (with `prefix`). */
  base: YMap;
  /** `""`, or e.g. `digitally_shown_by[DigitalObject].` while the digital object is missing. */
  prefix: string;
  /** The accessible name of the entry, e.g. "Images 1". */
  name: string;
  /** The Value Set bound to the digital object's type, if any. */
  typeVocabulary: BundleVocabulary | null;
  /** Focus the web address (a newly added entry). */
  focusOnMount: boolean;
  /** The slot's property (`representation`, `subject_of`): the lookup fragment to prefer. */
  own: string | null;
  /** An image (`digitally_shown_by`): the address of its IIIF image service is edited too. */
  image: boolean;
}

/**
 * One `DigitalObject`: its web address (`access_point`), title (`identified_by[Name]`, the
 * first name), media type (`format`), type (`classified_as`: the bound Value Set's select, else
 * a concept search), the standard it conforms to (`conforms_to`: {@link StandardField}, issue
 * #206) and, for an image, the address of its IIIF image service (`digitally_available_via`, a
 * `DigitalService` that conforms to the IIIF Image API). Paths are `prefix` + key from `base`, so
 * a missing digital object is created on the first write.
 *
 * In the editor (inside its drop context), a new web address of a digital object that has no
 * standard and no service is looked up (`POST /api/introspect`, Step 2.12): a IIIF manifest or
 * image service completes the digital object as a drop of the same link writes it
 * (`completeFromLookup`), as an undoable edit of its own, and is announced.
 */
export function DigitalObjectFields({
  slot,
  base,
  prefix,
  name,
  typeVocabulary,
  focusOnMount,
  own,
  image,
}: DigitalObjectFieldsProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const drop = useEditorDrop();
  const introspect = useIntrospect();
  const formatId = useId();
  const formatHelpId = useId();

  const formatPath = `${prefix}format`;
  const { json: formats } = useYPath(env.doc, formatPath, { base });
  const format = typeof formats[0] === "string" ? formats[0] : "";
  const writeFormat = (text: string) => {
    if (text === "") {
      removeValue(env.doc, formatPath, { base, origin: env.origin });
    } else {
      setScalar(env.doc, formatPath, text, { base, origin: env.origin });
    }
  };

  const object = () => digitalObjectAt(env.doc, base, prefix);
  const lookUp = (url: string) => {
    const found = object();
    if (drop === null || drop.disabled || found === null) {
      return;
    }
    if (hasStandardOrService(env.doc, found)) {
      return;
    }
    introspect.mutate(url, {
      onSuccess: (result) => {
        const target = object();
        if (
          target !== null &&
          completeFromLookup(env.doc, target, url, result, { origin: env.origin, own })
        ) {
          drop.announce(t(`widgets.digital_object.completed.${result.kind}`, { url }));
        }
      },
    });
  };
  const afterServiceChange = (uri: string | null) => {
    const found = object();
    if (found !== null) {
      afterServiceWrite(env.doc, found, uri, { origin: env.origin });
    }
  };

  const typeLabel = t("widgets.digital_object.type", { name });
  const typeSlot: ProfileSlot = {
    id: `${slot.id}_type`,
    label: { en: typeLabel },
    path: `${prefix}classified_as`,
    widget: "entity_ref",
    allowed_classes: ["Type"],
    multiple: true,
    required: false,
    advanced: false,
  };

  return (
    <div className="flex flex-col gap-3">
      <UrlReferenceField
        label={t("widgets.digital_object.url", { name })}
        base={base}
        property={`${prefix}access_point`}
        referenceType={ACCESS_POINT_TYPE}
        focusOnMount={focusOnMount}
        onWritten={lookUp}
      />
      <div className={ROW}>
        <NameField
          label={t("widgets.digital_object.title", { name })}
          base={base}
          namesPath={`${prefix}identified_by[Name]`}
        />
        <div className={FIELD}>
          <label htmlFor={formatId} className={LABEL}>
            {t("widgets.digital_object.format", { name })}
          </label>
          <input
            id={formatId}
            type="text"
            className={INPUT}
            value={format}
            disabled={env.disabled}
            aria-describedby={formatHelpId}
            onChange={(event) => writeFormat(event.target.value)}
          />
          <p id={formatHelpId} className={HELP}>
            {t("widgets.digital_object.format_help")}
          </p>
        </div>
      </div>
      {typeVocabulary === null ? (
        <EntityRefAutocomplete slot={typeSlot} base={base} />
      ) : (
        <TermSelect
          label={typeLabel}
          vocabulary={typeVocabulary}
          base={base}
          property={`${prefix}classified_as`}
          referenceType={TYPE_FIELD.referenceType}
        />
      )}
      <StandardField
        name={name}
        base={base}
        property={`${prefix}conforms_to`}
        vocabulary={findVocabulary(env.bundle, DIGITAL_STANDARDS)}
      />
      {image && (
        <UrlReferenceField
          label={t("widgets.digital_object.image_service", { name })}
          help={t("widgets.digital_object.image_service_help")}
          base={base}
          property={`${prefix}${SERVICE}.access_point`}
          referenceType={ACCESS_POINT_TYPE}
          normalize={serviceAddress}
          afterWrite={afterServiceChange}
        />
      )}
    </div>
  );
}
