import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { intlLocale } from "../../i18n/formatters.ts";
import { useLanguage } from "../../widgets/environment.ts";
import { LANGUAGE_URIS } from "../../widgets/languages.ts";
import {
  FIELD,
  INPUT,
  LABEL,
  PILL,
  SELECT,
  REMOVE_BUTTON,
  TEXTAREA,
} from "../../widgets/styles.ts";
import { type LangMap, langTags, REQUIRED_LANGUAGE, setLangEntry } from "./editing.ts";

interface LangMapFieldProps {
  /** Names the field ("Label", "Scope note"). */
  label: string;
  value: LangMap | null;
  onChange: (value: LangMap | null) => void;
  /** A textarea instead of a one-line input. */
  multiline?: boolean;
  disabled?: boolean;
}

/**
 * A `LangMap` (BCP-47 tag → text) edited one language at a time (spec §7.4, "LangMap pill
 * switcher"): a pill per language the map has (`en` first), pressed for the language being
 * edited; the text of that language below; a select that adds a language. Emptying a language's
 * text removes it from the map. Every pill is a button (Tab, then Enter or Space).
 */
export function LangMapField({
  label,
  value,
  onChange,
  multiline = false,
  disabled = false,
}: LangMapFieldProps) {
  const { t } = useTranslation("vocab_admin");
  const language = useLanguage();
  const inputId = useId();
  const [selected, setSelected] = useState(REQUIRED_LANGUAGE);
  const names = useMemo(
    () => new Intl.DisplayNames([intlLocale(language)], { type: "language" }),
    [language],
  );
  const nameOf = (tag: string) => names.of(tag) ?? tag;
  const tags = langTags(value);
  const shown = tags.includes(selected) ? tags : [...tags, selected];
  const addable = [...LANGUAGE_URIS.keys()]
    .filter((tag) => !shown.includes(tag))
    .map((tag) => ({ tag, name: nameOf(tag) }))
    .sort((a, b) => a.name.localeCompare(b.name, intlLocale(language)));
  const text = value?.[selected] ?? "";
  const fieldLabel = t("langmap.text", { label, language: nameOf(selected) });

  return (
    <fieldset className="flex flex-col gap-2">
      <legend className={LABEL}>{label}</legend>
      <div className="flex flex-wrap items-center gap-2">
        <div
          role="group"
          aria-label={t("langmap.languages", { label })}
          className="flex flex-wrap gap-1"
        >
          {shown.map((tag) => (
            <button
              key={tag}
              type="button"
              className={PILL}
              aria-pressed={tag === selected}
              title={nameOf(tag)}
              aria-label={t("langmap.pill", { language: nameOf(tag), tag })}
              onClick={() => setSelected(tag)}
            >
              {tag}
            </button>
          ))}
        </div>
        <select
          className={SELECT}
          aria-label={t("langmap.add", { label })}
          value=""
          disabled={disabled}
          onChange={(event) => {
            if (event.target.value !== "") {
              setSelected(event.target.value);
            }
          }}
        >
          <option value="">{t("langmap.add_placeholder")}</option>
          {addable.map(({ tag, name }) => (
            <option key={tag} value={tag}>
              {name}
            </option>
          ))}
        </select>
      </div>
      <div className={FIELD}>
        <label htmlFor={inputId} className={LABEL}>
          {fieldLabel}
        </label>
        <div className="flex items-start gap-2">
          {multiline ? (
            <textarea
              id={inputId}
              className={TEXTAREA}
              value={text}
              disabled={disabled}
              onChange={(event) => onChange(setLangEntry(value, selected, event.target.value))}
            />
          ) : (
            <input
              id={inputId}
              className={INPUT}
              value={text}
              disabled={disabled}
              onChange={(event) => onChange(setLangEntry(value, selected, event.target.value))}
            />
          )}
          {selected !== REQUIRED_LANGUAGE && text !== "" && (
            <button
              type="button"
              className={REMOVE_BUTTON}
              disabled={disabled}
              onClick={() => {
                onChange(setLangEntry(value, selected, ""));
                setSelected(REQUIRED_LANGUAGE);
              }}
            >
              {t("langmap.remove", { language: nameOf(selected) })}
            </button>
          )}
        </div>
      </div>
    </fieldset>
  );
}
