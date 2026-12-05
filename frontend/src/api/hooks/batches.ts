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

// -- batch import (Step 2.15) --------------------------------------------------------------------

export type ImportFormat = "jsonld" | "csv";
export type ImportItem = Schemas["ImportItem"];
export type ImportSummary = Schemas["ImportSummary"];
export type ItemPage = Schemas["ItemPage"];
export type InspectResult = Schemas["InspectResult"];
export type DecisionRequest = Schemas["DecisionRequest"];
export type Candidate = Schemas["Candidate"];

/** The filters of `GET /api/batches/{id}/items`. */
export interface ItemQuery {
  offset: number;
  limit: number;
  severity?: "violation" | "warning" | "info" | "none";
  duplicates?: boolean;
  outcome?: string;
}

/** `GET /api/batches/{id}`: the batch (for an import: its summary and review digest). */
export function useBatch(batchId: string | null) {
  return useQuery({
    queryKey: ["batches", batchId],
    queryFn: () =>
      unwrap(api.GET("/api/batches/{batch_id}", { params: { path: { batch_id: batchId ?? "" } } })),
    enabled: batchId !== null,
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/** `GET /api/batches/{id}/items`: a page of an import's items, in `seq` order. */
export function useImportItems(batchId: string, query: ItemQuery) {
  return useQuery({
    queryKey: ["batches", batchId, "items", query],
    queryFn: () =>
      unwrap(
        api.GET("/api/batches/{batch_id}/items", {
          params: { path: { batch_id: batchId }, query },
        }),
      ),
    retry: false,
    refetchOnWindowFocus: false,
  });
}

/** Largest page of `GET /api/batches/{id}/items` (`lae.batch.importing.ITEMS_PAGE_MAX`). */
export const ITEMS_PAGE_MAX = 500;

/** Every item of an import that has duplicate candidates, page by page. */
export async function fetchDuplicateItems(batchId: string): Promise<ImportItem[]> {
  const found: ImportItem[] = [];
  for (;;) {
    const page = await unwrap(
      api.GET("/api/batches/{batch_id}/items", {
        params: {
          path: { batch_id: batchId },
          query: { offset: found.length, limit: ITEMS_PAGE_MAX, duplicates: true },
        },
      }),
    );
    found.push(...page.items);
    if (page.items.length === 0 || found.length >= page.total) {
      return found;
    }
  }
}

/** `POST /api/batches/import/inspect`: a CSV's header and first five rows (nothing stored). */
export function useInspectCsv() {
  return useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file, file.name);
      return unwrap(
        api.POST("/api/batches/import/inspect", {
          // openapi-fetch sends a FormData body as is; the browser sets the multipart boundary.
          body: form as unknown as { file: string },
        }),
      );
    },
  });
}

/** What `POST /api/batches/import` stages. */
export interface StageImportRequest {
  file: File;
  format: ImportFormat;
  /** The CSV mapping (YAML or JSON text); `null` for JSON-LD. */
  mapping: string | null;
}

/** `POST /api/batches/import`: stage an import; the answer is the staged `BatchView`. */
export function useStageImport() {
  return useMutation({
    mutationFn: ({ file, format, mapping }: StageImportRequest) => {
      const form = new FormData();
      form.append("file", file, file.name);
      form.append("format", format);
      if (mapping !== null) {
        form.append("mapping", mapping);
      }
      return unwrap(
        api.POST("/api/batches/import", {
          body: form as unknown as { file: string; format: ImportFormat },
        }),
      );
    },
  });
}

/** `PUT /api/batches/{id}/decisions`: the answer is the view with its new review digest. */
export function useSetDecisions(batchId: string) {
  return useMutation({
    mutationFn: (decisions: DecisionRequest[]) =>
      unwrap(
        api.PUT("/api/batches/{batch_id}/decisions", {
          params: { path: { batch_id: batchId } },
          body: { decisions },
        }),
      ),
  });
}

/** What the commit of an import sends: the digest of the view on screen, and the warning tick. */
export interface CommitImportRequest {
  reviewDigest: string;
  acceptWarnings: boolean;
}

/** `POST /api/batches/{id}/commit` for an import (never retried by itself). */
export function useCommitImport(batchId: string) {
  return useMutation({
    mutationFn: ({ reviewDigest, acceptWarnings }: CommitImportRequest) =>
      unwrap(
        api.POST("/api/batches/{batch_id}/commit", {
          params: { path: { batch_id: batchId } },
          body: { review_digest: reviewDigest, accept_warnings: acceptWarnings },
        }),
      ),
  });
}
