# ADR-0082: One language order, and concepts recognised through `equivalent`

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** the owner (language preferences everywhere and stored per user; recognition through `equivalent` everywhere; Primary Names first); Claude Opus 5.6 (the exact rules, the resolver, the AAT reading, the upgrade), issue #368 · **Recorded by:** Claude

## Context
The reference card got the owner's language order in #360, with code of its own. Everything else kept "the browser's languages, then English", and read a language or a type only from its AAT address. In loaded data most languages and types are records here that name the AAT one as `equivalent`, so half of the names were stored without a language, and local concepts were shown as "Not set" or gave wrong warnings.

The owner decided that all texts use the user's preferences, that everything resolves through `equivalent`, that a user can store the preferences, and that "primary name is primary, then language within primary names".

## Decision
Exact rules: contract `docs/contracts/1.19c-language-and-equivalents.md`.

1. **One order, in one function**: the user's languages, no language, English, anything. In a browser's list, English after another language is the backstop. In a stored list it stands where the user put it.
2. **A user's list is stored** in `users.languages` and wins over `Accept-Language`. Anonymous readers have `Accept-Language`. Public JSON-LD and Turtle never depend on a stored list.
3. **Primary Names first.** `entity_labels.labels` holds, by language, only the Primary Names if a record has any. So every reader of that table obeys the rule without knowing it. A name counts for all of its languages, not only the first.
4. **In AAT, the preferred term of each language counts as primary**, because AAT marks one name per concept, in English. ULAN and TGN are read as records are.
5. **One resolver** (`lae.vocab.equivalents`, from #367, ADR-0079): own address, inline `equivalent`, then the concept record's `equivalent`. One step, all vocabularies, any record status, PostgreSQL only. A GIN index serves the reverse direction; there is no table and no server cache.
6. **Every place resolves unless there is a stated reason.** Of 38 places, 27 do. The other 11 offer things to choose, concern an address itself (backlinks, usage counts), or store what was entered.
7. **Search facets resolve when read.** The search triples stay as they are.
8. **Stored labels are computed again** by `lae relabel`, before the new order is served. An edited language concept starts at most one pass a day.

## Alternatives
- **Resolve in the search triples.** An edit of a much used concept would rewrite every record that uses it.
- **A table of equivalents.** A second copy to keep current; the index is current by itself.
- **Follow chains of `equivalent`.** One wrong link would join unrelated concepts, and answers would depend on records nobody is looking at.
- **A column for "primary".** Every query and screen would have to use it; keeping only the names that count is simpler.
- **AAT read strictly.** A French user would see "metal presses" although AAT has "presse à métal" (31.9 % of AAT names in a sample would change for French, against 1.8 %).
- **The preference in the browser's storage.** It would not follow the user to another device, nor reach the server.

## Consequences
- About 17 % of the label rows of records change. The shown name changes for 0.4 % of records for an English user and about 11 % for a French or German one, nearly always to a library heading without a language, which loaded data marks as primary.
- A better name that is not primary is not shown until an editor marks it.
- `LAE-SHACL-002` and many `LAE-VOCAB-002` warnings go. `LAE-SHACL-003` appears on about 6 % of loaded objects.
- An edited language concept reaches old rows within a day, not at once.
- Two migrations of Phase 2 more; the Phase 3 guide's numbers move up by two.
- Published records do not change. ADR-0077 item 8 (the card's own order) and the "first language only" of contract 1.19a are replaced once this is built.
