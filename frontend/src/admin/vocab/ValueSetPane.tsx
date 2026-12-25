import { useTranslation } from "react-i18next";

import { SECONDARY_BUTTON, SECTION_HEADING } from "../../app/styles.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { localized } from "../../widgets/vocab.ts";
import { useLanguage } from "../../widgets/environment.ts";
import { ERROR, HELP } from "../../widgets/styles.ts";
import type { VocabBundle } from "../../vocab/useVocabBundle.ts";
import { BindingList } from "./BindingList.tsx";
import { DefinitionForm } from "./DefinitionForm.tsx";
import { TermList } from "./TermList.tsx";
import { useAdminValueSet, useRefreshMembership } from "./useVocabAdmin.ts";

/**
 * The main pane of the Vocabulary Manager: one Value Set, read with `GET /api/vocab/{id}`, with
 * its bindings, its definition and its terms, and a button that refreshes its membership.
 */
export function ValueSetPane({ id, bundle }: { id: string; bundle: VocabBundle | null }) {
  const { t } = useTranslation("vocab_admin");
  const errorMessage = useErrorMessage();
  const language = useLanguage();
  const query = useAdminValueSet(id);
  const refresh = useRefreshMembership(id);

  if (query.isPending) {
    return <p className={HELP}>{t("pane.loading")}</p>;
  }
  if (query.isError) {
    return <p className={ERROR}>{errorMessage(query.error) ?? t("pane.load_failed")}</p>;
  }
  const valueSet = query.data;
  const title = localized(valueSet.label, language) || valueSet.id;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h2 className={SECTION_HEADING}>{title}</h2>
        <p className={HELP}>
          {t("pane.summary", {
            id: valueSet.id,
            version: valueSet.version,
            members: valueSet.members,
          })}
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={refresh.isPending}
            onClick={() => refresh.mutate()}
          >
            {t("pane.refresh")}
          </button>
          {refresh.isSuccess && (
            <p className={HELP}>{t("pane.refreshed", { count: refresh.data.count })}</p>
          )}
          {refresh.error !== null && (
            <p className={ERROR}>{errorMessage(refresh.error) ?? t("pane.refresh_failed")}</p>
          )}
        </div>
      </div>
      <BindingList valueSet={valueSet} bundle={bundle} />
      <DefinitionForm valueSet={valueSet} />
      <TermList valueSet={valueSet} bundle={bundle} />
    </div>
  );
}
