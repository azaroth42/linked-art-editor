/**
 * TanStack Query hooks for checking and publishing a draft (Step 1.19): the JSON Schema of the
 * record's class, server validation of the live draft, the draft's semantic diff, publish and
 * discard. Validation and the diff read the live draft, so they are never cached.
 */
import { useMutation, useQuery } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type Diagnostic = Schemas["Diagnostic"];
export type Diagnostics = Schemas["Diagnostics"];
export type DraftValidation = Schemas["DraftValidation"];
export type DraftState = Schemas["DraftState"];
export type RecordSchema = Schemas["RecordSchema"];
export type SemanticDiff = Schemas["SemanticDiff"];
export type Change = SemanticDiff["changes"][number];
export type ChangeKind = Change["kind"];
export type ChangeStep = Schemas["Step"];
export type RefSummary = Schemas["RefSummary"];
export type AcceptedWarning = Schemas["AcceptedWarning"];
export type PublishResult = Schemas["PublishResult"];
export type DiscardResult = Schemas["DiscardResult"];

/** Longest edit summary `POST /api/records/{id}/publish` accepts (`SUMMARY_MAX_LENGTH`). */
export const SUMMARY_MAX_LENGTH = 2000;

/**
 * `GET /api/profiles/schema/{class}`; the vendored schemas change only with a deployment.
 * `types` are the record's `classified_as` URIs that choose between the schemas of one class: a
 * provenance `Activity` (typed Provenance Activity, issue #209) has `provenance.json`, any other
 * `event.json`.
 */
export function useRecordSchema(recordClass: string | null, types: readonly string[] = []) {
  return useQuery({
    queryKey: ["profiles", "schema", recordClass, ...types],
    queryFn: () =>
      unwrap(
        api.GET("/api/profiles/schema/{record_class}", {
          params: {
            path: { record_class: recordClass ?? "" },
            query: types.length === 0 ? undefined : { classified_as: [...types] },
          },
        }),
      ),
    enabled: recordClass !== null,
    staleTime: Infinity,
    retry: false,
  });
}

/**
 * `POST /api/records/{id}/draft/validate`: every diagnostic of the live draft, checked as publish
 * checks it (issue #214): the record's own `items`, those of the new records it refers to
 * (`stubs`), and the `draft_states` a publish of this check must send back.
 */
export function validateDraft(id: string): Promise<DraftValidation> {
  return unwrap(
    api.POST("/api/records/{record_id}/draft/validate", {
      params: { path: { record_id: id } },
    }),
  );
}

/** `POST /api/records/{id}/draft/diff`: the changes from the published version to the draft. */
export function fetchDraftDiff(id: string): Promise<SemanticDiff> {
  return unwrap(
    api.POST("/api/records/{record_id}/draft/diff", { params: { path: { record_id: id } } }),
  );
}

/** What the Publish dialog shows: the draft's check and its changes, read together. */
export interface DraftReview {
  /** The record's own diagnostics. */
  diagnostics: Diagnostic[];
  /** The diagnostics of every new record the draft refers to, by record id. */
  stubs: Record<string, Diagnostics>;
  /** The state of every checked draft: what the publish of this review must send. */
  draftStates: DraftState[];
  diff: SemanticDiff;
}

/**
 * Server validation and the semantic diff of the live draft, fetched while `enabled`, once
 * `whenSaved` has resolved: the server's draft then has this editor's own last edits, which would
 * otherwise be missing from the check and make the publish fail as "changed" (issue #326). Every
 * fetch gives a new `data` object (no structural sharing), so a dialog can tell one check from
 * the next even when their answers are equal.
 */
export function useDraftReview(id: string, enabled: boolean, whenSaved: () => Promise<void>) {
  return useQuery({
    queryKey: ["records", id, "draft", "review"],
    queryFn: async (): Promise<DraftReview> => {
      await whenSaved();
      const [validation, diff] = await Promise.all([validateDraft(id), fetchDraftDiff(id)]);
      return {
        diagnostics: validation.items,
        stubs: validation.stubs,
        draftStates: validation.draft_states,
        diff,
      };
    },
    enabled,
    staleTime: 0,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
    structuralSharing: false,
  });
}

/** The body of `POST /api/records/{id}/publish`. */
export interface PublishBody {
  summary: string;
  accepted_warnings: AcceptedWarning[];
  /** The `draft_states` of the validate answer whose findings were shown, unchanged. */
  draft_states: DraftState[];
}

/** `POST /api/records/{id}/publish`. */
export function usePublish(id: string) {
  return useMutation({
    mutationFn: (body: PublishBody) =>
      unwrap(
        api.POST("/api/records/{record_id}/publish", {
          params: { path: { record_id: id } },
          body,
        }),
      ),
  });
}

/**
 * `POST /api/records/{id}/draft/discard`. The mutation takes the epoch of the draft the user is
 * looking at (`null` if unknown): the server discards only that draft, and answers 409
 * `LAE-CRDT-007` if the record has moved on to another one (issue #178).
 */
export function useDiscard(id: string) {
  return useMutation({
    mutationFn: (draftEpoch: number | null) =>
      unwrap(
        api.POST("/api/records/{record_id}/draft/discard", {
          params: { path: { record_id: id } },
          body: draftEpoch === null ? undefined : { draft_epoch: draftEpoch },
        }),
      ),
  });
}
