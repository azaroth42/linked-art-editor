import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { BADGE_NEUTRAL } from "../app/styles.ts";
import type { HeldValue } from "./edits.ts";
import { ReferenceAddress } from "./ReferenceAddress.tsx";
import { ReferenceCardButton } from "./ReferenceCardButton.tsx";
import { REFERENCE, REMOVE_BUTTON } from "./styles.ts";
import { useReferenceNames } from "./useReferenceNames.ts";
import type { Reference } from "./vocab.ts";

interface ReferenceListProps {
  /** The list's accessible name. */
  label: string;
  /** Every value of the property (`valuesAt`; memoize it): each gets a row, whatever it is. */
  values: readonly HeldValue[];
  disabled: boolean;
  onRemove: (key: string | null) => void;
  /** A name that goes before the reference's own label (a language by its code), or `null`. */
  nameFor?: ((reference: Reference) => string | null) | null;
  /** Say the class of each reference (not where a field only takes one). */
  showClass?: boolean;
}

/**
 * The references of a field, one boxed row each, in the record's order: its label, its class and,
 * under it, its own address, so that an address is never read with another's label (issue #346).
 * A reference without a label shows its address as its name, marked "Not known here" when the
 * server does not have it. A value that is not a reference at all is shown as it is stored.
 * Every row has a remove button, and one that opens a card about the entity.
 */
export function ReferenceList({
  label,
  values,
  disabled,
  onRemove,
  nameFor = null,
  showClass = true,
}: ReferenceListProps) {
  const { t } = useTranslation("editor");
  const nameOf = useReferenceNames(
    useMemo(
      () => values.map((value) => value.reference).filter((reference) => reference !== null),
      [values],
    ),
  );
  const describe = ({ json, reference }: HeldValue) => {
    if (reference === null) {
      return { name: JSON.stringify(json), status: "invalid", uri: null };
    }
    const own = nameOf(reference);
    const given = nameFor?.(reference) ?? null;
    return given === null ? own : { ...own, name: given, status: "named" };
  };

  return (
    <ul className="flex flex-col gap-1.5" aria-label={label}>
      {values.map((value) => {
        const { key, reference } = value;
        const { name, status, uri } = describe(value);
        return (
          <li key={key ?? "single"} className={REFERENCE}>
            <div className="flex min-w-0 grow basis-60 flex-col">
              <div className="flex flex-wrap items-center gap-x-2">
                {name === uri ? (
                  <ReferenceAddress uri={uri} asName />
                ) : (
                  <span className="min-w-0 wrap-anywhere text-ink">{name}</span>
                )}
                {showClass && reference !== null && reference.type !== null && (
                  <span className="text-sm text-ink-muted">
                    {t("widgets.entity_ref.class", {
                      class: t(`classes.${reference.type}`, { defaultValue: reference.type }),
                    })}
                  </span>
                )}
                {status !== "named" && status !== "unsettled" && (
                  <span className={BADGE_NEUTRAL}>{t(`widgets.reference.${status}`)}</span>
                )}
                {uri !== null && <ReferenceCardButton uri={uri} name={name} />}
              </div>
              {uri !== null && name !== uri && <ReferenceAddress uri={uri} />}
            </div>
            <button
              type="button"
              className={REMOVE_BUTTON}
              aria-label={t("widgets.remove", { name })}
              disabled={disabled}
              onClick={() => onRemove(key)}
            >
              {t("widgets.reference.remove")}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
