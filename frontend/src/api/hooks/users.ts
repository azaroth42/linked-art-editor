/**
 * TanStack Query hook for naming people (issue #216): `GET /api/users/names?ids=…` maps user ids
 * to display names, `null` for a user that does not exist (any more). One request per list of
 * people, never one per row; a list longer than the endpoint's bound is split into requests of
 * at most {@link MAX_USER_IDS} ids.
 */
import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "../client.ts";

/** Distinct ids one `GET /api/users/names` may ask for (`lae.api.users.MAX_IDS`). */
export const MAX_USER_IDS = 100;

/** Display names by user id; `null` for an unknown or deleted user. */
export type UserNames = Readonly<Record<string, string | null>>;

/** Names change rarely; a page refetches them after this long at most. */
const NAMES_STALE_MS = 5 * 60 * 1000;

/** `GET /api/users/names` for `ids` (distinct), in requests of at most {@link MAX_USER_IDS}. */
export async function fetchUserNames(ids: readonly string[]): Promise<UserNames> {
  const batches: string[][] = [];
  for (let start = 0; start < ids.length; start += MAX_USER_IDS) {
    batches.push(ids.slice(start, start + MAX_USER_IDS));
  }
  const answers = await Promise.all(
    batches.map((batch) =>
      unwrap(api.GET("/api/users/names", { params: { query: { ids: batch } } })),
    ),
  );
  return Object.assign({}, ...answers) as UserNames;
}

/**
 * The display names of `ids` (repeats and order do not matter). Not fetched for an empty list.
 * While loading, or if the lookup fails, `data` is `undefined`; callers fall back to a generic
 * word for the person.
 */
export function useUserNames(ids: Iterable<string>) {
  const wanted = [...new Set(ids)].sort();
  return useQuery({
    queryKey: ["users", "names", wanted],
    queryFn: () => fetchUserNames(wanted),
    enabled: wanted.length > 0,
    staleTime: NAMES_STALE_MS,
    retry: false,
  });
}
