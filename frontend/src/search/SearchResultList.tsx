import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { SearchHit } from "../api/hooks/search.ts";
import { editorPath } from "../editor/links.ts";

const BADGE = "rounded bg-slate-100 px-2 text-xs font-medium text-slate-800";

/**
 * The records of one page: each label links to the editor (`/edit/{id}`), with its class and,
 * for a signed-in user, whether it has a draft or QA findings. A record the index still lists but
 * that is gone from the database (deleted or merged since) is shown without a link.
 */
export function SearchResultList({ hits }: { hits: readonly SearchHit[] }) {
  const { t } = useTranslation(["search", "editor"]);
  return (
    <ol className="flex flex-col divide-y divide-slate-200" data-testid="search-results">
      {hits.map((hit) => (
        <li key={hit.uri} className="flex flex-col gap-1 py-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {hit.id === null ? (
              <span className="font-medium text-slate-900">{hit.label}</span>
            ) : (
              <Link
                to={editorPath(hit.id)}
                className="inline-flex min-h-6 items-center font-medium text-blue-700 underline underline-offset-2 hover:text-blue-900"
              >
                {hit.label}
              </Link>
            )}
            <span className="text-sm text-slate-700">
              {t(`editor:classes.${hit.type}`, { defaultValue: hit.type })}
            </span>
            {hit.has_draft === true && <span className={BADGE}>{t("search:badge.draft")}</span>}
            {hit.has_qa_findings === true && <span className={BADGE}>{t("search:badge.qa")}</span>}
            {hit.id === null && <span className={BADGE}>{t("search:badge.gone")}</span>}
          </div>
          <span className="text-xs break-all text-slate-700">{hit.uri}</span>
        </li>
      ))}
    </ol>
  );
}
