/**
 * The reader's order of languages for every text of a record or a vocabulary (contract 1.19c
 * §2.1), the same as the server's for this browser's requests (`locale_chain` in
 * `lae/api/deps.py`): the user's stored list, else the languages the browser asks for.
 */
import { useMemo } from "react";

import { askedFor, ENGLISH, languageOrder } from "../crdt/languageOrder.ts";

const NONE: readonly string[] = [];

/**
 * The signed-in user's stored languages. **PR 5 of contract 1.19c fills this in**: it returns
 * `useMe().data?.languages` once `GET /auth/me` has them. Until then nobody has a stored list.
 */
function useStoredLanguages(): readonly string[] {
  return NONE;
}

/** The order (kept while it stays the same). A browser always asks for something; without anything
 * the installation's label language counts, which is `en` here unless the caller knows it. */
export function useLanguageOrder(labelLanguage: string = ENGLISH): readonly string[] {
  const stored = askedFor(useStoredLanguages(), true);
  const asked = stored.ranges.length > 0 ? stored : askedFor(navigator.languages, false);
  const key = languageOrder(asked, labelLanguage).join(" ");
  return useMemo(() => key.split(" "), [key]);
}
