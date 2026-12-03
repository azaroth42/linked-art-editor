/**
 * Comment anchors (Step 2.9): a widget entry with a node IRI renders it as `data-anchor-iri`,
 * and, where the editor offers comments ({@link CommentAnchorContext}), a "Comment on …" button
 * that starts a thread on that node in the editor's Comments panel.
 */
import { createContext, useContext } from "react";
import { useTranslation } from "react-i18next";

import { SMALL_BUTTON } from "./styles.ts";

export interface CommentAnchors {
  /** Start a new thread on `anchorIri`; `name` is the entry's accessible name. */
  start: (anchorIri: string, name: string) => void;
}

/** Provided by the editor to users who may comment; `null` elsewhere (no button). */
export const CommentAnchorContext = createContext<CommentAnchors | null>(null);

/** The node IRI of an entry, if it has one (`id` of the node). */
export function anchorOf(value: unknown): string | undefined {
  return typeof value === "string" && value !== "" ? value : undefined;
}

/** "Comment on {name}" for the entry whose node IRI is `anchorIri`. */
export function CommentOnButton({ anchorIri, name }: { anchorIri?: string; name: string }) {
  const { t } = useTranslation("editor");
  const anchors = useContext(CommentAnchorContext);
  if (anchors === null || anchorIri === undefined) {
    return null;
  }
  return (
    <button type="button" className={SMALL_BUTTON} onClick={() => anchors.start(anchorIri, name)}>
      {t("comments.comment_on", { name })}
    </button>
  );
}
