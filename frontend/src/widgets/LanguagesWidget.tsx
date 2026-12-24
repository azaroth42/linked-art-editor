import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { addReference } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { intlLocale } from "../i18n/formatters.ts";
import { referencesAt, removeReference } from "./edits.ts";
import { useLanguage, useSlotText, useWidgetEnv, type WidgetProps } from "./environment.ts";
import { LANGUAGE_TAGS, LANGUAGE_URIS } from "./languages.ts";
import { SlotFieldset } from "./SlotFieldset.tsx";
import { FIELD, HELP, LABEL, ROW, SELECT, REMOVE_BUTTON, SMALL_BUTTON } from "./styles.ts";
import { referenceLabel } from "./vocab.ts";

/**
 * `language` (issue #204): the languages of a text, `language` references to `Language`
 * concepts. Each is listed with a remove button, named by `Intl.DisplayNames` when it is one of
 * the AAT languages of `languages.ts` (the table the `Name` and statement language selects use),
 * else by its label; a language outside the table (LUX's and YUL's own concepts) is shown and
 * kept. "Add language" offers the table's languages not yet present, by name, and adds the AAT
 * concept: `{id, type: "Language"}`, one write and one undo step.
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
  const references = useMemo(
    () => (json.length === 0 ? [] : referencesAt(env.doc, slot.path, base)),
    [env.doc, slot.path, base, json],
  );
  const names = useMemo(
    () => new Intl.DisplayNames([intlLocale(language)], { type: "language" }),
    [language],
  );
  const present = new Set(references.map(({ reference }) => reference.id));
  const options = useMemo(
    () =>
      [...LANGUAGE_URIS.entries()]
        .map(([tag, uri]) => ({ uri, name: names.of(tag) ?? tag }))
        .sort((a, b) => a.name.localeCompare(b.name, intlLocale(language))),
    [names, language],
  );
  const nameOf = (id: string, fallback: () => string): string => {
    const tag = LANGUAGE_TAGS.get(id);
    return tag === undefined ? fallback() : (names.of(tag) ?? tag);
  };

  const add = () => {
    if (choice === "") {
      return;
    }
    addReference(env.doc, slot.path, choice, { base, origin: env.origin, type: "Language" });
    setChoice("");
  };

  return (
    <SlotFieldset label={label} help={help} required={slot.required}>
      {references.length === 0 ? (
        <p className={HELP}>{t("widgets.empty")}</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {references.map(({ key, reference }) => {
            const name = nameOf(reference.id, () =>
              referenceLabel(reference, env.bundle, env.refLabels, language),
            );
            return (
              <li key={key ?? reference.id} className="flex flex-wrap items-center gap-2">
                <span className="text-ink">{name}</span>
                <button
                  type="button"
                  className={REMOVE_BUTTON}
                  disabled={env.disabled}
                  onClick={() =>
                    removeReference(env.doc, slot.path, key, { base, origin: env.origin })
                  }
                >
                  {t("widgets.remove", { name })}
                </button>
              </li>
            );
          })}
        </ul>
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
            {options
              .filter(({ uri }) => !present.has(uri))
              .map(({ uri, name }) => (
                <option key={uri} value={uri}>
                  {name}
                </option>
              ))}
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
