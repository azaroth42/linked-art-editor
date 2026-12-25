/**
 * Which options of a picker a list already has (issue #359): `sameConcept.ts` over the references
 * the list holds and what `GET /api/vocab/entity-labels` says of their equivalents and of the
 * options'. The pickers show such an option, disabled, with the reason, rather than hide it.
 */
import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { NOTHING_KNOWN } from "../vocab/concepts.ts";
import { useEntityLabels } from "../vocab/useEntityLabels.ts";
import { findSame, isConceptList } from "./sameConcept.ts";
import { useReferenceNames } from "./useReferenceNames.ts";
import type { Reference } from "./vocab.ts";

/** What {@link useAlreadyGiven} returns. */
export interface AlreadyGiven {
  /** The value the list has that is the same as `uri`, or `null`. */
  find: (uri: string) => Reference | null;
  /** Why `uri` cannot be added ("already added as preferred terms"), or `null` if it can. */
  reason: (uri: string) => string | null;
  /**
   * Whether that is known: `false` while the equivalents are being fetched. When they cannot be
   * fetched only the same address counts, and validation reports the rest.
   */
  settled: (uri: string) => boolean;
}

/** A list with the same text as `uris` is the same list, whichever render made it. */
function useStable(uris: readonly string[]): string[] {
  const text = JSON.stringify(uris);
  return useMemo(() => JSON.parse(text) as string[], [text]);
}

/**
 * Compare options with `held`, the references of the list at `path` that a choice would be added
 * to (none for a field that holds one value: a choice replaces it). Nothing is fetched while the
 * list is empty, nor for a list where only the same address is a repeat.
 */
export function useAlreadyGiven(
  path: string,
  held: readonly Reference[],
  options: readonly string[],
): AlreadyGiven {
  const { t } = useTranslation("editor");
  const compared = held.length > 0 && isConceptList(path);
  // Two requests, so that the fields which offer the same terms share one for those.
  const values = useEntityLabels(useStable(compared ? held.map(({ id }) => id) : []));
  const terms = useEntityLabels(useStable(compared ? options : []));
  const nameOf = useReferenceNames(held, compared ? values : null);

  const equivalentsOf = compared
    ? (uri: string) => (values.facts.get(uri) ?? terms.facts.get(uri))?.equivalents ?? []
    : NOTHING_KNOWN;
  const find = (uri: string) => findSame(held, uri, equivalentsOf);
  return {
    find,
    reason: (uri) => {
      const same = find(uri);
      if (same === null) {
        return null;
      }
      return same.id === uri
        ? t("widgets.already.added")
        : t("widgets.already.added_as", { name: nameOf(same).name });
    },
    settled: (uri) =>
      !compared ||
      ((values.isError || held.every(({ id }) => values.known.has(id))) &&
        (terms.isError || terms.known.has(uri))),
  };
}
