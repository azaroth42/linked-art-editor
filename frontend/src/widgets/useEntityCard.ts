/**
 * The core details of a referenced entity (`GET /api/entities/card`, ADR-0077), asked for when
 * its card is first opened and kept for the session.
 */
import { useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../api/client.ts";

export type EntityCard = Schemas["EntityCard"];

export function useEntityCard(uri: string) {
  return useQuery({
    queryKey: ["entities", "card", uri],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/entities/card", { params: { query: { uri } }, signal })),
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
}
