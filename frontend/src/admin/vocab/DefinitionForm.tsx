import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../api/client.ts";
import { CARD, PANEL_HEADING, PRIMARY_BUTTON } from "../../app/styles.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { ERROR, FIELD, HELP, LABEL, SELECT, TEXTAREA } from "../../widgets/styles.ts";
import {
  type AdminValueSet,
  definitionBody,
  emptyRule,
  ENFORCEMENTS,
  MODES,
  RULE_CLASSES,
  type RuleBody,
  tidyDefinition,
  uriLines,
  type ValueSetBody,
} from "./editing.ts";
import { LangMapField } from "./LangMapField.tsx";
import { ProblemList } from "./ProblemList.tsx";
import { useSaveDefinition } from "./useVocabAdmin.ts";

const RULE_LISTS = ["metatype_uris", "broader_roots", "exclusions"] as const;

/**
 * The definition of a Value Set: label and scope note (`LangMapField`), the mode toggle
 * (enumerated or rule), the enforcement select, and for a rule set its rule. Saved together with
 * `PUT /api/vocab/{id}`; the terms are saved separately (`TermList`). Switching to `rule` starts
 * from the set's previous rule, else an empty one, which must get metatypes, roots or classes
 * before it can be saved.
 */
export function DefinitionForm({ valueSet }: { valueSet: AdminValueSet }) {
  const { t } = useTranslation("vocab_admin");
  const errorMessage = useErrorMessage();
  const ids = useId();
  const [draft, setDraft] = useState<ValueSetBody>(() => definitionBody(valueSet));
  const [savedRule, setSavedRule] = useState<RuleBody | null>(valueSet.rule);
  const save = useSaveDefinition(valueSet.id);
  const rule = draft.rule ?? null;

  const change = (patch: Partial<ValueSetBody>) => {
    save.reset();
    setDraft((current) => ({ ...current, ...patch }));
  };
  const setMode = (mode: ValueSetBody["mode"]) => {
    if (mode === "enumerated") {
      setSavedRule(rule);
      change({ mode, rule: null });
    } else {
      change({ mode, rule: rule ?? savedRule ?? emptyRule() });
    }
  };
  const setRule = (patch: Partial<RuleBody>) =>
    change({ rule: { ...(rule ?? emptyRule()), ...patch } });
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    save.mutate(tidyDefinition(draft));
  };
  const error = save.error;

  return (
    <form
      className={`${CARD} flex flex-col gap-4`}
      onSubmit={onSubmit}
      aria-labelledby={`${ids}-heading`}
    >
      <h3 id={`${ids}-heading`} className={PANEL_HEADING}>
        {t("definition.heading")}
      </h3>
      <LangMapField
        label={t("definition.label")}
        value={draft.label}
        onChange={(label) => change({ label: label ?? {} })}
      />
      <LangMapField
        label={t("definition.scope_note")}
        value={draft.scope_note ?? null}
        multiline
        onChange={(scopeNote) => change({ scope_note: scopeNote })}
      />
      <fieldset className="flex flex-col gap-1">
        <legend className={LABEL}>{t("definition.mode")}</legend>
        <div className="flex flex-wrap gap-4">
          {MODES.map((mode) => (
            <label key={mode} className="inline-flex min-h-6 items-center gap-2">
              <input
                type="radio"
                name={`${ids}-mode`}
                className="size-4"
                checked={draft.mode === mode}
                onChange={() => setMode(mode)}
              />
              {t(`definition.modes.${mode}`)}
            </label>
          ))}
        </div>
        <p className={HELP}>{t(`definition.mode_help.${draft.mode}`)}</p>
      </fieldset>
      <div className={FIELD}>
        <label htmlFor={`${ids}-enforcement`} className={LABEL}>
          {t("definition.enforcement")}
        </label>
        <select
          id={`${ids}-enforcement`}
          className={`${SELECT} self-start`}
          value={draft.enforcement}
          aria-describedby={`${ids}-enforcement-help`}
          onChange={(event) =>
            change({ enforcement: event.target.value as ValueSetBody["enforcement"] })
          }
        >
          {ENFORCEMENTS.map((level) => (
            <option key={level} value={level}>
              {t(`enforcement.${level}`)}
            </option>
          ))}
        </select>
        <p id={`${ids}-enforcement-help`} className={HELP}>
          {t(`enforcement_help.${draft.enforcement}`)}
        </p>
      </div>
      {draft.mode === "rule" && (
        <fieldset className="flex flex-col gap-3 rounded-control border border-line bg-sunken p-3">
          <legend className={`${LABEL} px-1`}>{t("rule.heading")}</legend>
          {RULE_LISTS.map((key) => (
            <div key={key} className={FIELD}>
              <label htmlFor={`${ids}-${key}`} className={LABEL}>
                {t(`rule.${key}`)}
              </label>
              <textarea
                id={`${ids}-${key}`}
                className={TEXTAREA}
                aria-describedby={`${ids}-uris-help`}
                value={(rule?.[key] ?? []).join("\n")}
                onChange={(event) => setRule({ [key]: event.target.value.split("\n") })}
                onBlur={(event) => setRule({ [key]: uriLines(event.target.value) })}
              />
            </div>
          ))}
          <p id={`${ids}-uris-help`} className={HELP}>
            {t("rule.uris_help")}
          </p>
          <fieldset className="flex flex-col gap-1">
            <legend className={LABEL}>{t("rule.classes")}</legend>
            <div className="flex flex-wrap gap-4">
              {RULE_CLASSES.map((cls) => (
                <label key={cls} className="inline-flex min-h-6 items-center gap-2">
                  <input
                    type="checkbox"
                    className="size-4"
                    checked={(rule?.classes ?? []).includes(cls)}
                    onChange={(event) =>
                      setRule({
                        classes: event.target.checked
                          ? [...(rule?.classes ?? []), cls]
                          : (rule?.classes ?? []).filter((item) => item !== cls),
                      })
                    }
                  />
                  {cls}
                </label>
              ))}
            </div>
          </fieldset>
        </fieldset>
      )}
      {error !== null && (
        <div className={ERROR}>
          <p>{errorMessage(error) ?? t("definition.save_failed")}</p>
          {error instanceof ApiError && <ProblemList params={error.params} />}
        </div>
      )}
      <div className="flex items-center gap-3">
        <button type="submit" className={PRIMARY_BUTTON} disabled={save.isPending}>
          {t("definition.save")}
        </button>
        {save.isSuccess && <p className={HELP}>{t("definition.saved")}</p>}
      </div>
    </form>
  );
}
