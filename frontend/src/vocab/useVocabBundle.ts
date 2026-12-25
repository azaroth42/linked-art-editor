/**
 * The Value Set bundle (`GET /api/vocab/bundle`) and how a classification is routed to the card
 * of the Value Set that contains it (Phase 2 Step 2.3; spec §7.2; ADR-0040, ADR-0041).
 *
 * **Routing.** `routeClassification(cls, uri, entityLabel)` looks at the Value Sets bound to
 * `(cls, path)` (`classified_as` unless told otherwise), in card order, and returns the id of
 * the first one that contains `uri`, else `null` ("Other Classifications", decision C5). It
 * asks, in this order, over all the candidates each time:
 *
 * Everything is asked of every address the value stands for (`concepts.ts`; contract 1.19c §3,
 * place 24): its own, and the `equivalents` that the reference and the concept's record state. The
 * local copy of a term goes to the card of the term.
 *
 * 1. **Membership**: the set is one of the hydrated label's `vocab_ids` (`entity_labels`, which
 *    `GET /api/vocab/entity-labels` serves): the materialized membership of enumerated and rule
 *    sets alike.
 * 2. **Term lists**: `uri` is one of the set's terms in the bundle (every term of an enumerated
 *    set, the pinned shortlist of a rule set). This covers terms that have no `entity_labels`
 *    row yet.
 * 3. **Metatypes**: for a rule set, one of the label's `metatype_uris` (with the metatypes the
 *    draft states inline on the reference) is one of the rule's, and no address is excluded.
 *    This is how Step 2.2's validation claims a value for a rule set (ADR-0040 items 3–4), so a
 *    value the validation flags for a Value Set is shown on that set's card.
 * 4. **The path claims every value** (`claimsEveryValue`, ADR-0048): when the path has a single
 *    binding (one Value Set bound for the class on the path or on any path that overlaps it,
 *    `pathsOverlap`), or every binding on it is enumerated, the first candidate bound on the
 *    path takes every other value, as validation claims every value there
 *    (`lae.validation.vocab_rules`, `Rule.claims_all`).
 *
 * So on `made_of`, bound only to the class-only `vocab:material`, every value is on the
 * Materials card, members or not: a Material outside the membership (e.g. the Mona Lisa's
 * poplar before `refresh_membership` has run) and a `Type` alike, which validation flags there.
 * Shared paths such as `classified_as` still leave a value no set claims to Other
 * Classifications; there is no routing by class (ADR-0041).
 *
 * The "slot id" the guide names is the Value Set id: a slot binding is `(class, path, Value Set)`
 * and binds each Value Set at most once per path, so the id names the card.
 */
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { api, type Schemas, unwrap } from "../api/client.ts";
import { type PathSegment, parsePath } from "../crdt/pathSyntax.ts";
import { conceptKey } from "./concepts.ts";

export type VocabBundle = Schemas["VocabBundle"];
export type BundleVocabulary = Schemas["BundleVocabulary"];
export type BundleBinding = Schemas["BundleBinding"];
export type BundleTerm = Schemas["BundleTerm"];

/** What routing reads from a reference's hydrated `entity_labels` row. */
export interface EntityLabelRouting {
  vocab_ids: readonly string[];
  metatype_uris: readonly string[];
  /** The other addresses of the concept: those stated on the reference, and by its record. */
  equivalents?: readonly string[];
}

/** Options of {@link routeClassification}. */
export interface RouteOptions {
  /** The property path of the classification (default `classified_as`). */
  path?: string;
  /**
   * The candidate Value Set ids in card order; default: the sets bound to `(cls, path)` in
   * bundle order.
   */
  candidates?: readonly string[];
}

/** The default path of a classification. */
export const CLASSIFIED_AS = "classified_as";

/** The Value Set with `id`, or `null`. */
export function getVocabulary(
  bundle: VocabBundle | null,
  id: string | null | undefined,
): BundleVocabulary | null {
  if (bundle === null || id === null || id === undefined) {
    return null;
  }
  return bundle.vocabularies.find((vocabulary) => vocabulary.id === id) ?? null;
}

/** The bindings of `cls` (all paths, or only `path`), in bundle order. */
export function getBindings(
  bundle: VocabBundle | null,
  cls: string,
  path?: string,
): BundleBinding[] {
  return (bundle?.bindings ?? []).filter(
    (binding) =>
      binding.entity_class === cls && (path === undefined || binding.property_path === path),
  );
}

const termMaps = new WeakMap<BundleVocabulary, ReadonlyMap<string, BundleTerm>>();

/** The terms of `vocabulary` by {@link conceptKey}. */
function termsByKey(vocabulary: BundleVocabulary): ReadonlyMap<string, BundleTerm> {
  let found = termMaps.get(vocabulary);
  if (found === undefined) {
    // The first of two terms with one address counts, as in a search through the list.
    found = new Map(
      vocabulary.terms.map((term) => [conceptKey(term.uri), term] as const).reverse(),
    );
    termMaps.set(vocabulary, found);
  }
  return found;
}

/** The term of `vocabulary` with the first of `keys` ({@link conceptKey}s, best first), if any. */
export function termWithKey(
  vocabulary: BundleVocabulary,
  keys: readonly string[],
): BundleTerm | null {
  const terms = termsByKey(vocabulary);
  for (const key of keys) {
    const term = terms.get(key);
    if (term !== undefined) {
      return term;
    }
  }
  return null;
}

/** Whether one of `uris`, in any spelling, is one of `keys` ({@link conceptKey}s). */
export function namesOneOf(uris: readonly string[], keys: readonly string[]): boolean {
  return uris.some((uri) => keys.includes(conceptKey(uri)));
}

