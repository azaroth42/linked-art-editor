/**
 * TanStack Query hooks for the Vocabulary Manager's endpoints (`lae.api.vocab_admin`, Phase 2
 * Step 2.4). Every write invalidates every `["vocab", …]` query, so the bundle (and with it the
 * pickers of any editor open in this tab), the term searches and the admin views refetch.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "../../api/client.ts";
import type { BindingBody, TermBody, ValueSetBody } from "./editing.ts";

/** The prefix of every Value Set query. */
export const VOCAB_KEY = ["vocab"] as const;

export const adminValueSetKey = (id: string) => ["vocab", "admin", id] as const;
export const termUsageKey = (id: string) => ["vocab", "usage", id] as const;

/** `GET /api/vocab/{id}`: the stored definition of a Value Set. */
export function useAdminValueSet(id: string | null) {
  return useQuery({
    queryKey: adminValueSetKey(id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/vocab/{vocabulary_id}", { params: { path: { vocabulary_id: id ?? "" } } }),
      ),
    enabled: id !== null,
    staleTime: 0,
  });
}

/** `GET /api/vocab/{id}/usage`: how often published records use each term. */
export function useTermUsage(id: string | null) {
  return useQuery({
    queryKey: termUsageKey(id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/vocab/{vocabulary_id}/usage", {
          params: { path: { vocabulary_id: id ?? "" } },
        }),
      ),
    enabled: id !== null,
    retry: false,
  });
}

function useInvalidatingMutation<V, R>(mutationFn: (variables: V) => Promise<R>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: VOCAB_KEY }),
  });
}

/** `PUT /api/vocab/{id}`: replace the definition. */
export function useSaveDefinition(id: string) {
  return useInvalidatingMutation((body: ValueSetBody) =>
    unwrap(
      api.PUT("/api/vocab/{vocabulary_id}", { params: { path: { vocabulary_id: id } }, body }),
    ),
  );
}

/** `PUT /api/vocab/{id}/terms`: replace the ordered terms. */
export function useSaveTerms(id: string) {
  return useInvalidatingMutation((body: TermBody[]) =>
    unwrap(
      api.PUT("/api/vocab/{vocabulary_id}/terms", {
        params: { path: { vocabulary_id: id } },
        body,
      }),
    ),
  );
}

/** `POST /api/vocab/{id}/refresh`: recompute the membership. */
export function useRefreshMembership(id: string) {
  return useInvalidatingMutation(() =>
    unwrap(
      api.POST("/api/vocab/{vocabulary_id}/refresh", {
        params: { path: { vocabulary_id: id } },
      }),
    ),
  );
}

/** `PUT /api/vocab/bindings`: replace every binding. */
export function useSaveBindings() {
  return useInvalidatingMutation((body: BindingBody[]) =>
    unwrap(api.PUT("/api/vocab/bindings", { body })),
  );
}

/** `POST /api/vocab/import`: upsert the Value Sets of uploaded YAML (or zip) files. */
export function useImportVocabularies() {
  return useInvalidatingMutation((files: readonly File[]) => {
    const form = new FormData();
    for (const file of files) {
      form.append("files", file, file.name);
    }
    return unwrap(
      api.POST("/api/vocab/import", {
        // openapi-fetch sends a FormData body as is; the browser sets the multipart boundary.
        body: form as unknown as { files: string[] },
      }),
    );
  });
}

/** `GET /api/vocab/export`: the registry as a zip archive of YAML files. */
export async function exportVocabularies(): Promise<Blob> {
  return unwrap(api.GET("/api/vocab/export", { parseAs: "blob" }));
}
