import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { addReference } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { intlLocale } from "../i18n/formatters.ts";
import { removeReference, valuesAt } from "./edits.ts";
import { useLanguage, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { LANGUAGE_URIS } from "./languages.ts";
import { ReferenceList } from "./ReferenceList.tsx";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { FIELD, HELP, LABEL, ROW, SELECT, SMALL_BUTTON } from "./styles.ts";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import { languageOf, type Reference } from "./vocab.ts";

/**
 * `language` (issue #204): the languages of a text, `language` references to `Language`
 * concepts. Each is listed with a remove button, named by `Intl.DisplayNames` when it is one of
 * the AAT languages of `languages.ts`, or stands for one, (the table the `Name` and statement language selects use),
 * else by its label; a language outside the table (LUX's and YUL's own concepts) is shown and
 * kept. "Add language" offers the table's languages by name, those already present
 * (`useAlreadyGiven.ts`) disabled, and adds the AAT concept: `{id, type: "Language"}`, one write
 * and one undo step.
 */
export function LanguagesWidget({ slot, base }: WidgetProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const language = useLanguage();
  const { label, help } = useSlotText(slot);
  const selectId = useId();
  const [choice, setChoice] = useState("");
  const { json } = useYPath(env.doc, slot.path, { base });
  // `json` changes whenever the references do.
  const values = useMemo(
    () => (json.length === 0 ? [] : valuesAt(env.doc, slot.path, base)),
    [env.doc, slot.path, base, json],
  );
  const names = useMemo(
    () => new Intl.DisplayNames([intlLocale(language)], { type: "language" }),
    [language],
  );
  const given = useAlreadyGiven(
    slot.path,
    values.flatMap(({ reference }) => (reference === null ? [] : [reference])),
    [...LANGUAGE_URIS.values()],
  );
  const options = useMemo(
    () =>
      [...LANGUAGE_URIS.entries()]
        .map(([tag, uri]) => ({ uri, name: names.of(tag) ?? tag }))
        .sort((a, b) => a.name.localeCompare(b.name, intlLocale(language))),
    [names, language],
  );
  const nameFor = (reference: Reference): string | null => {
    const tag = languageOf(reference, env.known);
    return tag === null ? null : (names.of(tag) ?? tag);
  };

  const add = () => {
    if (choice === "" || given.find(choice) !== null) {
      return;
    }
    addReference(env.doc, slot.path, choice, { base, origin: env.origin, type: "Language" });
    setChoice("");
  };

  return (
    <SlotFieldset label={label} help={help} required={slot.required}>
      {values.length === 0 ? (
        <p className={HELP}>{t("widgets.empty")}</p>
      ) : (
        <ReferenceList
          label={t("widgets.reference.values", { label })}
          values={values}
          disabled={env.disabled}
          onRemove={(key) => removeReference(env.doc, slot.path, key, { base, origin: env.origin })}
          nameFor={nameFor}
          showClass={false}
        />
      )}
      <div className={ROW}>
        <div className={FIELD}>
          <label htmlFor={selectId} className={LABEL}>
            {t("widgets.languages.choose", { label })}
          </label>
          <select
            id={selectId}
            className={SELECT}
            value={choice}
            disabled={env.disabled}
            onChange={(event) => setChoice(event.target.value)}
          >
            <option value="">{t("widgets.languages.none")}</option>
            {options.map(({ uri, name }) => {
              const reason = given.reason(uri);
              return (
                <option key={uri} value={uri} disabled={reason !== null || !given.settled(uri)}>
                  {reason === null ? name : t("widgets.term.option", { term: name, reason })}
                </option>
              );
            })}
          </select>
        </div>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={env.disabled || choice === ""}
          onClick={add}
        >
          {t("widgets.languages.add", { label })}
        </button>
      </div>
    </SlotFieldset>
  );
}
