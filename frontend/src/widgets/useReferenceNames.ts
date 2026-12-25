/**
 * What to call the references of a record, and what is known about them.
 *
 * The name is the one of `referenceLabel` (`vocab.ts`). A reference that has none there (an
 * outside URI, or one pasted or added by someone else since the record was loaded) is looked up
 * among the entities the server knows; only when the server has answered that it does not have it
 * is it called unknown. Its address is then its name. Something described in the record itself
 * (it has an internal node IRI, which is never shown) goes by its own name or its class.
 */
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import { nameFrom } from "../crdt/displayLabel.ts";
import { isInternalNodeIri } from "../crdt/hydrate.ts";
import { ENGLISH } from "../crdt/languageOrder.ts";
import { recordMap } from "../crdt/project.ts";
import { type EntityLabels, useEntityLabels } from "../vocab/useEntityLabels.ts";
import { useKnownConcepts } from "../vocab/useRecognisedConcepts.ts";
import { useWidgetEnv } from "./environment.ts";
import { localRecordId } from "./exhibition.ts";
import { type Reference, referenceLabel } from "./vocab.ts";

/** What is known about a reference. */
export type ReferenceStatus =
  /** It has a label. */
  | "named"
  /** It is described in this record, not a record or entity of its own. */
  | "embedded"
  /** Its label is being looked up, or could not be. */
  | "unsettled"
  /** An outside URI this installation knows nothing about. */
  | "unknown"
  /** The address of a record here that is not published (deleted, or still a draft). */
  | "unpublished";

/** How one reference is shown. */
export interface ReferenceName {
  name: string;
  status: ReferenceStatus;
  /** Its address, or `null` for something described in the record itself. */
  uri: string | null;
}

/**
 * A function that names each of `references` (memoize the list). `labels`: what the server knows
 * about them, if the caller has asked already.
 */
export function useReferenceNames(
  references: readonly Reference[],
  labels: EntityLabels | null = null,
): (reference: Reference) => ReferenceName {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const order = useLanguageOrder();
  const known = useKnownConcepts();
  const root = recordMap(env.doc).get("id");
  const recordUri = typeof root === "string" ? root : "";

  const embedded = (reference: Reference) =>
    recordUri !== "" && isInternalNodeIri(reference.id, recordUri);
  const given = (reference: Reference): string | null => {
    const label = referenceLabel(reference, env.bundle, env.refLabels, order);
    return label === reference.id || label === "" ? null : label;
  };
  const missing = (labels === null ? references : [])
    .filter((reference) => !embedded(reference) && given(reference) === null)
    .map((reference) => reference.id);
  // The list is a new one at every render; its text is not.
  const key = JSON.stringify(missing);
  const asked = useEntityLabels(useMemo(() => JSON.parse(key) as string[], [key]));
  const lookup = labels ?? asked;

  return (reference) => {
    const label = given(reference);
    if (embedded(reference)) {
      const cls = reference.type ?? "";
      const name =
        label ??
        nameFrom(reference.names, { order, labelLanguage: ENGLISH, known }) ??
        reference.embeddedName ??
        t("widgets.reference.unnamed", { class: t(`classes.${cls}`, { defaultValue: cls }) });
      return { name, status: "embedded", uri: null };
    }
    const uri = reference.id;
    const found = label ?? lookup.facts.get(uri)?.label ?? "";
    if (found !== "") {
      return { name: found, status: "named", uri };
    }
    if (lookup.isError || !lookup.known.has(uri)) {
      return { name: uri, status: "unsettled", uri };
    }
    const local = localRecordId(uri, recordUri) !== null;
    return { name: uri, status: local ? "unpublished" : "unknown", uri };
  };
}
