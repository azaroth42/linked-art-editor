/**
 * TanStack Query hooks for record cloning and starter templates (Step 2.10): the templates the
 * "New record" dialog lists, creating a template's records, and "Create similar".
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type TemplateSummary = Schemas["TemplateSummary"];
export type TemplateCreated = Schemas["TemplateCreated"];
export type RecordCreated = Schemas["RecordCreated"];

/** `GET /api/templates`: every starter template; they change only with a deployment. */
export function useTemplates(enabled: boolean) {
  return useQuery({
    queryKey: ["templates"],
    queryFn: () => unwrap(api.GET("/api/templates")),
    enabled,
    staleTime: Infinity,
  });
}

/**
 * `POST /api/records/from-template/{name}`: create the template's records; the answer's `id` is
 * the one to open. `title` fills the names the template leaves empty (a composite's other
 * records have no form to fill them in).
 */
export function useCreateFromTemplate() {
  return useMutation({
    mutationFn: ({ name, title }: { name: string; title?: string }) =>
      unwrap(
        api.POST("/api/records/from-template/{name}", {
          params: { path: { name } },
          body: title === undefined ? undefined : { title },
        }),
      ),
  });
}

/** `POST /api/records/{id}/clone`: "Create similar", a new draft like the published record. */
export function useCloneRecord(id: string) {
  return useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/records/{record_id}/clone", { params: { path: { record_id: id } } })),
  });
}
