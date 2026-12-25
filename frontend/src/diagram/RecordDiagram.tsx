import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import type { UiProfile } from "../api/hooks/editing.ts";
import { SECONDARY_BUTTON, TOOL_PART, TOOL_PART_HEADING } from "../app/styles.ts";
import { projectDraft } from "../crdt/derivedLabel.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { focusSlotFrame } from "../editor/slotFocus.ts";
import { pointerSteps, slotForSteps } from "../editor/validation/locate.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { HELP, PILL } from "../widgets/styles.ts";
import { DiagramTable } from "./DiagramTable.tsx";
import { renderMermaid, svgFile } from "./renderMermaid.ts";
import {
  buildDiagram,
  type DiagramMode,
  type DiagramModel,
  type DiagramNode,
  modelToMermaid,
} from "./toMermaid.ts";

/** The diagram follows the draft this long after the last change (milliseconds). */
export const DIAGRAM_DELAY = 300;

type View = "diagram" | "table";
const MODES: readonly DiagramMode[] = ["conceptual", "full"];
const VIEWS: readonly View[] = ["diagram", "table"];

/** The projected draft, or `null` when it cannot be projected right now. */
function snapshot(doc: Y.Doc, labelLanguage: string, known: EquivalentsOf): JsonObject | null {
  try {
    return projectDraft(doc, labelLanguage, known);
  } catch {
    return null;
  }
}

/** The form element that shows `iri` (`data-anchor-iri`), outside the diagram itself. */
function anchorElement(iri: string): HTMLElement | null {
  const element = document.querySelector(`[data-anchor-iri="${CSS.escape(iri)}"]`);
  return element instanceof HTMLElement ? element : null;
}

interface RecordDiagramProps {
  /** The record id: names the downloaded file. */
  recordId: string;
  doc: Y.Doc;
  /** The record's label language: the diagram shows the draft as `projectDraft` does. */
  labelLanguage: string;
  /** What the concept records here state (`useRecognisedConcepts`). */
  known: EquivalentsOf;
  /** The draft is loaded (synced): before that the document is empty. */
  ready: boolean;
  profile: UiProfile | null;
  /** Move to a slot of the form. */
  onJump: (slotId: string) => void;
}

/**
 * The record diagram drawer (Step 2.13; spec §6.6 "Single-Record Mermaid Diagramming", §6.9).
 *
 * Collapsed until opened; `mermaid` is loaded only then. Open, it draws the live draft with
 * `toMermaid` and draws it again {@link DIAGRAM_DELAY} after the last change of anyone's. The
 * Conceptual view hides names and identifiers; the Full view shows every node and its literals.
 *
 * - **Go to the form.** Clicking a drawn node, or "Show in form" in the table, goes to the form
 *   entry of that node: the entry that shows its IRI (`data-anchor-iri`), else the slot its JSON
 *   path belongs to (as a diagnostic's "Go to"), else the nearest enclosing node that the form
 *   shows, up to the record.
 * - **Copy Markdown** copies a fenced ` ```mermaid ` block; **Download SVG** saves the drawing,
 *   whose `<title>` and `<desc>` name the record and say what is drawn.
 * - **Table** is the accessible equivalent of the drawing (keyboard, screen readers): every
 *   node, with the same go-to-form buttons.
 * - A large record is drawn cut to `MAX_NODES` nodes, and says so; the table lists all.
 */
