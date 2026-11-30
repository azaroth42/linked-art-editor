/**
 * TanStack Query hooks for deleting a record and for its backlinks (Step 2.5).
 *
 * - `GET /api/records/{id}/backlinks`: the published records that refer to the record, grouped by
 *   predicate (from QLever; it lags the database by the sync latency). Read afresh whenever the
 *   panel opens or is reloaded, never cached.
 * - `DELETE /api/records/{id}?draft_epoch=N`: refused with 409 `LAE-REC-007` while a published
 *   record or a Value Set refers to the record, 503 `LAE-REC-008` while that cannot be checked.
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type BacklinkSummary = Schemas["BacklinkSummary"];
export type BacklinkPredicate = Schemas["BacklinkPredicate"];
export type BacklinkItem = Schemas["BacklinkItem"];
export type DeleteResult = Schemas["DeleteResult"];

/** The query key of {@link useBacklinks}. */
export function backlinksKey(id: string) {
  return ["records", id, "backlinks"] as const;
}

/** `GET /api/records/{id}/backlinks`, fetched while `enabled` (the panel is open). */
export function useBacklinks(id: string, enabled: boolean) {
  return useQuery({
    queryKey: backlinksKey(id),
    queryFn: () =>
      unwrap(
        api.GET("/api/records/{record_id}/backlinks", { params: { path: { record_id: id } } }),
      ),
    enabled,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/**
 * `DELETE /api/records/{id}`. The mutation takes the epoch of the draft on screen (`null` if
 * unknown): the server discards exactly that draft with the record, and answers 409
 * `LAE-CRDT-007` if the record has moved on to another one.
 */
export function useDeleteRecord(id: string) {
  return useMutation({
    mutationFn: (draftEpoch: number | null) =>
      unwrap(
        api.DELETE("/api/records/{record_id}", {
          params: {
            path: { record_id: id },
            query: draftEpoch === null ? {} : { draft_epoch: draftEpoch },
          },
        }),
      ),
  });
}
