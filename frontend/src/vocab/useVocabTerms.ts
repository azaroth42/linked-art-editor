/**
 * `GET /api/vocab/{id}/terms?q=`: the members of a rule Value Set whose label starts with `q`,
 * most used first; with an empty `q`, the pinned shortlist and then the most used members
 * (`lae.vocab.service.search_terms`).
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../api/client.ts";

export type TermOption = Schemas["TermOption"];

/** How many terms one search asks for. */
export const TERM_SEARCH_LIMIT = 20;

/** The terms of Value Set `vocabularyId` matching `q`, fetched only while `enabled`. */
export function useVocabTerms(vocabularyId: string, q: string, enabled: boolean) {
  const query = q.trim();
  return useQuery({
    queryKey: ["vocab", "terms", vocabularyId, query],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/vocab/{vocabulary_id}/terms", {
          params: {
            path: { vocabulary_id: vocabularyId },
            query: { q: query, limit: TERM_SEARCH_LIMIT },
          },
          signal,
        }),
      ),
    enabled,
    placeholderData: keepPreviousData,
    staleTime: 30 * 1000,
    retry: false,
  });
}
