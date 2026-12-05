import { useId } from "react";
import { useTranslation } from "react-i18next";

import { removeValue, setScalar } from "../crdt/paths.ts";
import { assignableProperties } from "./assertions.ts";
import { useSlotText, useValue, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { FIELD, HELP, LABEL, SELECT } from "./styles.ts";

interface AssignedPropertySelectProps extends WidgetProps {
  /** The class of the node that has the assignment (whose property it assigns), if known. */
  subjectClass: string | null;
}

/**
 * The `assigned_property` of an `AttributeAssignment`: a select of the properties the JSON Schema
 * allows on the class of the node that has the assignment (owner decision A3; `assertions.ts`),
 * by name, as the linked.art Assertion page writes them (`made_of`, `part`). "Not set" removes it.
 * A value outside the list (another class's property, or any other string the schema allowed
 * before) is shown as it is and kept until another is chosen.
 */
export function AssignedPropertySelect({ slot, base, subjectClass }: AssignedPropertySelectProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const id = useId();
  const helpId = useId();
  const { label } = useSlotText(slot);
  const value = useValue(env.doc, slot.path, base);
  const current = typeof value === "string" ? value : "";
  const properties = assignableProperties(subjectClass);
  const extra = current !== "" && !properties.includes(current);

  const onChange = (next: string) => {
    if (next === "") {
      removeValue(env.doc, slot.path, { base, origin: env.origin });
    } else {
      setScalar(env.doc, slot.path, next, { base, origin: env.origin });
    }
  };

  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {label}
      </label>
      <select
        id={id}
        className={SELECT}
        value={current}
        disabled={env.disabled}
        aria-describedby={helpId}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{t("widgets.term.none")}</option>
        {extra && (
          <option value={current}>{t("widgets.assertion.other_property", { current })}</option>
        )}
        {properties.map((property) => (
          <option key={property} value={property}>
            {property}
          </option>
        ))}
      </select>
      <p id={helpId} className={HELP}>
        {subjectClass === null
          ? t("widgets.assertion.property_help_any")
          : t("widgets.assertion.property_help", { subject: subjectClass })}
      </p>
    </div>
  );
}
