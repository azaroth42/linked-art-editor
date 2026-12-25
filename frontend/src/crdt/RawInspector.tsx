import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import { CARD, PANEL_HEADING, SECONDARY_BUTTON } from "../app/styles.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { applyJsonEdit, FixedKeyError } from "./applyJson.ts";
import { projectDraft } from "./derivedLabel.ts";
import { canonicalJson, isObject, type JsonObject, ProjectionError } from "./rules.ts";

/** The inspector re-projects the document at most this often (milliseconds). */
export const REFRESH_INTERVAL = 1000;

type View = { json: string } | { error: string };

function view(doc: Y.Doc, labelLanguage: string, known: EquivalentsOf): View {
  try {
    return { json: canonicalJson(projectDraft(doc, labelLanguage, known), 2) };
  } catch (error) {
    if (error instanceof ProjectionError) {
      return { error: error.code };
    }
    throw error;
  }
}

/** What is being edited: the JSON the editor started from and the text as typed. */
interface Editing {
  before: JsonObject;
  text: string;
  error: string | null;
}

/**
 * Drawer with the draft's projected JSON-LD (the TypeScript `project()` mirror with the root
 * `_label` derived in `labelLanguage`, `projectDraft`; internal node IRIs kept, keys sorted),
 * refreshed at most once per {@link REFRESH_INTERVAL}. Mounted only while open, so a closed
 * inspector costs nothing.
 *
 * With an `origin` (the editor may write), "Edit JSON-LD" turns the view into a text area; "Apply
 * changes" writes the difference between the JSON it started from and the edited text into the
 * shared draft (`applyJsonEdit`: top-level properties, one undo step), "Cancel" drops it. Power
 * users add or remove values no widget offers this way (Step 2.3), for example an unbound
 * classification, which then shows under Other Classifications.
 */
export function RawInspector({
  doc,
  id,
  labelLanguage,
  known,
  origin = null,
}: {
  doc: Y.Doc;
  id: string;
  /** The record's label language (`EditorRecord.labelLanguage`). */
  labelLanguage: string;
  /** What the concept records here state (`useRecognisedConcepts`). */
  known: EquivalentsOf;
  /** `RecordSession.localOrigin` when the user may edit; `null`: read-only. */
  origin?: object | null;
}) {
  const { t } = useTranslation(["editor", "errors"]);
  const editorId = useId();
  const helpId = useId();
  const errorId = useId();
  const [current, setCurrent] = useState<View>(() => view(doc, labelLanguage, known));
  const [editing, setEditing] = useState<Editing | null>(null);

  useEffect(() => {
    let last = Date.now();
    let timer: ReturnType<typeof setTimeout> | null = null;
    const refresh = () => {
      timer = null;
      last = Date.now();
      setCurrent(view(doc, labelLanguage, known));
    };
    const onUpdate = () => {
      if (timer === null) {
        timer = setTimeout(refresh, Math.max(0, REFRESH_INTERVAL - (Date.now() - last)));
      }
    };
    setCurrent(view(doc, labelLanguage, known));
    doc.on("update", onUpdate);
    return () => {
      doc.off("update", onUpdate);
      if (timer !== null) {
        clearTimeout(timer);
      }
    };
  }, [doc, labelLanguage, known]);

  // Without the right to edit, an open editor closes.
  useEffect(() => {
    if (origin === null) {
      setEditing(null);
    }
  }, [origin]);

  // The edit is relative to the JSON the user saw.
  const startEditing = (json: string) => {
    setEditing({ before: JSON.parse(json) as JsonObject, text: json, error: null });
  };

  const apply = () => {
    if (editing === null || origin === null) {
      return;
    }
    let after: unknown;
    try {
      after = JSON.parse(editing.text);
    } catch {
      setEditing({ ...editing, error: t("editor:raw_inspector.invalid_json") });
      return;
    }
    if (!isObject(after)) {
      setEditing({ ...editing, error: t("editor:raw_inspector.not_object") });
      return;
    }
    try {
      applyJsonEdit(doc, editing.before, after, origin);
    } catch (error) {
      if (error instanceof FixedKeyError) {
        setEditing({ ...editing, error: t("editor:raw_inspector.fixed_key", { key: error.key }) });
        return;
      }
      if (error instanceof ProjectionError) {
        setEditing({
          ...editing,
          error: t("editor:raw_inspector.rejected", { message: t(`errors:${error.code}`) }),
        });
        return;
      }
      throw error;
    }
    setEditing(null);
    setCurrent(view(doc, labelLanguage, known));
  };

  let body;
  if (editing !== null) {
    body = (
      <div className="flex flex-col gap-2">
        <label htmlFor={editorId} className="text-sm font-medium text-ink">
          {t("editor:raw_inspector.editor_label")}
        </label>
        <p id={helpId} className="text-sm text-ink-muted">
          {t("editor:raw_inspector.editor_help")}
        </p>
        <textarea
          id={editorId}
          data-testid="raw-jsonld-editor"
          className="min-h-96 w-full rounded-control border border-line-strong bg-surface p-2 font-mono text-sm text-ink"
          spellCheck={false}
          value={editing.text}
          aria-describedby={editing.error === null ? helpId : `${helpId} ${errorId}`}
          aria-invalid={editing.error !== null}
          onChange={(event) => setEditing({ ...editing, text: event.target.value, error: null })}
        />
        {editing.error !== null && (
          <p id={errorId} className="text-sm text-danger">
            {editing.error}
          </p>
        )}
        <div className="flex flex-wrap gap-2">
          <button type="button" className={SECONDARY_BUTTON} onClick={apply}>
            {t("editor:raw_inspector.apply")}
          </button>
          <button type="button" className={SECONDARY_BUTTON} onClick={() => setEditing(null)}>
            {t("editor:raw_inspector.cancel")}
          </button>
        </div>
      </div>
    );
  } else if ("json" in current) {
    body = (
      <>
        <pre
          // A scrollable region must be reachable by keyboard (WCAG 2.1.1, axe
          // scrollable-region-focusable).
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
          tabIndex={0}
          data-testid="raw-jsonld"
          className="max-h-96 overflow-auto text-sm whitespace-pre text-ink"
        >
          {current.json}
        </pre>
        {origin !== null && (
          <div className="mt-2">
            <button
              type="button"
              className={SECONDARY_BUTTON}
              onClick={() => startEditing(current.json)}
            >
              {t("editor:raw_inspector.edit")}
            </button>
          </div>
        )}
      </>
    );
  } else {
    body = (
      <p className="text-danger">
        {t("editor:raw_inspector.error", { message: t(`errors:${current.error}`) })}
      </p>
    );
  }

  return (
    <section id={id} aria-labelledby={`${id}-title`} className={`${CARD} w-full`}>
      <h2 id={`${id}-title`} className={`mb-2 ${PANEL_HEADING}`}>
        {t("editor:raw_inspector.title")}
      </h2>
      {body}
    </section>
  );
}
