import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { SearchHit } from "../api/hooks/search.ts";
import { BADGE_DRAFT, BADGE_NEUTRAL, BADGE_REVIEW } from "../app/styles.ts";
import { editorPath } from "../editor/links.ts";

/**
 * The records of one page: each label links to the editor (`/edit/{id}`), with its class and,
 * for a signed-in user, whether it has a draft or QA findings. A record the index still lists but
 * that is gone from the database (deleted or merged since) is shown without a link.
 */
export function SearchResultList({ hits }: { hits: readonly SearchHit[] }) {
  const { t } = useTranslation(["search", "editor"]);
  return (
    <ol
      className="flex flex-col divide-y divide-line overflow-hidden rounded-card border border-line bg-surface shadow-card empty:hidden"
      data-testid="search-results"
    >
      {hits.map((hit) => (
        <li
          key={hit.uri}
          className="flex flex-col gap-0.5 px-4 py-3 hover:bg-accent-tint"
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            {hit.id === null ? (
              <span className="font-serif text-lg leading-snug font-medium text-ink">
                {hit.label}
              </span>
            ) : (
              <Link
                to={editorPath(hit.id)}
                className="inline-flex min-h-6 items-center font-serif text-lg leading-snug font-medium text-accent underline decoration-accent-line underline-offset-4 hover:text-accent-hover hover:decoration-current"
              >
                {hit.label}
              </Link>
            )}
            <span className="text-sm text-ink-muted">
              {t(`editor:classes.${hit.type}`, { defaultValue: hit.type })}
            </span>
            {hit.has_draft === true && (
              <span className={BADGE_DRAFT}>{t("search:badge.draft")}</span>
            )}
            {hit.has_qa_findings === true && (
              <span className={BADGE_REVIEW}>{t("search:badge.qa")}</span>
            )}
            {hit.id === null && <span className={BADGE_NEUTRAL}>{t("search:badge.gone")}</span>}
          </div>
          <span className="text-xs break-all text-ink-muted">{hit.uri}</span>
        </li>
      ))}
    </ol>
  );
}
