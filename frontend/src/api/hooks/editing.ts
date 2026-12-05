/**
 * TanStack Query hooks for what the editor loads besides the record (Step 1.18): the UI Profile
 * of the record's class, autocomplete, and creating a stub record. The Value Set bundle is
 * `vocab/useVocabBundle.ts` (Step 2.3).
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type UiProfile = Schemas["UiProfile"];
export type ProfileSection = Schemas["ProfileSection"];
export type ProfileSlot = Schemas["ProfileSlot"];
export type VocabBundle = Schemas["VocabBundle"];
export type BundleVocabulary = Schemas["BundleVocabulary"];
export type BundleTerm = Schemas["BundleTerm"];
export type AutocompleteResult = Schemas["AutocompleteResult"];
export type RecordCreated = Schemas["RecordCreated"];

/** Fewest characters `GET /api/search/autocomplete` answers (`lae.search.autocomplete`). */
export const AUTOCOMPLETE_MIN_LENGTH = 2;

/** `GET /api/profiles/{class}`; profiles change only with a deployment. */
export function useProfile(recordClass: string | null) {
  return useQuery({
    queryKey: ["profiles", recordClass],
    queryFn: () =>
      unwrap(
        api.GET("/api/profiles/{record_class}", {
          params: { path: { record_class: recordClass ?? "" } },
        }),
      ),
    enabled: recordClass !== null,
    staleTime: Infinity,
  });
}

/**
 * `GET /api/profiles`: the record classes that have a UI Profile, as a set. A reference slot
 * offers "Create new …" only for these, so that the new record opens in a form (ADR-0043).
 */
export function useProfileClasses() {
  return useQuery({
    queryKey: ["profile-classes"],
    queryFn: () => unwrap(api.GET("/api/profiles")),
    select: classSet,
    staleTime: Infinity,
  });
}

/** A stable `select`, so that the set keeps its identity between renders (no widget re-renders). */
function classSet(data: Schemas["ProfileClasses"]): ReadonlySet<string> {
  return new Set(data.classes);
}

/** `GET /api/search/autocomplete`: published entities of `types` whose name starts with `q`. */
export function fetchAutocomplete(
  q: string,
  types: readonly string[],
  signal?: AbortSignal,
): Promise<AutocompleteResult[]> {
  return unwrap(
    api.GET("/api/search/autocomplete", {
      params: { query: { q, types: types.join(","), limit: 10 } },
      signal,
    }),
  );
}

/** `GET /api/search/autocomplete` for what has been typed so far (nothing below the minimum). */
export function useAutocomplete(q: string, types: readonly string[]) {
  const query = q.trim();
  return useQuery({
    queryKey: ["autocomplete", query, types],
    queryFn: ({ signal }) => fetchAutocomplete(query, types, signal),
    enabled: query.length >= AUTOCOMPLETE_MIN_LENGTH,
    staleTime: 30 * 1000,
    retry: false,
  });
}

/**
 * `POST /api/records` with a `template`: a new record of `type` that starts with that content
 * (e.g. a provenance event for the object being edited, issue #209).
 */
export function useCreateRecordWith() {
  return useMutation({
    mutationFn: ({ type, template }: { type: string; template: Record<string, unknown> }) =>
      unwrap(api.POST("/api/records", { body: { type, template } })),
  });
}

/** `POST /api/records` with a one-name template: a stub to reference from the record being edited. */
export function useCreateStub() {
  return useMutation({
    mutationFn: ({ type, name }: { type: string; name: string }) =>
      unwrap(
        api.POST("/api/records", {
          body: { type, template: { identified_by: [{ type: "Name", content: name }] } },
        }),
      ),
  });
}
