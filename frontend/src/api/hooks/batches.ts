/**
 * TanStack Query hooks for batch edits (Step 2.8, `lae.batch.service`).
 *
 * - `POST /api/batches/selection`: the record ids a selector names (the Grid's rows).
 * - `POST /api/batches/find-replace` and `POST /api/batches/fill-down`: stage a batch; the answer
 *   is the staged `BatchView`, which the review dialog shows before anything is written.
 * - `POST /api/batches/{id}/commit`: write it (chunks of 200 records); refused records are listed.
 * - `POST /api/batches/{id}/revert`: restore what the commit changed and nobody changed since.
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type BatchSelector = Schemas["BatchSelector"];
export type SearchSelector = Schemas["SearchSelector"];
export type BatchView = Schemas["BatchView"];
export type BatchRecord = Schemas["BatchRecord"];
export type CommitResult = Schemas["CommitResult"];
export type RevertResult = Schemas["RevertResult"];
export type RowOutcome = Schemas["RowOutcome"];
export type FindReplaceRequest = Schemas["FindReplaceRequest"];
export type FillDownRequest = Schemas["FillDownRequest"];

/** `POST /api/batches/selection` for `selector` (nothing while it is `null`). */
export function useSelection(selector: BatchSelector | null) {
  return useQuery({
    queryKey: ["batches", "selection", selector],
    queryFn: () =>
      unwrap(
        api.POST("/api/batches/selection", {
          body: { selector: selector as BatchSelector, old_uris: [] },
        }),
      ),
    enabled: selector !== null,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/** `POST /api/batches/find-replace`: stage a find-and-replace. */
export function useStageFindReplace() {
  return useMutation({
    mutationFn: (body: FindReplaceRequest) =>
      unwrap(api.POST("/api/batches/find-replace", { body })),
  });
}

/** `POST /api/batches/fill-down`: stage the Grid's fill-down. */
export function useStageFillDown() {
  return useMutation({
    mutationFn: (body: FillDownRequest) => unwrap(api.POST("/api/batches/fill-down", { body })),
  });
}

/** `POST /api/batches/{id}/commit`. */
export function useCommitBatch() {
  return useMutation({
    mutationFn: (batchId: string) =>
      unwrap(
        api.POST("/api/batches/{batch_id}/commit", { params: { path: { batch_id: batchId } } }),
      ),
  });
}

/** `POST /api/batches/{id}/revert`. */
export function useRevertBatch() {
  return useMutation({
    mutationFn: (batchId: string) =>
      unwrap(
        api.POST("/api/batches/{batch_id}/revert", { params: { path: { batch_id: batchId } } }),
      ),
  });
}
