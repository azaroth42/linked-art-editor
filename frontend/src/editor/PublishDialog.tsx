import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../api/client.ts";
import type { UiProfile } from "../api/hooks/editing.ts";
import {
  type AcceptedWarning,
  type Diagnostic,
  type DraftReview,
  type PublishResult,
  SUMMARY_MAX_LENGTH,
  useDraftReview,
  usePublish,
} from "../api/hooks/publishing.ts";
import {
  DIALOG,
  PANEL_HEADING,
  PRIMARY_BUTTON,
  SECONDARY_BUTTON,
  SECTION_HEADING,
} from "../app/styles.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { EditsNotSavedError } from "../crdt/useRecordDoc.ts";
import { ERROR, FIELD, HELP, LABEL, TEXTAREA } from "../widgets/styles.ts";
import { ChangeList } from "./diff/ChangeList.tsx";
import {
  DiagnosticList,
  type LocatedDiagnostic,
  useDiagnosticMessage,
} from "./validation/DiagnosticList.tsx";
import { nameAt, slotForDiagnostic } from "./validation/locate.ts";

/** A diagnostic of a record of the bundle; `recordId` `null` is the record being published. */
export interface BundleDiagnostic {
  recordId: string | null;
  diagnostic: Diagnostic;
}

/** What publish matches an accepted warning by (contract 1.10 §3 item 4). */
export function warningKey({ recordId, diagnostic }: BundleDiagnostic): string {
  return JSON.stringify([recordId, diagnostic.code, diagnostic.path]);
}

function isDiagnostic(value: unknown): value is Diagnostic {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const item = value as Record<string, unknown>;
  return (
    typeof item.code === "string" &&
    typeof item.path === "string" &&
    (item.severity === "violation" || item.severity === "warning" || item.severity === "info")
  );
}

/**
 * The diagnostics in the `records` param of `LAE-PUB-002` / `LAE-PUB-003`
 * (`{record id: [diagnostics]}`), the published record's own under `null`.
 */
export function bundleDiagnostics(params: Record<string, unknown>, recordId: string) {
  const out: BundleDiagnostic[] = [];
  const records = params.records;
  if (typeof records !== "object" || records === null) {
    return out;
  }
  for (const [id, items] of Object.entries(records as Record<string, unknown>)) {
    for (const item of Array.isArray(items) ? (items as unknown[]) : []) {
      if (isDiagnostic(item)) {
        out.push({ recordId: id === recordId ? null : id, diagnostic: item });
      }
    }
  }
  return out;
}

function unique(items: BundleDiagnostic[]): BundleDiagnostic[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const key = warningKey(item);
    if (seen.has(key)) {
      return false;
    }
    seen.add(key);
    return true;
  });
}

/** The publish error codes the dialog explains with the review it already shows. */
const REVIEW_CODES = new Set(["LAE-PUB-002", "LAE-PUB-003"]);

/** `LAE-PUB-004`: a draft of the bundle is not in the state that was checked (issue #214). */
const DRAFT_CHANGED = "LAE-PUB-004";

const NO_TICKS: ReadonlySet<string> = new Set();

/** Something that belongs to one check of the draft (one `DraftReview`) and to no other. */
interface OfReview<T> {
  of: DraftReview | undefined;
  value: T;
}

/** The record's own diagnostics, then those of each new record it refers to, by record id. */
function reviewDiagnostics(data: DraftReview | undefined): BundleDiagnostic[] {
  if (data === undefined) {
    return [];
  }
  const own = data.diagnostics.map((diagnostic) => ({ recordId: null, diagnostic }));
  const stubs = Object.keys(data.stubs)
    .sort()
    .flatMap((id) =>
      (data.stubs[id]?.items ?? []).map((diagnostic) => ({ recordId: id, diagnostic })),
    );
  return [...own, ...stubs];
}

interface PublishDialogProps {
  recordId: string;
  recordUri: string;
  profile: UiProfile | null;
  /** The projected draft now, to place the dialog's findings in the form. */
  snapshot: () => JsonObject;
  /** Resolves when the server has this editor's edits (`RecordSession.whenSaved`). */
  whenSaved: () => Promise<void>;
  onClose: () => void;
  onPublished: (result: PublishResult) => void;
  /** Close the dialog and move to a slot of the form. */
  onJump: (slotId: string) => void;
}

