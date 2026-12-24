/**
 * The core details of a referenced entity (`GET /api/entities/card`, ADR-0077), asked for when
 * its card is first opened and kept for the session. The server chooses the texts by the languages
 * the browser asks for (`Accept-Language`), so an answer is kept per address and languages.
 */
import { useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../api/client.ts";
import { localeChain } from "../crdt/displayLabel.ts";

export type EntityCard = Schemas["EntityCard"];

export function useEntityCard(uri: string) {
  return useQuery({
    queryKey: ["entities", "card", uri, ...localeChain()],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/entities/card", { params: { query: { uri } }, signal })),
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
}
