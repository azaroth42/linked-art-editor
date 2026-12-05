import { useId } from "react";
import { useTranslation } from "react-i18next";

import type { BundleVocabulary, ProfileSlot } from "../api/hooks/editing.ts";
import { removeValue, setScalar, type YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { useWidgetEnv } from "./environment.ts";
import { NameField } from "./NameField.tsx";
import { FIELD, HELP, INPUT, LABEL, ROW } from "./styles.ts";
import { TermSelect } from "./TermSelect.tsx";
import { UrlReferenceField } from "./UrlReferenceField.tsx";
import { TYPE_FIELD } from "./vocab.ts";

/** The class of an `access_point` reference (a web address of a digital object). */
const ACCESS_POINT_TYPE = "DigitalObject";

/** The class of a `conforms_to` reference (a standard such as IIIF Presentation 3). */
const STANDARD_TYPE = "InformationObject";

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
}

/**
 * One `DigitalObject`: its web address (`access_point`), title (`identified_by[Name]`, the
 * first name), media type (`format`), type (`classified_as`: the bound Value Set's select, else
 * a concept search), and the standard it conforms to (`conforms_to`, e.g. IIIF Presentation).
 * Paths are `prefix` + key from `base`, so a missing digital object is created on the first write.
 */
export function DigitalObjectFields({
  slot,
  base,
  prefix,
  name,
  typeVocabulary,
  focusOnMount,
}: DigitalObjectFieldsProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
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
      <UrlReferenceField
        label={t("widgets.digital_object.conforms_to", { name })}
        help={t("widgets.digital_object.conforms_to_help")}
        base={base}
        property={`${prefix}conforms_to`}
        referenceType={STANDARD_TYPE}
      />
    </div>
  );
}
