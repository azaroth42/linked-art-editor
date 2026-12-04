/**
 * `GET /api/search/gazetteer` (`lae.search.gazetteer`, Phase 2 Step 2.14): TGN and GeoNames places
 * with their geometry, for "Seed from gazetteer" in the WKT map editor. Without `q` the endpoint
 * says only whether a gazetteer is loaded; the widget offers the button only then.
 */
import { useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../api/client.ts";

export type GazetteerResult = Schemas["GazetteerResult"];

/** Fewest characters the search answers (`lae.search.autocomplete.MIN_QUERY_LENGTH`). */
export const GAZETTEER_MIN_LENGTH = 2;

/** Whether a TGN or GeoNames dataset (and QLever) is there to search. */
export function useGazetteerAvailable(): boolean {
  const probe = useQuery({
    queryKey: ["gazetteer", "available"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/search/gazetteer", { signal })),
    staleTime: 5 * 60 * 1000,
    retry: false,
  });
  return probe.data?.available === true;
}

/** Places whose name starts with `q` (nothing below `GAZETTEER_MIN_LENGTH` characters). */
export function useGazetteerSearch(q: string) {
  const query = q.trim();
  return useQuery({
    queryKey: ["gazetteer", "search", query],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/search/gazetteer", { params: { query: { q: query } }, signal })),
    enabled: query.length >= GAZETTEER_MIN_LENGTH,
    staleTime: 30 * 1000,
    retry: false,
  });
}
