import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { PAGE_HEADING, STANDALONE_LINK } from "./styles.ts";
import { useDocumentTitle } from "./useDocumentTitle.ts";

/** A route the signed-in user lacks the permission for (`RequirePermission`'s fallback). */
export function ForbiddenPage() {
  const { t } = useTranslation("common");
  useDocumentTitle(t("forbidden.title"));
  return (
    <div className="flex flex-col items-start gap-4">
      <h1 className={PAGE_HEADING}>{t("forbidden.title")}</h1>
      <p className="max-w-prose text-slate-700">{t("forbidden.body")}</p>
      <Link to="/" className={STANDALONE_LINK}>
        {t("not_found.home")}
      </Link>
    </div>
  );
}