export function RecordDiagram({
  recordId,
  doc,
  labelLanguage,
  known,
  ready,
  profile,
  onJump,
}: RecordDiagramProps) {
  const { t } = useTranslation("graph");
  const headingId = useId();
  const bodyId = useId();
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<DiagramMode>("conceptual");
  const [view, setView] = useState<View>("diagram");
  const [document_, setDocument] = useState<JsonObject | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [failed, setFailed] = useState(false);
  const [copied, setCopied] = useState<"done" | "failed" | null>(null);
  const frame = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement | null>(null);

  // Follow the draft while open: now, then DIAGRAM_DELAY after the last change.
  useEffect(() => {
    if (!open || !ready) {
      return undefined;
    }
    let timer: ReturnType<typeof setTimeout> | null = null;
    setDocument(snapshot(doc, labelLanguage, known));
    const onUpdate = () => {
      if (timer !== null) {
        clearTimeout(timer);
      }
      timer = setTimeout(() => {
        timer = null;
        setDocument(snapshot(doc, labelLanguage, known));
      }, DIAGRAM_DELAY);
    };
    doc.on("update", onUpdate);
    return () => {
      doc.off("update", onUpdate);
      if (timer !== null) {
        clearTimeout(timer);
      }
    };
  }, [open, ready, doc, labelLanguage, known]);

  const model = useMemo<DiagramModel | null>(
    () => (document_ === null ? null : buildDiagram(document_, mode)),
    [document_, mode],
  );
  const text = useMemo(() => (model === null ? null : modelToMermaid(model)), [model]);
  const fullModel = useMemo<DiagramModel | null>(
    () => (document_ === null || view !== "table" ? null : buildDiagram(document_, mode, Infinity)),
    [document_, mode, view],
  );
  const recordLabel = model?.nodes[0]?.label ?? recordId;

  const show = useCallback(
    (node: DiagramNode, nodes: readonly DiagramNode[]) => {
      const exact = node.anchorIri === null ? null : anchorElement(node.anchorIri);
      if (exact !== null && node.parent !== null) {
        focusSlotFrame(exact);
        return;
      }
      if (profile !== null && document_ !== null) {
        const slot = slotForSteps(profile, pointerSteps(document_, node.pointer));
        if (slot !== null) {
          onJump(slot.id);
          return;
        }
      }
      const byAlias = new Map(nodes.map((item) => [item.alias, item]));
      for (let current: DiagramNode | undefined = node; current !== undefined;) {
        const element = current.anchorIri === null ? null : anchorElement(current.anchorIri);
        if (element !== null) {
          focusSlotFrame(element);
          return;
        }
        current = current.parent === null ? undefined : byAlias.get(current.parent);
      }
    },
    [profile, document_, onJump],
  );

  // A drawn node's click goes through these, so a new draft state needs no new drawing.
  const latest = useRef({ show, model });
  useEffect(() => {
    latest.current = { show, model };
  }, [show, model]);

  // Draw the text when it changes (the drawing view only).
  const title = t("diagram.svg_title", { label: recordLabel });
  const description =
    model === null
      ? ""
      : t(mode === "conceptual" ? "diagram.svg_desc_conceptual" : "diagram.svg_desc_full", {
          nodes: model.nodes.length,
          links: model.edges.length,
        });
  useEffect(() => {
    if (!open || view !== "diagram") {
      svg.current = null; // its frame is gone; opened again, it is drawn afresh
      return undefined;
    }
    if (text === null) {
      return undefined;
    }
    let current = true;
    // "Drawing…" before the first drawing only: a redraw replaces the drawing when it is ready.
    if (svg.current === null) {
      setDrawing(true);
    }
    renderMermaid(text, { title, description }).then(
      (element) => {
        if (!current) {
          return;
        }
        for (const group of element.querySelectorAll<SVGGElement>("[data-diagram-node]")) {
          group.style.cursor = "pointer";
          group.addEventListener("click", () => {
            const nodes = latest.current.model?.nodes ?? [];
            const node = nodes.find((item) => item.alias === group.dataset.diagramNode);
            if (node !== undefined) {
              latest.current.show(node, nodes);
            }
          });
        }
        svg.current = element;
        frame.current?.replaceChildren(element);
        setFailed(false);
        setDrawing(false);
      },
      () => {
        if (current) {
          svg.current = null;
          frame.current?.replaceChildren();
          setFailed(true);
          setDrawing(false);
        }
      },
    );
    return () => {
      current = false;
    };
  }, [open, view, text, title, description]);

  useEffect(() => {
    setCopied(null);
  }, [text]);

  const copy = async () => {
    if (text === null) {
      return;
    }
    try {
      await navigator.clipboard.writeText(`\`\`\`mermaid\n${text}\`\`\`\n`);
      setCopied("done");
    } catch {
      setCopied("failed");
    }
  };

  const download = () => {
    if (svg.current === null) {
      return;
    }
    const url = URL.createObjectURL(svgFile(svg.current));
    const link = document.createElement("a");
    link.href = url;
    link.download = `${recordId}-${mode}.svg`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  };

  const cut = model !== null && model.total > model.nodes.length;

  return (
    <aside
      aria-labelledby={headingId}
      className={TOOL_PART}
      data-testid="diagram-drawer"
      data-open={open || undefined}
    >
      <div className="flex flex-wrap items-center gap-3">
        <h3 id={headingId} className={TOOL_PART_HEADING}>
          {t("diagram.title")}
        </h3>
        <button
          type="button"
          className={SECONDARY_BUTTON}
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen((value) => !value)}
        >
          {t(open ? "diagram.hide" : "diagram.show_drawer")}
        </button>
      </div>
      <div id={bodyId} hidden={!open} className="flex flex-col gap-3">
        {open && (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <div role="group" aria-label={t("diagram.mode")} className="flex gap-1">
                {MODES.map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={PILL}
                    aria-pressed={mode === value}
                    onClick={() => setMode(value)}
                  >
                    {t(`diagram.mode_${value}`)}
                  </button>
                ))}
              </div>
              <div role="group" aria-label={t("diagram.view")} className="flex gap-1">
                {VIEWS.map((value) => (
                  <button
                    key={value}
                    type="button"
                    className={PILL}
                    aria-pressed={view === value}
                    onClick={() => setView(value)}
                  >
                    {t(`diagram.view_${value}`)}
                  </button>
                ))}
              </div>
              <button
                type="button"
                className={SECONDARY_BUTTON}
                disabled={text === null}
                onClick={() => void copy()}
              >
                {t(copied === "done" ? "diagram.copied" : "diagram.copy")}
              </button>
              <button
                type="button"
                className={SECONDARY_BUTTON}
                disabled={view !== "diagram" || drawing || failed || text === null}
                onClick={download}
              >
                {t("diagram.download")}
              </button>
            </div>
            <p className={HELP}>{t("diagram.help")}</p>
            {copied === "failed" && (
              <p className="text-sm text-danger">{t("diagram.copy_failed")}</p>
            )}
            {cut && (
              <p className={HELP} data-testid="diagram-cut">
                {t("diagram.cut", { shown: model.nodes.length, total: model.total })}
              </p>
            )}
            {document_ === null && <p className={HELP}>{t("diagram.unavailable")}</p>}
            {view === "diagram" && (
              <>
                {drawing && <p className={HELP}>{t("diagram.drawing")}</p>}
                {failed && <p className="text-sm text-danger">{t("diagram.failed")}</p>}
                <div
                  ref={frame}
                  // A scrollable region must be reachable by keyboard (WCAG 2.1.1, axe
                  // scrollable-region-focusable).
                  // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
                  tabIndex={0}
                  role="region"
                  aria-label={t("diagram.frame")}
                  className="max-h-[70vh] w-full overflow-auto rounded-control border border-line bg-surface"
                  data-testid="diagram-frame"
                />
              </>
            )}
            {view === "table" && fullModel !== null && (
              <DiagramTable model={fullModel} onShow={(node) => show(node, fullModel.nodes)} />
            )}
          </>
        )}
      </div>
    </aside>
  );
}
