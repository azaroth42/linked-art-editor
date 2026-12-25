/**
 * The concept records here that stand for a well-known concept, such as a language or Primary
 * Name (`GET /api/vocab/recognised-concepts`; contract 1.19c §2.2.4): what the editor needs to
 * know before it derives a label, so that it gives the one the server gives.
 *
 * Fetched again whenever a component that uses it mounts (a record opens); the answer from before
 * is used meanwhile. When it cannot be fetched, own ids and inline equivalents still count, and
 * the request is repeated in the background.
 */
import { queryOptions, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { api, unwrap } from "../api/client.ts";
import { type EquivalentsOf, knownFrom, NOTHING_KNOWN } from "./concepts.ts";

/** How long after a failure the request is repeated. */
export const RETRY_MS = 15_000;

export const recognisedConceptsQuery = queryOptions({
  queryKey: ["vocab", "recognised-concepts"],
  queryFn: ({ signal }) => unwrap(api.GET("/api/vocab/recognised-concepts", { signal })),
  retry: false,
  refetchOnMount: "always",
  refetchInterval: (query) => (query.state.status === "error" ? RETRY_MS : false),
});

export interface RecognisedConcepts {
  known: EquivalentsOf;
  /** False until the first answer or failure: what is derived before may not be the server's. */
  settled: boolean;
}

export function useRecognisedConcepts(): RecognisedConcepts {
  const { data, isPending } = useQuery(recognisedConceptsQuery);
  const known = useMemo(() => (data === undefined ? NOTHING_KNOWN : knownFrom(data.known)), [data]);
  return { known, settled: !isPending };
}

/** What {@link useRecognisedConcepts} has fetched for the page, without asking for it. */
export function useKnownConcepts(): EquivalentsOf {
  const { data } = useQuery({ ...recognisedConceptsQuery, enabled: false });
  return useMemo(() => (data === undefined ? NOTHING_KNOWN : knownFrom(data.known)), [data]);
}
