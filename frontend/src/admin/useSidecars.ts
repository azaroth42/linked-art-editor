/**
 * TanStack Query hooks for the Sidecar Dataset Manager (`lae.api.sidecars`, Phase 2 Step 2.14).
 * The list refetches every few seconds while a dataset is loading, so the page shows the outcome
 * of a load that runs after `POST …/load` has answered.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../api/client.ts";

export type SidecarDataset = Schemas["SidecarDatasetView"];

export const SIDECARS_KEY = ["admin", "sidecars"] as const;

/** How often the list is refetched while a load runs (ms). */
export const LOADING_POLL_MS = 3000;

/** `GET /api/admin/sidecars`. */
export function useSidecars() {
  return useQuery({
    queryKey: SIDECARS_KEY,
    queryFn: () => unwrap(api.GET("/api/admin/sidecars")),
    refetchInterval: (query) =>
      query.state.data?.some((dataset) => dataset.status === "loading") === true
        ? LOADING_POLL_MS
        : false,
  });
}

/** What the load form sends: a version and either an uploaded file or a server path. */
export interface LoadRequest {
  id: string;
  version: string;
  file: File | null;
  path: string;
  prune: boolean;
}

/** `POST /api/admin/sidecars/{id}/load` (multipart). */
export function useLoadSidecar() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (request: LoadRequest) => {
      const form = new FormData();
      form.append("version", request.version);
      if (request.file !== null) {
        form.append("file", request.file, request.file.name);
      } else {
        form.append("path", request.path);
      }
      form.append("prune", request.prune ? "true" : "false");
      return unwrap(
        api.POST("/api/admin/sidecars/{dataset_id}/load", {
          params: { path: { dataset_id: request.id } },
          // openapi-fetch sends a FormData body as is; the browser sets the multipart boundary.
          body: form as unknown as Schemas["Body_load_sidecar_api_admin_sidecars__dataset_id__load_post"],
        }),
      );
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: SIDECARS_KEY }),
  });
}

/** `POST /api/admin/sidecars/{id}/unload`. */
export function useUnloadSidecar() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST("/api/admin/sidecars/{dataset_id}/unload", {
          params: { path: { dataset_id: id } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: SIDECARS_KEY }),
  });
}
