/**
 * What the references of a field stand for, when the well-known concepts of `WidgetEnv.known` do
 * not say it: the local "materials description" of a statement is AAT's, which only the concept's
 * record here says (contract 1.19c §3, place 25). The server is asked about the references that
 * need it, and about no other: most hold the address of a term itself.
 */
import { useMemo } from "react";

import { isInternalNodeIri } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { useEntityLabels } from "../vocab/useEntityLabels.ts";
import { useWidgetEnv } from "./environment.ts";
import type { Reference } from "./vocab.ts";

/** What {@link useKnownAddresses} returns. */
export interface KnownAddresses {
  known: EquivalentsOf;
  /** False while the server is being asked: what is not recognised yet may be so then. */
  settled: boolean;
}

/** `placed`: whether what is known already is enough for a reference, so that it is not asked. */
export function useKnownAddresses(
  references: readonly Reference[],
  placed: (reference: Reference, known: EquivalentsOf) => boolean,
): KnownAddresses {
  const env = useWidgetEnv();
  const recordUri = String(recordMap(env.doc).get("id") ?? "");
  const unplaced = references
    .filter((reference) => !isInternalNodeIri(reference.id, recordUri))
    .filter((reference) => !placed(reference, env.known))
    .map(({ id }) => id);
  // The list is a new one at every render; its text is not.
  const key = JSON.stringify(unplaced);
  const asked = useMemo(() => JSON.parse(key) as string[], [key]);
  const labels = useEntityLabels(asked);
  const { known: recognised } = env;
  const known = useMemo<EquivalentsOf>(
    () => (uri) => labels.facts.get(uri)?.equivalents ?? recognised(uri),
    [labels.facts, recognised],
  );
  return { known, settled: labels.isError || asked.every((uri) => labels.known.has(uri)) };
}
