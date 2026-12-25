import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import type { BundleVocabulary } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { STANDARD_TYPE } from "./digitalStandards.ts";
import { isFirstReference, replaceFirstReference } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { OtherReferences } from "./OtherReferences.tsx";
import { FIELD, HELP, LABEL, SELECT } from "./styles.ts";
import { UrlReferenceField } from "./UrlReferenceField.tsx";
import { offeredTerms, readReference, termLabel } from "./vocab.ts";

/** The select's value for "another standard, by its web address". */
const OTHER = "other";

interface StandardFieldProps {
  /** The accessible name of the entry, e.g. "Web Pages 1". */
  name: string;
  /** The node whose `property` is edited. */
  base: YMap | null;
  /** `conforms_to`, or e.g. `digitally_carried_by[DigitalObject].conforms_to`. */
  property: string;
  /** `vocab:digital_standards`, if the bundle has it. */
  vocabulary: BundleVocabulary | null;
}

/**
 * The standard a digital object conforms to (`conforms_to`, its first reference; issue #206): a
 * select of the standards of `vocab:digital_standards` by name (IIIF Presentation and Image APIs,
 * HTML), and "Other standard", which shows a web address field for any other. A standard outside
 * the set is shown in that field. A choice replaces the first reference in place, in one undo
 * step; "None" removes it; further references are kept, listed below. Without the Value Set, only the web
 * address field is shown.
 */
export function StandardField({ name, base, property, vocabulary }: StandardFieldProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const order = useLanguageOrder();
  const id = useId();
  const helpId = useId();
  const { json } = useYPath(env.doc, property, { base });
  const [other, setOther] = useState(false);
  const current = json.map((value) => readReference(value)?.id).find((uri) => uri !== undefined);
  const urlField = (focusOnMount: boolean) => (
    <UrlReferenceField
      label={t("widgets.digital_object.conforms_to_url", { name })}
      help={t("widgets.digital_object.conforms_to_url_help")}
      base={base}
      property={property}
      referenceType={STANDARD_TYPE}
      focusOnMount={focusOnMount}
      listOthers={vocabulary === null}
    />
  );
  if (vocabulary === null) {
    return urlField(false);
  }
  const terms = offeredTerms(vocabulary);
  const known = current !== undefined && terms.some((term) => term.uri === current);
  const showOther = other || (current !== undefined && !known);
  const value = showOther ? OTHER : (current ?? "");

  const choose = (choice: string) => {
    if (choice === OTHER) {
      setOther(true);
      return;
    }
    setOther(false);
    replaceFirstReference(env.doc, property, choice === "" ? null : choice, {
      base,
      origin: env.origin,
      type: STANDARD_TYPE,
    });
  };

  return (
    <div className="flex flex-col gap-3">
      <div className={FIELD}>
        <label htmlFor={id} className={LABEL}>
          {t("widgets.digital_object.conforms_to", { name })}
        </label>
        <select
          id={id}
          className={SELECT}
          value={value}
          disabled={env.disabled}
          aria-describedby={helpId}
          onChange={(event) => choose(event.target.value)}
        >
          <option value="">{t("widgets.term.none")}</option>
          {terms.map((term) => (
            <option key={term.uri} value={term.uri}>
              {termLabel(term, order)}
            </option>
          ))}
          <option value={OTHER}>{t("widgets.digital_object.conforms_to_other")}</option>
        </select>
        <p id={helpId} className={HELP}>
          {t("widgets.digital_object.conforms_to_help")}
        </p>
      </div>
      {showOther && urlField(other && current === undefined)}
      <OtherReferences
        label={t("widgets.digital_object.conforms_to", { name })}
        property={property}
        base={base}
        exclude={isFirstReference}
      />
    </div>
  );
}
