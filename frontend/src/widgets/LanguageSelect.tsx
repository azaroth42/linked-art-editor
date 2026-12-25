import { useId, useMemo } from "react";
import { useTranslation } from "react-i18next";

import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { intlLocale } from "../i18n/formatters.ts";
import { referencesAt, replaceOneReference } from "./edits.ts";
import { useLanguage, useWidgetEnv } from "./environment.ts";
import { LANGUAGE_URIS } from "./languages.ts";
import { OtherReferences } from "./OtherReferences.tsx";
import { FIELD, LABEL, SELECT } from "./styles.ts";
import { SelectedReference } from "./SelectedReference.tsx";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import { useReferenceNames } from "./useReferenceNames.ts";
import { languageOf } from "./vocab.ts";

const LANGUAGE = "language";

/**
 * The language of a text node (`language`, references to AAT language concepts) as a select of
 * BCP-47 tags named with `Intl.DisplayNames`; a concept here that stands for one is shown as it,
 * and stays as it is until another is chosen. The select edits the first `language` reference; a
 * language outside the table is shown and kept until another is chosen. Further languages are
 * listed below and stay until they are removed there ({@link OtherReferences}); none of them can
 * be chosen again (`useAlreadyGiven.ts`).
 */
export function LanguageSelect({ label, base }: { label: string; base: YMap | null }) {
  const { t } = useTranslation("editor");
  const id = useId();
  const env = useWidgetEnv();
  const language = useLanguage();
  const { json } = useYPath(env.doc, "language", { base });
  const options = useMemo(() => {
    const names = new Intl.DisplayNames([intlLocale(language)], { type: "language" });
    return [...LANGUAGE_URIS.keys()]
      .map((tag) => ({ tag, name: names.of(tag) ?? tag }))
      .sort((a, b) => a.name.localeCompare(b.name, intlLocale(language)));
  }, [language]);

  // `json` changes whenever the references do.
  const held = useMemo(
    () => (json.length === 0 ? [] : referencesAt(env.doc, "language", base)),
    [env.doc, base, json],
  );
  const first = held[0];
  const current = first?.reference;
  const nameOf = useReferenceNames(
    useMemo(() => (current === undefined ? [] : [current]), [current]),
  );
  const known = current === undefined ? null : languageOf(current, env.known);
  const tag = known ?? current?.id ?? "";

  const given = useAlreadyGiven(
    LANGUAGE,
    held.slice(1).map(({ reference }) => reference),
    [...LANGUAGE_URIS.values()],
  );

  const onChange = (value: string) => {
    if (value === tag) {
      return; // what is shown already stays as the record has it
    }
    const uri = LANGUAGE_URIS.get(value);
    const next = uri === undefined ? null : { id: uri, type: "Language" };
    replaceOneReference(env.doc, "language", first?.key, next, { base, origin: env.origin });
  };

  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {label}
      </label>
      <select
        id={id}
        className={SELECT}
        value={tag}
        disabled={env.disabled}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{t("widgets.language.none")}</option>
        {current !== undefined && known === null && (
          <option value={current.id}>{nameOf(current).name}</option>
        )}
        {options.map(({ tag: value, name }) => {
          const uri = LANGUAGE_URIS.get(value) ?? "";
          const reason = value === tag ? null : given.reason(uri);
          const waits = value !== tag && !given.settled(uri);
          return (
            <option key={value} value={value} disabled={reason !== null || waits}>
              {reason === null ? name : t("widgets.term.option", { term: name, reason })}
            </option>
          );
        })}
      </select>
      {current !== undefined && known === null && <SelectedReference {...nameOf(current)} />}
      <OtherReferences
        label={label}
        property={LANGUAGE}
        base={base}
        exclude={({ key }) => key === first?.key}
        nameFor={(reference) =>
          options.find((option) => option.tag === languageOf(reference, env.known))?.name ?? null
        }
      />
    </div>
  );
}
