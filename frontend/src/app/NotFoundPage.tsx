import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router";

import { CARD, PAGE_HEADING, STANDALONE_LINK } from "./styles.ts";
import { useDocumentTitle } from "./useDocumentTitle.ts";

/** Every path no route matches. */
export function NotFoundPage() {
  const { t } = useTranslation("common");
  const { pathname } = useLocation();
  useDocumentTitle(t("not_found.title"));
  return (
    <div className={`${CARD} mx-auto mt-10 flex max-w-2xl flex-col items-start gap-4 p-8`}>
      <h1 className={PAGE_HEADING}>{t("not_found.title")}</h1>
      <p className="max-w-prose text-ink-muted">{t("not_found.body", { path: pathname })}</p>
      <Link to="/" className={STANDALONE_LINK}>
        {t("not_found.home")}
      </Link>
    </div>
  );
}
