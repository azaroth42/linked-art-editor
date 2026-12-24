import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { HELP, SMALL_BUTTON } from "../widgets/styles.ts";

/** Values shown before "Show all". */
export const COLLAPSED_VALUES = 8;

/** A value of a facet; `count` is `null` while it is not known. */
export interface ShownValue {
  value: string;
  label: string | null;
  count: number | null;
}

/** A facet as the rail shows it. */
export interface ShownFacet {
  name: string;
  page_only: boolean;
  values: ShownValue[];
}

interface FacetGroupProps {
  facet: ShownFacet;
  /** Whether a value is ticked: read from the URL, so a click shows before the answer. */
  isSelected: (value: string) => boolean;
  /** Tick (`true`) or untick a value. */
  onToggle: (value: string, on: boolean) => void;
}

/**
 * One facet of the rail: a group of checkboxes, one per value, each with its count (if known). The
 * values of one facet are alternatives; facets combine. Values are labelled by their label, a class by its
 * translated name, and a value without a label by its IRI. Long groups show the first
 * {@link COLLAPSED_VALUES} and a "Show all" button; a ticked value is always shown.
 */
export function FacetGroup({ facet, isSelected, onToggle }: FacetGroupProps) {
  const { t } = useTranslation(["search", "editor"]);
  const [expanded, setExpanded] = useState(false);
  const noteId = useId();
  const long = facet.values.length > COLLAPSED_VALUES;
  const shown =
    expanded || !long
      ? facet.values
      : facet.values.filter((value, index) => index < COLLAPSED_VALUES || isSelected(value.value));

  function label(value: ShownValue): string {
    switch (facet.name) {
      case "class":
        return t(`editor:classes.${value.value}`, { defaultValue: value.value });
      case "has_iiif":
        return t("search:has_iiif_yes");
      case "status":
        return t(`search:status.${value.value}`, { defaultValue: value.value });
      default:
        return value.label ?? value.value;
    }
  }

  return (
    <fieldset
      className="flex min-w-0 flex-col gap-1"
      aria-describedby={facet.page_only ? noteId : undefined}
    >
      <legend className="mb-1 font-semibold text-ink">
        {t(`search:facets.${facet.name}`, { defaultValue: facet.name })}
      </legend>
      {facet.page_only && (
        <p id={noteId} className={HELP}>
          {t("search:page_only")}
        </p>
      )}
      {shown.map((value) => (
        <label key={value.value} className="flex min-h-6 items-start gap-2 text-sm text-ink">
          <input
            type="checkbox"
            className="mt-1 size-4 shrink-0"
            checked={isSelected(value.value)}
            onChange={(event) => onToggle(value.value, event.target.checked)}
          />
          <span className="min-w-0 break-words">
            {value.count === null
              ? label(value)
              : t("search:facet_value", { label: label(value), count: value.count })}
          </span>
        </label>
      ))}
      {long && (
        <button
          type="button"
          className={`${SMALL_BUTTON} self-start`}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? t("search:show_fewer") : t("search:show_all", { count: facet.values.length })}
        </button>
      )}
    </fieldset>
  );
}
