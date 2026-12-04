/**
 * TanStack Query hooks for the faceted search workbench (Step 2.7) and the command palette.
 *
 * - `GET /api/search`: one page of published records with facet counts (`lae.search.facets`). The
 *   page's URL query is the search: `q`, `class`, `facet.<name>` (repeated for several values)
 *   and `page`, exactly the API's parameters, so a search can be bookmarked and shared, and the
 *   Grid view (Step 2.8) can be opened on the same parameters.
 * - `POST /api/records` with only a class: "New record" in the command palette.
 */
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";
import type { operations } from "../schema";

export type SearchResult = Schemas["SearchResult"];
export type SearchHit = Schemas["SearchHit"];
export type Facet = Schemas["Facet"];
export type FacetValue = Schemas["FacetValue"];
export type SearchQuery = NonNullable<
  operations["search_records_api_search_get"]["parameters"]["query"]
>;

/** The facets whose values are IRIs, sent as `facet.<name>`. */
export const REFERENCE_FACETS = ["classified_as", "made_of", "carried_out_by", "language"] as const;
export type ReferenceFacet = (typeof REFERENCE_FACETS)[number];

/** The URL parameter (and API parameter) that filters by `facet`. */
export function facetParam(facet: string): string {
  return facet === "class" ? "class" : `facet.${facet}`;
}

/** The value `facet` sends when its checkbox is ticked (`has_iiif` is a flag). */
export function facetParamValue(facet: string, value: string): string {
  return facet === "has_iiif" ? "true" : value;
}

function year(value: string | null): number | null {
  if (value === null || !/^-?\d{1,4}$/.test(value.trim())) {
    return null;
  }
  return Number(value.trim());
}

/** The API query for the search in a page URL's query string (unknown parameters are ignored). */
export function searchQuery(params: URLSearchParams): SearchQuery {
  const query: SearchQuery = {};
  const q = params.get("q")?.trim();
  if (q) {
    query.q = q;
  }
  const classes = params.getAll("class");
  if (classes.length > 0) {
    query.class = classes;
  }
  for (const facet of REFERENCE_FACETS) {
    const values = params.getAll(facetParam(facet));
    if (values.length > 0) {
      query[`facet.${facet}`] = values;
    }
  }
  if (params.get("facet.has_iiif") === "true") {
    query["facet.has_iiif"] = true;
  }
  const from = year(params.get("facet.date_from"));
  if (from !== null) {
    query["facet.date_from"] = from;
  }
  const to = year(params.get("facet.date_to"));
  if (to !== null) {
    query["facet.date_to"] = to;
  }
  const statuses = params.getAll("facet.status");
  if (statuses.length > 0) {
    query["facet.status"] = statuses;
  }
  const page = Number(params.get("page") ?? "1");
  if (Number.isInteger(page) && page > 1) {
    query.page = page;
  }
  return query;
}

/**
 * `GET /api/search` for `query`; the previous page stays on screen while the next loads. Nothing
 * is asked while `enabled` is false (the Entity Workbench before anything is typed).
 */
export function useSearch(query: SearchQuery, { enabled = true }: { enabled?: boolean } = {}) {
  return useQuery({
    queryKey: ["search", query],
    enabled,
    queryFn: ({ signal }) => unwrap(api.GET("/api/search", { params: { query }, signal })),
    placeholderData: keepPreviousData,
    retry: false,
  });
}

/** `POST /api/records` with an empty record of `type`; its draft opens in the editor. */
export function useCreateRecord() {
  return useMutation({
    mutationFn: (type: string) => unwrap(api.POST("/api/records", { body: { type } })),
  });
}
