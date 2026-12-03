/**
 * Batch publish of the Grid (Step 2.8): publish the drafts of the selected rows, one record at a
 * time, each exactly as the Publish dialog does it (contract 1.10b): `POST .../draft/validate`
 * first, then `POST .../publish` with that check's `draft_states`, so a draft that changed after
 * its check is refused (`LAE-PUB-004`) and never published unchecked.
 *
 * A row is not published when its draft has no changes, when the check finds a violation (in
 * the record or in a new record it refers to), or when it finds warnings and the user did not
 * accept warnings for the batch. Each row's outcome is reported with its diagnostics.
 */
import { api, ApiError, unwrap } from "../api/client.ts";
import {
  type AcceptedWarning,
  type Diagnostic,
  type DraftValidation,
  fetchDraftDiff,
  type PublishResult,
  validateDraft,
} from "../api/hooks/publishing.ts";

export type RowPublishOutcome =
  | { kind: "published"; version: number }
  | { kind: "unchanged" }
  | { kind: "violations"; codes: string[] }
  | { kind: "warnings"; codes: string[] }
  | { kind: "failed"; error: unknown };

interface Finding {
  recordId: string | null;
  diagnostic: Diagnostic;
}

/** Every finding of a check: the record's own (`recordId` null), then its new records'. */
export function findings(validation: DraftValidation): Finding[] {
  return [
    ...validation.items.map((diagnostic) => ({ recordId: null, diagnostic })),
    ...Object.entries(validation.stubs).flatMap(([recordId, stub]) =>
      stub.items.map((diagnostic) => ({ recordId, diagnostic })),
    ),
  ];
}

function codesOf(items: Finding[]): string[] {
  return [...new Set(items.map((item) => item.diagnostic.code))].sort();
}

export interface PublishOptions {
  summary: string;
  /** Publish rows whose only findings are warnings, accepting them. */
  acceptWarnings: boolean;
}

/** Check and publish one record's draft; never throws. */
export async function publishRow(id: string, options: PublishOptions): Promise<RowPublishOutcome> {
  try {
    const [validation, diff] = await Promise.all([validateDraft(id), fetchDraftDiff(id)]);
    if (diff.changes.length === 0) {
      return { kind: "unchanged" };
    }
    const all = findings(validation);
    const violations = all.filter((item) => item.diagnostic.severity === "violation");
    if (violations.length > 0) {
      return { kind: "violations", codes: codesOf(violations) };
    }
    const warnings = all.filter((item) => item.diagnostic.severity === "warning");
    if (warnings.length > 0 && !options.acceptWarnings) {
      return { kind: "warnings", codes: codesOf(warnings) };
    }
    const accepted: AcceptedWarning[] = warnings.map(({ recordId, diagnostic }) => ({
      code: diagnostic.code,
      path: diagnostic.path,
      ...(recordId === null ? {} : { record_id: recordId }),
    }));
    const result: PublishResult = await unwrap(
      api.POST("/api/records/{record_id}/publish", {
        params: { path: { record_id: id } },
        body: {
          summary: options.summary,
          accepted_warnings: accepted,
          draft_states: validation.draft_states,
        },
      }),
    );
    return { kind: "published", version: result.version };
  } catch (error) {
    return { kind: "failed", error };
  }
}

/** Whether a failure says that the record has no draft (nothing to publish). */
export function isNoDraft(error: unknown): boolean {
  return error instanceof ApiError && error.code === "LAE-VALID-002";
}
