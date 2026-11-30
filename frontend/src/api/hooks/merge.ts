/**
 * TanStack Query hooks for merging and unmerging records (Step 2.6, ADR-0045).
 *
 * - `POST /api/records/{id}/merge-into/{target_id}?plan=1`: the `MergePlan` (nothing written);
 *   without `?plan=1` the merge itself, which the workbench sends with the versions of the plan
 *   it previewed (409 `LAE-MERGE-006` if either record changed since).
 * - `GET /api/merge-batches?record_id=`: the merges a record took part in, newest first.
 * - `POST /api/merge-batches/{id}/unmerge?plan=1`: what undoing the merge would do now; without
 *   `?plan=1` the unmerge. `discard_target_edits` is sent only after the server answered 409
 *   `LAE-MERGE-014` (the target was edited after the merge) and the user confirmed.
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type FieldChoice = Schemas["FieldChoice"];
export type MergePlan = Schemas["MergePlan"];
export type MergeResult = Schemas["MergeResult"];
export type MergeBatchSummary = Schemas["MergeBatchSummary"];
export type UnmergeResult = Schemas["UnmergeResult"];

/** The query key of {@link useMergeBatches}. */
export function mergeBatchesKey(recordId: string) {
  return ["records", recordId, "merge-batches"] as const;
}

/** `GET /api/merge-batches?record_id=`. */
export function useMergeBatches(recordId: string, enabled = true) {
  return useQuery({
    queryKey: mergeBatchesKey(recordId),
    queryFn: () =>
      unwrap(api.GET("/api/merge-batches", { params: { query: { record_id: recordId } } })),
    enabled,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

function postMerge(
  sourceId: string,
  targetId: string,
  plan: boolean,
  fieldPlan: Record<string, FieldChoice>,
  versions: { source: number; target: number } | null,
) {
  return api.POST("/api/records/{record_id}/merge-into/{target_id}", {
    params: {
      path: { record_id: sourceId, target_id: targetId },
      query: plan ? { plan: true } : {},
    },
    body: {
      field_plan: fieldPlan,
      source_version: versions?.source ?? null,
      target_version: versions?.target ?? null,
    },
  });
}

/** Preview the merge with the given field plan (`?plan=1`). */
export function useMergePlan(sourceId: string, targetId: string) {
  return useMutation({
    mutationFn: async (fieldPlan: Record<string, FieldChoice>) =>
      (await unwrap(postMerge(sourceId, targetId, true, fieldPlan, null))) as MergePlan,
  });
}

/** Execute the merge previewed as `plan`, sending its versions. */
export function useExecuteMerge(sourceId: string, targetId: string) {
  return useMutation({
    mutationFn: async (plan: MergePlan) =>
      (await unwrap(
        postMerge(sourceId, targetId, false, plan.field_plan, {
          source: plan.source_version,
          target: plan.target_version,
        }),
      )) as MergeResult,
  });
}

/** Preview (`plan`) or carry out an unmerge of `batchId`. */
export function useUnmerge(batchId: string) {
  return useMutation({
    mutationFn: ({ plan, discardTargetEdits }: { plan: boolean; discardTargetEdits: boolean }) =>
      unwrap(
        api.POST("/api/merge-batches/{batch_id}/unmerge", {
          params: { path: { batch_id: batchId }, query: plan ? { plan: true } : {} },
          body: { discard_target_edits: discardTargetEdits },
        }),
      ),
  });
}