/**
 * The Publish dialog (Step 1.19; spec §4.1, contracts 1.10 and 1.10b). Opening it validates the
 * live draft on the server, as publish will (with the new records it refers to), and fetches its
 * semantic diff (`POST …/draft/validate`, `POST …/draft/diff`). Every check first waits until the
 * server has saved this editor's own edits; if it cannot confirm that, there is no check, and so
 * no publish without them (issue #326).
 *
 * - The changes since the published version are listed by kind (`diff/ChangeList.tsx`).
 * - Violations, the record's and those of the new records it refers to (validate's `stubs`), are
 *   listed with a way to the record's own fields; Publish stays disabled while any exists.
 * - Every warning has its own checkbox; Publish stays disabled until each is ticked, and exactly
 *   the ticked warnings are sent as `accepted_warnings` (a warning of a new record the draft
 *   refers to with that record's id). Warnings never shown cannot be accepted.
 * - The publish sends the `draft_states` of the check on screen, unchanged. Ticks belong to one
 *   check: every new check clears them, so a warning is accepted only while it was shown.
 * - The answers of the publish request are handled by code: `LAE-PUB-002` and `-003` add the
 *   warnings and violations they name to the review; `LAE-PUB-004` (a draft is not in the state
 *   that was checked: someone changed it) checks again at once, says so once the new check is
 *   on screen, and waits for every warning to be ticked again and a new press of Publish. The
 *   check that was refused is never shown again as if it were current: until a new one has
 *   loaded (or if it fails, with a button to try again) its findings and ticks stay hidden.
 *   `LAE-PUB-006` (the draft is based on an older version: stale) and the others explain why
 *   nothing was published.
 */