/** Whether a rule Value Set claims a value through one of `metatypes` (ADR-0040). */
function claimsByMetatype(
  vocabulary: BundleVocabulary,
  keys: readonly string[],
  metatypes: readonly string[],
): boolean {
  const rule = vocabulary.rule ?? null;
  if (vocabulary.mode !== "rule" || rule === null || namesOneOf(rule.exclusions, keys)) {
    return false;
  }
  return namesOneOf(rule.metatype_uris, metatypes.map(conceptKey));
}

/**
 * Whether two paths of one record class can reach the same value: the same keys, segment by
 * segment, with class filters that are equal or absent on one side (`made_of` and
 * `made_of[Material]` overlap, `identified_by[Name]` and `identified_by[Identifier]` do not).
 * Mirrors `paths_overlap` in `lae.validation.vocab_rules`.
 */
export function pathsOverlap(first: readonly PathSegment[], second: readonly PathSegment[]) {
  return (
    first.length === second.length &&
    first.every((segment, index) => {
      const other = second[index] as PathSegment;
      return (
        segment.key === other.key &&
        (segment.typeFilter === null ||
          other.typeFilter === null ||
          segment.typeFilter === other.typeFilter)
      );
    })
  );
}

/**
 * Whether every Value Set bound to `(cls, path)` claims every value there (ADR-0048): the path
 * has a single binding (one Value Set bound for `cls` on `path` or on a path overlapping it),
 * or every binding on it is enumerated. Mirrors `Rule.claims_all` in
 * `lae.validation.vocab_rules`.
 */
export function claimsEveryValue(bundle: VocabBundle | null, cls: string, path: string): boolean {
  const bound = getBindings(bundle, cls, path);
  if (bound.length === 0) {
    return false;
  }
  const segments = parsePath(path);
  const overlapping = new Set(
    getBindings(bundle, cls)
      .filter((binding) => pathsOverlap(segments, parsePath(binding.property_path)))
      .map((binding) => binding.vocabulary_id),
  );
  return (
    overlapping.size === 1 ||
    bound.every((binding) => getVocabulary(bundle, binding.vocabulary_id)?.mode === "enumerated")
  );
}

/** The id of the Value Set (card) that `uri` is routed to, or `null` (see the module comment). */
export function routeClassification(
  bundle: VocabBundle | null,
  cls: string,
  uri: string,
  entityLabel: EntityLabelRouting | null,
  options: RouteOptions = {},
): string | null {
  const path = options.path ?? CLASSIFIED_AS;
  const ids =
    options.candidates ?? getBindings(bundle, cls, path).map((binding) => binding.vocabulary_id);
  const vocabularies = ids
    .map((id) => getVocabulary(bundle, id))
    .filter((vocabulary): vocabulary is BundleVocabulary => vocabulary !== null);
  const memberOf = entityLabel?.vocab_ids ?? [];
  const keys = [uri, ...(entityLabel?.equivalents ?? [])].map(conceptKey);
  const found =
    vocabularies.find((vocabulary) => memberOf.includes(vocabulary.id)) ??
    vocabularies.find((vocabulary) => termWithKey(vocabulary, keys) !== null) ??
    vocabularies.find((vocabulary) =>
      claimsByMetatype(vocabulary, keys, entityLabel?.metatype_uris ?? []),
    ) ??
    (claimsEveryValue(bundle, cls, path)
      ? vocabularies.find((vocabulary) =>
          getBindings(bundle, cls, path).some((binding) => binding.vocabulary_id === vocabulary.id),
        )
      : undefined);
  return found?.id ?? null;
}

/** The bundle's lookups bound to one bundle (what {@link useVocabBundle} returns). */
export interface VocabIndex {
  bundle: VocabBundle | null;
  getVocabulary: (id: string | null | undefined) => BundleVocabulary | null;
  getBindings: (cls: string, path?: string) => BundleBinding[];
  routeClassification: (
    cls: string,
    uri: string,
    entityLabel: EntityLabelRouting | null,
    options?: RouteOptions,
  ) => string | null;
}

/** {@link VocabIndex} over `bundle`. */
export function vocabIndex(bundle: VocabBundle | null): VocabIndex {
  return {
    bundle,
    getVocabulary: (id) => getVocabulary(bundle, id),
    getBindings: (cls, path) => getBindings(bundle, cls, path),
    routeClassification: (cls, uri, entityLabel, options) =>
      routeClassification(bundle, cls, uri, entityLabel, options),
  };
}

/** The query key of the bundle. */
export const VOCAB_BUNDLE_KEY = ["vocab", "bundle"] as const;

/**
 * `GET /api/vocab/bundle` with its lookups. The server answers `Cache-Control: private,
 * no-cache` with a weak `ETag`, so every refetch is a conditional request (`If-None-Match`) the
 * browser's HTTP cache answers from a 304 without a body. That makes a refetch cheap, so the
 * bundle is refetched whenever the window regains focus, however fresh it is: a change made in
 * the Vocabulary Manager (Step 2.4) reaches an open editor's pickers when the cataloger comes
 * back to it, without a reload. Writes made in this tab invalidate the query at once.
 */
export function useVocabBundle() {
  const query = useQuery({
    queryKey: VOCAB_BUNDLE_KEY,
    queryFn: () => unwrap(api.GET("/api/vocab/bundle")),
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: "always",
  });
  const data = query.data ?? null;
  const index = useMemo(() => vocabIndex(data), [data]);
  return { ...index, isError: query.isError, isPending: query.isPending };
}
