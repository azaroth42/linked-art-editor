import { useId } from "react";
import { useTranslation } from "react-i18next";

import { CARD, PANEL_HEADING } from "../../app/styles.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import type { VocabBundle } from "../../vocab/useVocabBundle.ts";
import { ERROR, HELP, LABEL, SELECT } from "../../widgets/styles.ts";
import {
  type AdminValueSet,
  type BindingBody,
  type Enforcement,
  ENFORCEMENTS,
  withBindingEnforcement,
} from "./editing.ts";
import { useSaveBindings } from "./useVocabAdmin.ts";

const INHERIT = "";

/**
 * Where a Value Set is bound (`(class, path)`), each binding with its own enforcement select:
 * "as the value set" or a level of its own. A change saves the whole binding list
 * (`PUT /api/vocab/bindings`) built from the bundle, with only that binding changed.
 */
export function BindingList({
  valueSet,
  bundle,
}: {
  valueSet: AdminValueSet;
  bundle: VocabBundle | null;
}) {
  const { t } = useTranslation("vocab_admin");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const save = useSaveBindings();

  const onChange = (binding: BindingBody, value: string) => {
    if (bundle === null) {
      return;
    }
    const enforcement = value === INHERIT ? null : (value as Enforcement);
    save.mutate(withBindingEnforcement(bundle, binding, enforcement));
  };

  return (
    <section className={`${CARD} flex flex-col gap-2`} aria-labelledby={`${ids}-heading`}>
      <h3 id={`${ids}-heading`} className={PANEL_HEADING}>
        {t("bindings.heading")}
      </h3>
      {valueSet.bindings.length === 0 ? (
        <p className={HELP}>{t("bindings.none")}</p>
      ) : (
        <ul className="flex flex-col gap-2">
          {valueSet.bindings.map((binding, index) => {
            const selectId = `${ids}-${String(index)}`;
            return (
              <li
                key={`${binding.entity_class} ${binding.property_path}`}
                className="flex flex-wrap items-center gap-3"
              >
                <label htmlFor={selectId} className={LABEL}>
                  {t("bindings.binding", {
                    cls: binding.entity_class,
                    path: binding.property_path,
                  })}
                </label>
                <select
                  id={selectId}
                  className={SELECT}
                  value={binding.enforcement ?? INHERIT}
                  disabled={bundle === null || save.isPending}
                  onChange={(event) => onChange(binding, event.target.value)}
                >
                  <option value={INHERIT}>
                    {t("bindings.inherit", { level: t(`enforcement.${valueSet.enforcement}`) })}
                  </option>
                  {ENFORCEMENTS.map((level) => (
                    <option key={level} value={level}>
                      {t(`enforcement.${level}`)}
                    </option>
                  ))}
                </select>
              </li>
            );
          })}
        </ul>
      )}
      {save.error !== null && (
        <p className={ERROR}>{errorMessage(save.error) ?? t("bindings.save_failed")}</p>
      )}
    </section>
  );
}
