/**
 * Batch publish of the Grid (Step 2.8): publish the drafts of the selected rows, one record at a
 * time, each as the Publish dialog does it (contract 1.10b), in this order:
 *
 * 1. `POST .../draft/validate`: the check, and the `draft_states` it checked.
 * 2. `POST .../draft/diff`, only after the check: whether the draft has anything to publish. The
 *    diff must read the draft epoch the check read; otherwise the draft was published, discarded
 *    or reverted in between and the row is reported as changed.
 * 3. `POST .../publish` with that check's `draft_states` (never another check's), so a draft that
 *    changed after its check is refused (409 `LAE-PUB-004`) and never published unchecked.
 *
 * The two reads are never concurrent (issue #243): with both in flight, whichever failed first
 * decided the row, so a row without a draft was reported by the diff's `LAE-CRDT-003` instead of
 * as having nothing to publish.
 *
 * A row is not published when it has no draft or its draft has no changes (`unchanged`), when the
 * check finds a violation (in the record or in a new record it refers to), when it finds warnings
 * and the user did not accept warnings for the batch, or when the draft changed after the check
 * (`changed`). A changed row is not checked again here: contract 1.10b keeps "no automatic retry
 * after `LAE-PUB-004`", and the user publishes it from the editor or in a new batch. Each row's
 * outcome is reported with its diagnostics.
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
  /** No draft, or a draft without changes: nothing to publish. */
  | { kind: "unchanged" }
  /** The draft changed after it was checked; nothing was published. */
  | { kind: "changed" }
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

/**
 * Whether a failure says that the record has no draft: `LAE-VALID-002` from validate,
 * `LAE-CRDT-003` from the diff.
 */
export function isNoDraft(error: unknown): boolean {
  return (
    error instanceof ApiError && (error.code === "LAE-VALID-002" || error.code === "LAE-CRDT-003")
  );
}

/**
 * Whether a publish refusal says that the record's draft is not the one that was checked:
 * `LAE-PUB-004`, or `LAE-PUB-001` naming the record itself (its draft was published or discarded
 * since the check; contract 1.10b §4). `LAE-PUB-001` naming a new record it refers to is not.
 */
function isChangedSinceCheck(error: unknown, id: string): boolean {
  return (
    error instanceof ApiError &&
    (error.code === "LAE-PUB-004" || (error.code === "LAE-PUB-001" && error.params.id === id))
  );
}

/** Check and publish one record's draft; never throws. */
export async function publishRow(id: string, options: PublishOptions): Promise<RowPublishOutcome> {
  let validation: DraftValidation;
  try {
    validation = await validateDraft(id);
  } catch (error) {
    return isNoDraft(error) ? { kind: "unchanged" } : { kind: "failed", error };
  }
  const checked = validation.draft_states.find((state) => state.record_id === id);
  try {
    const diff = await fetchDraftDiff(id);
    if (checked === undefined || diff.draft_epoch !== checked.draft_epoch) {
      return { kind: "changed" };
    }
    if (diff.changes.length === 0) {
      return { kind: "unchanged" };
    }
  } catch (error) {
    // The check found a draft: one gone since was published or discarded in between.
    return isNoDraft(error) ? { kind: "changed" } : { kind: "failed", error };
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
  try {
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
    return isChangedSinceCheck(error, id) ? { kind: "changed" } : { kind: "failed", error };
  }
}
