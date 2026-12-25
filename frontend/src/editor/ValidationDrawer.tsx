import { useEffect, useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { ApiError } from "../api/client.ts";
import type { UiProfile } from "../api/hooks/editing.ts";
import { type Diagnostic, useRecordSchema, validateDraft } from "../api/hooks/publishing.ts";
import { SECONDARY_BUTTON, TOOL_PART, TOOL_PART_HEADING } from "../app/styles.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { projectDraft } from "../crdt/derivedLabel.ts";
import { type JsonObject, ProjectionError } from "../crdt/rules.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { hasProvenanceType, PROVENANCE_ACTIVITY } from "../widgets/provenance.ts";
import { HELP } from "../widgets/styles.ts";
import { DiagnosticList, type LocatedDiagnostic } from "./validation/DiagnosticList.tsx";
import { nameAt, slotForDiagnostic } from "./validation/locate.ts";
import { checkSchema, compileSchemaCheck, type SchemaCheck } from "./validation/schemaCheck.ts";

/** The browser's schema check runs this long after the last change (milliseconds). */
export const LIVE_CHECK_DELAY = 500;

/** The types that choose a record's schema: none, or Provenance Activity (issue #209). */
const NO_TYPES: readonly string[] = [];
const PROVENANCE_TYPES: readonly string[] = [PROVENANCE_ACTIVITY];

const SEVERITY_ORDER: Record<Diagnostic["severity"], number> = {
  violation: 0,
  warning: 1,
  info: 2,
};

/** Diagnostics and the projected draft they were found in (their pointers point into it). */
interface Findings {
  items: Diagnostic[];
  document: JsonObject;
  /**
   * The server's findings in the new records the draft refers to, by record id (validate's
   * `stubs`, issue #214). Their pointers are into those records, not this draft.
   */
  stubs?: Record<string, Diagnostic[]>;
}

/** Counts of a validation result, for its announced summary. */
export function countSeverities(items: readonly Diagnostic[]) {
  return {
    violations: items.filter((item) => item.severity === "violation").length,
    warnings: items.filter((item) => item.severity === "warning").length,
    infos: items.filter((item) => item.severity === "info").length,
  };
}

/** Every diagnostic of a server answer: the record's own, then each new record's, by id. */
export function allServerItems(findings: Findings): Diagnostic[] {
  const stubs = findings.stubs ?? {};
  return [
    ...findings.items,
    ...Object.keys(stubs)
      .sort()
      .flatMap((id) => stubs[id] ?? []),
  ];
}

/**
 * The findings to list: the browser's schema findings (always current) and the last server
 * result. While the browser check works, the server's own `LAE-SCHEMA-*` findings are left out:
 * they are the same check on an older state of the draft. The server's findings in new records
 * the draft refers to are listed with their record and without a way to a field (the form
 * edits this record only).
 */
export function mergeFindings(
  live: Findings | null,
  server: Findings | null,
  profile: UiProfile | null,
): LocatedDiagnostic[] {
  const located: (LocatedDiagnostic & { order: number })[] = [];
  const add = (findings: Findings, keep: (item: Diagnostic) => boolean) => {
    for (const diagnostic of findings.items.filter(keep)) {
      located.push({
        diagnostic,
        slot: profile === null ? null : slotForDiagnostic(profile, findings.document, diagnostic),
        recordId: null,
        name: nameAt(findings.document, diagnostic.path),
        order: located.length,
      });
    }
  };
  if (live !== null) {
    add(live, () => true);
  }
  if (server !== null) {
    add(server, (item) => live === null || !item.code.startsWith("LAE-SCHEMA-"));
    const stubs = server.stubs ?? {};
    for (const id of Object.keys(stubs).sort()) {
      for (const diagnostic of stubs[id] ?? []) {
        located.push({ diagnostic, slot: null, recordId: id, order: located.length });
      }
    }
  }
  const seen = new Set<string>();
  return located
    .sort(
      (a, b) =>
        SEVERITY_ORDER[a.diagnostic.severity] - SEVERITY_ORDER[b.diagnostic.severity] ||
        a.order - b.order,
    )
    .filter(({ diagnostic, recordId }) => {
      const key = JSON.stringify([recordId, diagnostic.code, diagnostic.path]);
      if (seen.has(key)) {
        return false;
      }
      seen.add(key);
      return true;
    })
    .map(({ diagnostic, slot, recordId, name }) => ({ diagnostic, slot, recordId, name }));
}

type Live = { findings: Findings } | { error: string } | null;

function checkNow(
  doc: Y.Doc,
  check: SchemaCheck,
  labelLanguage: string,
  known: EquivalentsOf,
): Live {
  try {
    const document = projectDraft(doc, labelLanguage, known);
    return { findings: { items: checkSchema(check, document), document } };
  } catch (error) {
    if (error instanceof ProjectionError) {
      return { error: error.code };
    }
    throw error;
  }
}

interface ValidationDrawerProps {
  recordId: string;
  recordClass: string | null;
  doc: Y.Doc;
  /**
   * The record's label language (`EditorRecord.labelLanguage`): the draft is checked with its
   * root `_label` derived in it (`projectDraft`), as the server's snapshot is.
   */
  labelLanguage: string;
  /** What the concept records here state (`useRecognisedConcepts`). */
  known: EquivalentsOf;
  profile: UiProfile | null;
  /** The draft is loaded (synced): before that the document is empty. */
  ready: boolean;
  /** Move to a slot of the form. */
  onJump: (slotId: string) => void;
  /** Announce a validation summary in the page's live region. */
  onAnnounce: (message: string) => void;
  /** Told how many errors and warnings are listed, whenever that changes (issue #392). */
  onCounts?: ((counts: { violations: number; warnings: number }) => void) | null;
}

/**
 * The validation drawer (Step 1.19; spec §5, "Soft Warnings … surfaced in a validation drawer").
 *
 * - While the user types, the draft is checked against its class's JSON Schema in the browser
 *   (`schemaCheck.ts`), {@link LIVE_CHECK_DELAY} after the last change of anyone's.
 * - "Validate" runs every check on the server (`POST /api/records/{id}/draft/validate`: schema,
 *   rules, SHACL, RDF) and announces the summary. The result is kept, and marked as out of date
 *   when the draft changes afterwards. The server checks the draft as publish will, with the new
 *   records it refers to; their findings are listed with the record they are in (issue #214).
 * - Messages are the `errors` namespace entries of the codes, with `params` (ICU). A finding
 *   about a field has a button that scrolls to the field and focuses it (`locate.ts`).
 */
export function ValidationDrawer({
  recordId,
  recordClass,
  doc,
  labelLanguage,
  known,
  profile,
  ready,
  onJump,
  onAnnounce,
  onCounts = null,
}: ValidationDrawerProps) {
  const { t } = useTranslation(["editor", "errors"]);
  const headingId = useId();
  const listId = useId();
  const [open, setOpen] = useState(true);
  // A provenance activity has its own schema (`provenance.json`, issue #209).
  const { json: types } = useYPath(doc, "classified_as");
  const provenance = recordClass === "Activity" && hasProvenanceType(types);
  const schema = useRecordSchema(recordClass, provenance ? PROVENANCE_TYPES : NO_TYPES);
  const check = useMemo<SchemaCheck | null>(() => {
    if (schema.data === undefined) {
      return null;
    }
    try {
      return compileSchemaCheck(schema.data);
    } catch {
      return null;
    }
  }, [schema.data]);
  const [live, setLive] = useState<Live>(null);
  const [server, setServer] = useState<Findings | null>(null);
  const [stale, setStale] = useState(false);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    if (!ready) {
      return undefined;
    }
    let timer: ReturnType<typeof setTimeout> | null = null;
    if (check !== null) {
      setLive(checkNow(doc, check, labelLanguage, known));
    }
    const onUpdate = () => {
      setStale(true);
      if (check === null) {
        return;
      }
      if (timer !== null) {
        clearTimeout(timer);
      }
      timer = setTimeout(() => {
        timer = null;
        setLive(checkNow(doc, check, labelLanguage, known));
      }, LIVE_CHECK_DELAY);
    };
    doc.on("update", onUpdate);
    return () => {
      doc.off("update", onUpdate);
      if (timer !== null) {
        clearTimeout(timer);
      }
    };
  }, [doc, check, ready, labelLanguage, known]);

  const validate = async () => {
    setPending(true);
    setFailure(null);
    let document: JsonObject;
    try {
      document = projectDraft(doc, labelLanguage, known);
    } catch {
      document = {};
    }
    setStale(false);
    try {
      const result = await validateDraft(recordId);
      const found: Findings = {
        items: result.items,
        document,
        stubs: Object.fromEntries(
          Object.entries(result.stubs).map(([id, diagnostics]) => [id, diagnostics.items]),
        ),
      };
      setServer(found);
      onAnnounce(t("editor:validation.summary", countSeverities(allServerItems(found))));
    } catch (error) {
      setFailure(
        error instanceof ApiError && error.code.startsWith("LAE-")
          ? t(`errors:${error.code}`, error.params)
          : t("editor:validation.failed"),
      );
    } finally {
      setPending(false);
    }
  };

  const liveFindings = live !== null && "findings" in live ? live.findings : null;
  const items = mergeFindings(liveFindings, server, profile);
  const counts = countSeverities(items.map((item) => item.diagnostic));
  const { violations, warnings } = counts;
  useEffect(() => {
    onCounts?.({ violations, warnings });
  }, [onCounts, violations, warnings]);

  return (
    <aside aria-labelledby={headingId} className={TOOL_PART} data-testid="validation-drawer">
      <div className="flex flex-wrap items-center gap-3">
        <h3 id={headingId} className={TOOL_PART_HEADING}>
          {t("editor:validation.title")}
        </h3>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((value) => !value)}
        >
          {t(open ? "editor:validation.hide" : "editor:validation.show", counts)}
        </button>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          disabled={!ready || pending}
          onClick={() => void validate()}
        >
          {t(pending ? "editor:validation.validating" : "editor:validation.validate")}
        </button>
      </div>
      <div id={listId} hidden={!open} className="flex flex-col gap-2">
        <p className={HELP}>{t("editor:validation.help")}</p>
        {schema.isError && (
          <p className={HELP}>
            {schema.error instanceof ApiError && schema.error.code.startsWith("LAE-")
              ? t(`errors:${schema.error.code}`, schema.error.params)
              : t("editor:validation.live_unavailable")}
          </p>
        )}
        {live !== null && "error" in live && (
          <p className={HELP}>
            {t("editor:validation.live_error", { message: t(`errors:${live.error}`) })}
          </p>
        )}
        {server !== null && stale && <p className={HELP}>{t("editor:validation.stale")}</p>}
        {failure !== null && <p className="text-sm text-danger">{failure}</p>}
        {items.length === 0 ? (
          <p className="text-ink-muted">
            {t(server === null ? "editor:validation.none_live" : "editor:validation.none")}
          </p>
        ) : (
          <DiagnosticList items={items} onJump={onJump} />
        )}
      </div>
    </aside>
  );
}
