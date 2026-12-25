/**
 * The core details of a referenced entity (`GET /api/entities/card`, ADR-0077), asked for when
 * its card is first opened and kept for the session. The server chooses the texts by the reader's
 * order of languages, so an answer is kept per address and order.
 */
import { useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../api/client.ts";
import { useLanguageOrder } from "../app/useLanguageOrder.ts";

export type EntityCard = Schemas["EntityCard"];

export function useEntityCard(uri: string) {
  const order = useLanguageOrder();
  return useQuery({
    queryKey: ["entities", "card", uri, ...order],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/entities/card", { params: { query: { uri } }, signal })),
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
}
