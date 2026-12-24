import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { CARD, PAGE_HEADING, STANDALONE_LINK } from "./styles.ts";
import { useDocumentTitle } from "./useDocumentTitle.ts";

/** A route the signed-in user lacks the permission for (`RequirePermission`'s fallback). */
export function ForbiddenPage() {
  const { t } = useTranslation("common");
  useDocumentTitle(t("forbidden.title"));
  return (
    <div className={`${CARD} mx-auto mt-10 flex max-w-2xl flex-col items-start gap-4 p-8`}>
      <h1 className={PAGE_HEADING}>{t("forbidden.title")}</h1>
      <p className="max-w-prose text-ink-muted">{t("forbidden.body")}</p>
      <Link to="/" className={STANDALONE_LINK}>
        {t("not_found.home")}
      </Link>
    </div>
  );
}
