/**
 * The search page's URL query is its state (`q`, `class`, `facet.<name>`, `page`; see
 * `api/hooks/search.ts`). These pure functions change it; every change of a filter goes back to
 * the first page.
 */
import { facetParam, facetParamValue } from "../api/hooks/search.ts";

/** The route of the search workbench, the landing page after sign-in. */
export const SEARCH_PATH = "/search";

/** URL parameters the page reads itself. */
export const Q_PARAM = "q";
export const DATE_FROM_PARAM = "facet.date_from";
export const DATE_TO_PARAM = "facet.date_to";
export const STATUS_PARAM = "facet.status";

/** `/search` with the query string of `params` (none if empty). */
export function searchPath(params: URLSearchParams): string {
  const query = params.toString();
  return query === "" ? SEARCH_PATH : `${SEARCH_PATH}?${query}`;
}

/** `/search?q=…` for a text query. */
export function textSearchPath(q: string): string {
  const trimmed = q.trim();
  return searchPath(new URLSearchParams(trimmed === "" ? {} : { q: trimmed }));
}

function firstPage(params: URLSearchParams): URLSearchParams {
  params.delete("page");
  return params;
}

/** `params` with `value` of `facet` ticked (`on`) or unticked. */
export function toggleFacet(
  params: URLSearchParams,
  facet: string,
  value: string,
  on: boolean,
): URLSearchParams {
  const next = new URLSearchParams(params);
  const name = facetParam(facet);
  const sent = facetParamValue(facet, value);
  const kept = next.getAll(name).filter((existing) => existing !== sent);
  next.delete(name);
  for (const existing of on ? [...kept, sent] : kept) {
    next.append(name, existing);
  }
  return firstPage(next);
}

/** `params` with the text query `q` (none if blank). */
export function withQuery(params: URLSearchParams, q: string): URLSearchParams {
  const next = new URLSearchParams(params);
  const trimmed = q.trim();
  if (trimmed === "") {
    next.delete("q");
  } else {
    next.set("q", trimmed);
  }
  return firstPage(next);
}

/** `params` with the year range `from`–`to` (each blank for none). */
export function withDates(params: URLSearchParams, from: string, to: string): URLSearchParams {
  const next = new URLSearchParams(params);
  for (const [name, value] of [
    [DATE_FROM_PARAM, from.trim()],
    [DATE_TO_PARAM, to.trim()],
  ] as const) {
    if (value === "") {
      next.delete(name);
    } else {
      next.set(name, value);
    }
  }
  return firstPage(next);
}

/** `params` showing page `page`. */
export function withPage(params: URLSearchParams, page: number): URLSearchParams {
  const next = new URLSearchParams(params);
  if (page <= 1) {
    next.delete("page");
  } else {
    next.set("page", String(page));
  }
  return next;
}

/** Whether `value` of `facet` is ticked in `params`. */
export function isFacetSelected(params: URLSearchParams, facet: string, value: string): boolean {
  return params.getAll(facetParam(facet)).includes(facetParamValue(facet, value));
}

/** The ticked values of `facet` in `params`, each once. */
export function tickedValues(params: URLSearchParams, facet: string): string[] {
  const values = [...new Set(params.getAll(facetParam(facet)))];
  return facet === "has_iiif" ? values.filter((value) => value === "true") : values;
}

/** `params` with every filter removed; the text query is kept. */
export function withoutFilters(params: URLSearchParams): URLSearchParams {
  const q = params.get("q");
  return new URLSearchParams(q === null ? {} : { q });
}

/** Whether any filter (not the text query or the page) is set. */
export function hasFilters(params: URLSearchParams): boolean {
  return [...params.keys()].some((name) => name === "class" || name.startsWith("facet."));
}