export function PublishDialog({
  recordId,
  recordUri,
  profile,
  snapshot,
  whenSaved,
  onClose,
  onPublished,
  onJump,
}: PublishDialogProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const summaryId = useId();
  const review = useDraftReview(recordId, true, whenSaved);
  const publish = usePublish(recordId);
  const message = useDiagnosticMessage();
  const [summary, setSummary] = useState("");
  // Ticks, and the findings a refused publish added, belong to the check they were given for.
  const [ticks, setTicks] = useState<OfReview<ReadonlySet<string>>>({
    of: undefined,
    value: NO_TICKS,
  });
  const [reportedFor, setReported] = useState<OfReview<BundleDiagnostic[]>>({
    of: undefined,
    value: [],
  });
  // The check a LAE-PUB-004 refused: Publish waits for a new one.
  const [refusedCheck, setRefusedCheck] = useState<DraftReview | undefined>(undefined);
  const [document, setDocument] = useState<JsonObject>({});
  // Escape must not close the dialog while a publish is under way: its answer is handled here.
  const pending = useRef(false);
  pending.current = publish.isPending;

  useEffect(() => {
    const dialog = ref.current;
    if (dialog === null) {
      return undefined;
    }
    if (!dialog.open) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    }
    const cancel = (event: Event) => {
      event.preventDefault();
      if (!pending.current) {
        onClose();
      }
    };
    dialog.addEventListener("cancel", cancel);
    return () => dialog.removeEventListener("cancel", cancel);
  }, [onClose]);

  // The findings' pointers are into the draft as it was checked.
  const reviewedAt = review.dataUpdatedAt;
  useEffect(() => {
    if (reviewedAt > 0) {
      setDocument(snapshot());
    }
  }, [reviewedAt, snapshot]);

  const current = review.data;
  const checked: BundleDiagnostic[] = useMemo(() => reviewDiagnostics(current), [current]);
  const accepted = ticks.of === current ? ticks.value : NO_TICKS;
  const reported = reportedFor.of === current ? reportedFor.value : [];
  const all = unique([...checked, ...reported]);
  const violations = all.filter((item) => item.diagnostic.severity === "violation");
  const warnings = all.filter((item) => item.diagnostic.severity === "warning");
  const unaccepted = warnings.filter((item) => !accepted.has(warningKey(item)));
  /** The name the checked draft gives what a finding of this record points at. */
  const nameOf = ({ recordId: owner, diagnostic }: BundleDiagnostic): string | null =>
    owner === null ? nameAt(document, diagnostic.path) : null;
  const located = (items: BundleDiagnostic[]): LocatedDiagnostic[] =>
    items.map(({ recordId: owner, diagnostic }) => ({
      diagnostic,
      recordId: owner,
      slot:
        owner === null && profile !== null
          ? slotForDiagnostic(profile, document, diagnostic)
          : null,
      name: nameOf({ recordId: owner, diagnostic }),
    }));

  const submit = () => {
    if (current === undefined) {
      return;
    }
    const acceptedWarnings: AcceptedWarning[] = warnings
      .filter((item) => accepted.has(warningKey(item)))
      .map(({ recordId: owner, diagnostic }) => ({
        code: diagnostic.code,
        path: diagnostic.path,
        ...(owner === null ? {} : { record_id: owner }),
      }));
    publish.mutate(
      { summary, accepted_warnings: acceptedWarnings, draft_states: current.draftStates },
      {
        onSuccess: (result) => onPublished(result),
        onError: (error) => {
          if (!(error instanceof ApiError)) {
            return;
          }
          if (REVIEW_CODES.has(error.code)) {
            const found = bundleDiagnostics(error.params, recordId);
            setReported((before) => ({
              of: current,
              value: [...(before.of === current ? before.value : []), ...found],
            }));
          } else if (error.code === DRAFT_CHANGED) {
            // Check again at once; the new check clears every tick (contract 1.10b item 14).
            setRefusedCheck(current);
            void review.refetch();
          }
        },
      },
    );
  };

  const error = publish.error;
  const errorCode = error instanceof ApiError ? error.code : null;
  // A check that a LAE-PUB-004 refused describes a draft that no longer exists: it is not shown.
  const shown = current !== undefined && current !== refusedCheck && !review.isFetching;
  // "Checked again" is true only once the check that replaces the refused one is on screen.
  const checkedAgain = errorCode === DRAFT_CHANGED && shown && review.isSuccess;
  const canPublish =
    review.isSuccess &&
    shown &&
    violations.length === 0 &&
    unaccepted.length === 0 &&
    !publish.isPending;

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      className={`${DIALOG} max-w-3xl`}
      data-testid="publish-dialog"
    >
      <form
        className="flex flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (canPublish) {
            submit();
          }
        }}
      >
        <h2 id={titleId} className={SECTION_HEADING}>
          {t("editor:publish.title")}
        </h2>
        {review.isFetching && <p className="text-ink-muted">{t("editor:publish.loading")}</p>}
        {review.isError && !review.isFetching && (
          <div className="flex flex-col items-start gap-2">
            <p className={ERROR}>
              {review.error instanceof EditsNotSavedError
                ? t("editor:publish.not_saved")
                : review.error instanceof ApiError && review.error.code.startsWith("LAE-")
                  ? t(`errors:${review.error.code}`, review.error.params)
                  : t("editor:publish.load_failed")}
            </p>
            <button
              type="button"
              className={SECONDARY_BUTTON}
              onClick={() => void review.refetch()}
            >
              {t("editor:publish.check_again")}
            </button>
          </div>
        )}
        {shown && review.data !== undefined && (
          <>
            <section aria-labelledby={`${titleId}-changes`} className="flex flex-col gap-2">
              <h3 id={`${titleId}-changes`} className={PANEL_HEADING}>
                {t("editor:publish.changes", { count: review.data.diff.changes.length })}
              </h3>
              {review.data.diff.changes.length === 0 ? (
                <p className="text-ink-muted">{t("editor:publish.no_changes")}</p>
              ) : (
                <div className="max-h-72 overflow-auto">
                  <ChangeList
                    changes={review.data.diff.changes}
                    recordUri={recordUri}
                    profile={profile}
                  />
                </div>
              )}
            </section>
            {violations.length > 0 && (
              <section aria-labelledby={`${titleId}-errors`} className="flex flex-col gap-2">
                <h3 id={`${titleId}-errors`} className={PANEL_HEADING}>
                  {t("editor:publish.errors_heading")}
                </h3>
                <p className={HELP}>{t("editor:publish.blocked")}</p>
                <DiagnosticList items={located(violations)} onJump={onJump} />
              </section>
            )}
            {warnings.length > 0 && (
              <fieldset className="flex flex-col gap-2">
                <legend className={PANEL_HEADING}>{t("editor:publish.warnings_heading")}</legend>
                <p className={HELP}>{t("editor:publish.warnings_help")}</p>
                {warnings.map((item) => {
                  const key = warningKey(item);
                  return (
                    <label
                      key={key}
                      className="flex min-h-6 items-start gap-2 rounded-control border border-s-4 border-warning-line bg-warning-tint px-3 py-2 text-ink"
                    >
                      <input
                        type="checkbox"
                        className="mt-1 size-5 shrink-0"
                        checked={accepted.has(key)}
                        onChange={(event) => {
                          const next = new Set(accepted);
                          if (event.target.checked) {
                            next.add(key);
                          } else {
                            next.delete(key);
                          }
                          setTicks({ of: current, value: next });
                        }}
                      />
                      <span>
                        {item.recordId === null
                          ? t("editor:publish.accept", {
                              message: message(item.diagnostic, nameOf(item)),
                            })
                          : t("editor:publish.accept_other", {
                              message: message(item.diagnostic),
                              id: item.recordId,
                            })}
                      </span>
                    </label>
                  );
                })}
              </fieldset>
            )}
            <div className={FIELD}>
              <label htmlFor={summaryId} className={LABEL}>
                {t("editor:publish.summary")}
              </label>
              <textarea
                id={summaryId}
                className={TEXTAREA}
                rows={3}
                maxLength={SUMMARY_MAX_LENGTH}
                value={summary}
                onChange={(event) => setSummary(event.target.value)}
              />
            </div>
          </>
        )}
        {error !== null && (
          <div className="flex flex-col items-start gap-2" data-testid="publish-error">
            <p className={ERROR} role={errorCode === DRAFT_CHANGED ? "status" : undefined}>
              {checkedAgain
                ? t("editor:publish.checked_again")
                : errorCode !== null && errorCode.startsWith("LAE-")
                  ? t(`errors:${errorCode}`, (error as ApiError).params)
                  : t("editor:publish.failed")}
            </p>
          </div>
        )}
        {review.isSuccess && shown && violations.length === 0 && unaccepted.length > 0 && (
          <p className={HELP}>{t("editor:publish.confirm_warnings")}</p>
        )}
        <div className="flex gap-2">
          <button type="submit" className={PRIMARY_BUTTON} disabled={!canPublish}>
            {t(publish.isPending ? "editor:publish.publishing" : "editor:publish.submit")}
          </button>
          <button
            type="button"
            className={SECONDARY_BUTTON}
            disabled={publish.isPending}
            onClick={onClose}
          >
            {t("editor:publish.cancel")}
          </button>
        </div>
      </form>
    </dialog>
  );
}
