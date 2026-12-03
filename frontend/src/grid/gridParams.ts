/**
 * The Grid view's URL (Step 2.8): which records it shows, as a `BatchSelector`.
 *
 * - `/grid?set=<record id>`: the members of a `Set` record.
 * - `/grid?search=<search query>`: the records of a search of the workbench; the value is the
 *   search page's own query string (`q`, `class`, `facet.<name>`), so "Open in Grid" passes the
 *   search on as it is. The page number is dropped, and so is the `facet.status` filter, which
 *   the index behind the Grid's selection does not have.
 * - `/grid?ids=<id>,<id>,…`: these records.
 */
import type { BatchSelector, SearchSelector } from "../api/hooks/batches.ts";
import { REFERENCE_FACETS, searchQuery } from "../api/hooks/search.ts";

export const GRID_PATH = "/grid";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The search selector of a search page query string. */
export function searchSelector(params: URLSearchParams): SearchSelector {
  const query = searchQuery(params);
  const selector: SearchSelector = { q: query.q ?? "", "facet.has_iiif": false };
  if (query.class !== undefined) {
    selector.class = query.class;
  }
  for (const facet of REFERENCE_FACETS) {
    const values = query[`facet.${facet}`];
    if (values !== undefined) {
      selector[`facet.${facet}`] = values;
    }
  }
  if (query["facet.has_iiif"] === true) {
    selector["facet.has_iiif"] = true;
  }
  if (query["facet.date_from"] !== undefined) {
    selector["facet.date_from"] = query["facet.date_from"];
  }
  if (query["facet.date_to"] !== undefined) {
    selector["facet.date_to"] = query["facet.date_to"];
  }
  return selector;
}

/** The selector of a Grid URL; `null` when it names no records (or names them wrongly). */
export function gridSelector(params: URLSearchParams): BatchSelector | null {
  const set = params.get("set");
  if (set !== null) {
    return UUID.test(set) ? { set, uses: false } : null;
  }
  const search = params.get("search");
  if (search !== null) {
    return { search: searchSelector(new URLSearchParams(search)), uses: false };
  }
  const ids = params.get("ids");
  if (ids !== null) {
    const list = ids.split(",").filter((id) => id !== "");
    return list.length > 0 && list.every((id) => UUID.test(id)) ? { ids: list, uses: false } : null;
  }
  return null;
}

/** The Grid URL of a search page's query string ("Open in Grid"). */
export function gridPathForSearch(params: URLSearchParams): string {
  const kept = new URLSearchParams(params);
  kept.delete("page");
  kept.delete("facet.status");
  return `${GRID_PATH}?${new URLSearchParams({ search: kept.toString() }).toString()}`;
}

/** The Grid URL of an explicit list of records. */
export function gridPathForIds(ids: readonly string[]): string {
  return `${GRID_PATH}?ids=${ids.join(",")}`;
}
