import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import { searchQuery, useSearch } from "../api/hooks/search.ts";
import { PAGE_HEADING, PRIMARY_BUTTON, SECONDARY_BUTTON } from "../app/styles.ts";
import { useDocumentTitle } from "../app/useDocumentTitle.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { ERROR, HELP, INPUT, LABEL, SMALL_BUTTON } from "../widgets/styles.ts";
import { DateRangeFilter } from "./DateRangeFilter.tsx";
import { FacetGroup } from "./FacetGroup.tsx";
import {
  DATE_FROM_PARAM,
  DATE_TO_PARAM,
  hasFilters,
  isFacetSelected,
  Q_PARAM,
  STATUS_PARAM,
  toggleFacet,
  withDates,
  withoutFilters,
  withPage,
  withQuery,
} from "./searchParams.ts";
import { SearchResultList } from "./SearchResultList.tsx";

/**
 * `/search`: the faceted search workbench (Step 2.7, spec §6), the landing page after sign-in.
 *
 * The URL query is the search (`searchParams.ts`): the query box sets `q`, the facet rail ticks
 * values (`class`, `facet.<name>`; values of one facet are alternatives, facets combine), the
 * date range sets two years, and the pager sets `page`. Each facet's counts leave out its own
 * filter, so the other values of a ticked group keep their counts. Results link to the editor.
 * "Open in Grid" belongs to the Grid view of Step 2.8 and is disabled until it exists.
 */
export function SearchPage() {
  const { t } = useTranslation("search");
  useDocumentTitle(t("title"));
  const errorMessage = useErrorMessage();
  const [params, setParams] = useSearchParams();
  const query = searchQuery(params);
  const search = useSearch(query);
  const inputId = useId();
  const gridNoteId = useId();
  const [text, setText] = useState(params.get(Q_PARAM) ?? "");
  const [shownQuery, setShownQuery] = useState(params.get(Q_PARAM) ?? "");
  const urlQuery = params.get(Q_PARAM) ?? "";
  // Back and forward (or a palette search) change `q` under the page: follow it.
  if (urlQuery !== shownQuery) {
    setShownQuery(urlQuery);
    setText(urlQuery);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    setParams(withQuery(params, text));
  }

  const result = search.data;
  const page = result?.page ?? query.page ?? 1;
  const pages = result === undefined ? 1 : Math.max(1, Math.ceil(result.total / result.page_size));
  const statusFiltered = params.getAll(STATUS_PARAM).length > 0;

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("title")}</h1>
      <form role="search" onSubmit={submit} className="flex flex-wrap items-end gap-2">
        <div className="flex min-w-0 grow flex-col gap-1">
          <label htmlFor={inputId} className={LABEL}>
            {t("query_label")}
          </label>
          <input
            id={inputId}
            type="search"
            className={INPUT}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </div>
        <button type="submit" className={PRIMARY_BUTTON}>
          {t("submit")}
        </button>
      </form>

      <div className="flex flex-col gap-6 md:flex-row">
        <aside className="flex shrink-0 flex-col gap-4 md:w-64" aria-label={t("filters")}>
          {hasFilters(params) && (
            <button
              type="button"
              className={`${SMALL_BUTTON} self-start`}
              onClick={() => setParams(withoutFilters(params))}
            >
              {t("clear")}
            </button>
          )}
          {result?.facets
            .filter((facet) => facet.values.length > 0)
            .map((facet) => (
              <FacetGroup
                key={facet.name}
                facet={facet}
                isSelected={(value) => isFacetSelected(params, facet.name, value)}
                onToggle={(value, on) => setParams(toggleFacet(params, facet.name, value, on))}
              />
            ))}
          <DateRangeFilter
            key={`${params.get(DATE_FROM_PARAM) ?? ""}/${params.get(DATE_TO_PARAM) ?? ""}`}
            from={params.get(DATE_FROM_PARAM) ?? ""}
            to={params.get(DATE_TO_PARAM) ?? ""}
            onApply={(from, to) => setParams(withDates(params, from, to))}
          />
        </aside>

        <section
          className="flex min-w-0 grow flex-col gap-3"
          aria-labelledby={`${inputId}-results`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id={`${inputId}-results`} className="text-lg font-semibold text-slate-900">
              {result === undefined ? t("results_heading") : t("results", { total: result.total })}
            </h2>
            <div className="flex flex-col items-end gap-1">
              <button
                type="button"
                className={SECONDARY_BUTTON}
                disabled
                aria-describedby={gridNoteId}
              >
                {t("open_in_grid")}
              </button>
              <p id={gridNoteId} className={HELP}>
                {t("open_in_grid_later")}
              </p>
            </div>
          </div>
          {statusFiltered && <p className={HELP}>{t("status_note")}</p>}
          {search.isPending && <p className="text-slate-700">{t("loading")}</p>}
          {search.isError && (
            <p className={ERROR}>{errorMessage(search.error) ?? t("unavailable")}</p>
          )}
          {result !== undefined && <SearchResultList hits={result.results} />}
          {result !== undefined && pages > 1 && (
            <nav aria-label={t("pagination.label")} className="flex items-center gap-3">
              <button
                type="button"
                className={SMALL_BUTTON}
                disabled={page <= 1}
                onClick={() => setParams(withPage(params, page - 1))}
              >
                {t("pagination.previous")}
              </button>
              <span className="text-sm text-slate-700">
                {t("pagination.page", { page, pages })}
              </span>
              <button
                type="button"
                className={SMALL_BUTTON}
                disabled={page >= pages}
                onClick={() => setParams(withPage(params, page + 1))}
              >
                {t("pagination.next")}
              </button>
            </nav>
          )}
        </section>
      </div>
    </div>
  );
}
