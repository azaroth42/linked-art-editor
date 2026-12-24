/**
 * The hydrated `entity_labels` facts of the references a classification path holds
 * (`GET /api/vocab/entity-labels`, Step 2.3): their `vocab_ids` and `metatype_uris` route each
 * value to its card (`routeClassification`), their label names it.
 *
 * One request per set of URIs (TanStack Query deduplicates the cards of one path, which ask for
 * the same set). While a changed set is fetched, the previous answer stays. A URI is **known**
 * once an answer covered it (whether or not it has a row) or a picker added it from a Value Set
 * ({@link useRememberMembership}): only then may a card conclude that no Value Set contains it.
 */
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo } from "react";

import { api, type Schemas, unwrap } from "../api/client.ts";

export type EntityLabelFacts = Schemas["EntityLabelFacts"];

/** Most URIs one request asks for (`lae.api.vocab.MAX_FACT_URIS`). */
export const MAX_FACT_URIS = 200;

const FACTS_KEY = ["vocab", "entity-labels"] as const;
const REMEMBERED_KEY = ["vocab", "remembered-memberships"] as const;

interface Answer {
  asked: string[];
  facts: EntityLabelFacts[];
}

/** Memberships picked in this session, by URI (a Value Set's picker added the URI). */
type Remembered = ReadonlyMap<string, string>;

const NOTHING_REMEMBERED: Remembered = new Map();

/** What {@link useEntityLabels} returns. */
export interface EntityLabels {
  /** Facts by URI, with memberships remembered in this session added to `vocab_ids`. */
  facts: ReadonlyMap<string, EntityLabelFacts>;
  /** URIs whose facts are settled (see the module comment). */
  known: ReadonlySet<string>;
  isError: boolean;
}

async function fetchFacts(asked: string[], signal: AbortSignal): Promise<Answer> {
  if (asked.length === 0) {
    return { asked, facts: [] };
  }
  const facts = await unwrap(
    api.GET("/api/vocab/entity-labels", { params: { query: { uri: asked } }, signal }),
  );
  return { asked, facts };
}

/** The query of the facts of `asked` (distinct, sorted). */
const factsQuery = (asked: string[]) => ({
  queryKey: [...FACTS_KEY, asked],
  queryFn: ({ signal }: { signal: AbortSignal }) => fetchFacts(asked, signal),
  staleTime: 60 * 1000,
  retry: false,
});

/**
 * A function that answers with the equivalents of each of the URIs it is given (at most
 * {@link MAX_FACT_URIS} are asked about), for a write that must know them first. Nothing is known
 * of any when the server cannot be asked.
 */
export function useFetchEquivalents(): (
  uris: readonly string[],
) => Promise<(uri: string) => readonly string[]> {
  const client = useQueryClient();
  return useCallback(
    async (uris) => {
      const asked = [...new Set(uris)].sort().slice(0, MAX_FACT_URIS);
      const answer = await client.fetchQuery(factsQuery(asked)).catch(() => null);
      const found = new Map(answer?.facts.map((row) => [row.uri, row.equivalents ?? []]));
      return (uri) => found.get(uri) ?? [];
    },
    [client],
  );
}

/** The facts of `uris` (see the module comment). */
export function useEntityLabels(uris: readonly string[]): EntityLabels {
  const [asked, unasked] = useMemo(() => {
    const unique = [...new Set(uris)].sort();
    return [unique.slice(0, MAX_FACT_URIS), unique.slice(MAX_FACT_URIS)];
  }, [uris]);
  const answer = useQuery({
    ...factsQuery(asked),
    placeholderData: keepPreviousData,
  });
  const remembered = useQuery({
    queryKey: REMEMBERED_KEY,
    queryFn: () => NOTHING_REMEMBERED,
    initialData: NOTHING_REMEMBERED,
    staleTime: Infinity,
  }).data;
  return useMemo(() => {
    const facts = new Map<string, EntityLabelFacts>();
    for (const row of answer.data?.facts ?? []) {
      facts.set(row.uri, row);
    }
    for (const [uri, vocabularyId] of remembered) {
      const row = facts.get(uri);
      if (row === undefined) {
        facts.set(uri, { uri, type: "", label: "", vocab_ids: [vocabularyId], metatype_uris: [] });
      } else if (!row.vocab_ids.includes(vocabularyId)) {
        facts.set(uri, { ...row, vocab_ids: [...row.vocab_ids, vocabularyId] });
      }
    }
    // URIs beyond the request limit are never asked about: they route without facts.
    const known = new Set([...(answer.data?.asked ?? []), ...unasked, ...remembered.keys()]);
    return { facts, known, isError: answer.isError };
  }, [answer.data, answer.isError, unasked, remembered]);
}

/**
 * A function that records "the picker of Value Set `vocabularyId` added `uri`", so that the
 * value goes to that set's card before (and whatever) the server answers.
 */
export function useRememberMembership(): (uri: string, vocabularyId: string) => void {
  const client = useQueryClient();
  return useCallback(
    (uri: string, vocabularyId: string) => {
      client.setQueryData<Remembered>(REMEMBERED_KEY, (previous) => {
        const next = new Map(previous ?? NOTHING_REMEMBERED);
        next.set(uri, vocabularyId);
        return next;
      });
    },
    [client],
  );
}
