# ADR-0077: A card with the core details of a referenced entity

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** the owner (the card and its link, from testing the editor); Claude Opus 5.6 (the endpoint, its limits and the link targets), issue #348 · **Recorded by:** Claude

## Context
A form shows a reference as a label, a class and an address. That does not tell a person which "Cognition" or which "John Smith" it is. The owner asked for "a popup card with their core details and a link to see the full record".

No endpoint gave those details for any address. `/api/vocab/entity-labels` gives a label and a class; `/api/search/autocomplete` finds entities by name, not by address; `/api/records/{id}` gives the whole document, and only of records here.

## Decision
1. **One read-only endpoint, `GET /api/entities/card?uri=`.** Any signed-in user may ask, as for reading a record. It reads PostgreSQL only, in two statements: the entity, then the labels of its types and parents.
2. **It answers for every address**, with a `kind`: `record`, `draft`, `deleted`, `authority` (a sidecar dataset) or `unknown`. Unknown is a 200, because a reference to something outside is allowed. An alias, or a record merged into another, answers with the record that stands for it now.
3. **Everything is bounded**: 6 types, 3 identifiers, 300 characters of description. A description is a statement typed as Description or Summary; no other statement is shown in its place.
4. **The server fetches nothing outside** (ADR-0054). An image is given only when the record has a IIIF image service, as the address of a 200-pixel rendering. The browser loads it, without a referrer, and the card leaves it out if that fails.
5. **Links open in a new tab**, so the form stays. A record here opens in the editor ("Open record") and, once published, also on its public page. Anything else opens at its own address. A deleted record has no link.
6. **The card is a non-modal dialog behind a button of its own**, "About …", next to the reference. It does not open on hover. One is open at a time; Escape, a click outside or leaving it with Tab closes it, and Escape returns the focus to the button.
7. **An answer is kept for the session** in the browser, per address.

## Alternatives
- **Open on hover.** Not available by touch or keyboard, and in the way of remove, replace and drag.
- **The browser assembles the card from `/api/records/{id}`.** Whole documents for a few lines, one request per type and parent, and nothing for authorities.
- **A proxy for thumbnails.** A server that fetches addresses found in records is what ADR-0054 guards against; it is not worth it for a small picture.
- **Only the public page as the link.** A draft has none, and people in the editor usually want to edit.

## Consequences
- "Open record" opens the editor, which starts a draft of that record, as every link to the editor does. "Public page" does not.
- The host of an image sees that the browser of an editor asked for it, as it does on the reader's pages.
- A card can be out of date within a session: a reload brings the present details.
- PostgreSQL holds little of an authority: label, class, dates or parent. The rest is at its own address.
