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
5. **Links open in a new tab**, so the form stays. For a record here see item 10. Anything else opens at its own address. A deleted record has no link.
6. **The card is a non-modal dialog behind a button of its own**, "About …", next to the reference. It does not open on hover. One is open at a time; Escape, a click outside or leaving it with Tab closes it, and Escape returns the focus to the button.
7. **An answer is kept for the session** in the browser, per address and the browser's languages.

Added 2026-12-24 (issue #360; the order and the five authorities are the owner's, the rest Claude Opus 5.6's):

8. **Texts are in the user's language, else in no language, else in English, else as they are.** This holds for the name, the types, the kinds of identifiers, what the entity is under, and the description.
   - The user's languages are the ones the browser asks for (`Accept-Language`), as everywhere in the product: the interface exists in English only and there is no preference to set. Each is followed by its base (`fr-CA`, `fr`), and a range matches its variants (`en` finds `en-GB`).
   - English asked for after another language is the usual end of a browser's list, so it stays behind "no language". Without the header the order is no language, English.
   - A language that is not stated, or not one of the table in `lae.labels.langtags`, is no language.
   - The last step is the default label, or the first description.
   - A name's language and its Primary Name type are also read from the `equivalent` of the concept given: a loaded record names a language that is a record here, and only the `equivalent` says it is aat:300388277. So the card reads the names in the records (at most 300 of each, in the same two statements); `entity_labels` holds such names under `und`.
   - `match_label` and `resolve_label` are unchanged; the card gives them a longer chain. Other screens keep the chain of `locale_chain`. *Decided 2026-12-24: all screens get one order (ADR-0082, issue #368). Built: the card has no order and no names of its own any more, and this item is replaced.*
9. **`equivalents`: the entity's records in AAT, ULAN, TGN, LCSH and LCNAF.** Only `http` and `https` addresses of exactly those forms are given, in that order and then by identifier, once for both schemes, at most 50. The card links to them as "AAT 300404670". If the entity's own address is one of them, it is in the list, and "Open its web address", which would be the same link again, is left out.

Added 2026-12-24 (issue #374; the owner: "Lets do link to read only page, button to edit"; the details Claude Opus 5.6's):

10. **A record here has a link to read it and a button to edit it**, in that order, in place of "Open record" and "Public page".
    - "View record" goes to the public page (`/id/{uuid}`, a path on the editor's own origin, as before). It is the only link there: the heading stays plain text, so that nothing is offered twice.
    - "Edit" opens the editor. It goes to another page, so it is a link in the markup (Enter, "open in new window" and a screen reader's list of links work), with the look of a small secondary button.
    - Both are named with the record: "View record Cognition (opens in a new tab)", "Edit Cognition (opens in a new tab)".
    - A record that was never published has no page: the card says so and gives only "Edit". A user without `edit_draft` gets no "Edit". A merged record gives both for the record it was merged into; a deleted one neither.
    - A class without a UI Profile (Language, Material) has "Edit" too: its record has no form, but the editor's JSON-LD view can change it, and other links to the editor lead there as well.
    - The endpoint is unchanged: `kind` tells whether there is a page, and the browser knows the user's permissions.

## Alternatives
- **Open on hover.** Not available by touch or keyboard, and in the way of remove, replace and drag.
- **The browser assembles the card from `/api/records/{id}`.** Whole documents for a few lines, one request per type and parent, and nothing for authorities.
- **A proxy for thumbnails.** A server that fetches addresses found in records is what ADR-0054 guards against; it is not worth it for a small picture.
- **Only the public page as the link.** A draft has none, and people in the editor often want to edit.
- **A preference, or a menu on a click, for where the link goes** (issue #374). The owner chose a link and a button: both ways are visible, and neither needs setting up.

## Consequences
- "Edit" opens the editor, which starts a draft of that record, as every link to the editor does. "View record" does not.
- The host of an image sees that the browser of an editor asked for it, as it does on the reader's pages.
- A card can be out of date within a session: a reload brings the present details.
- PostgreSQL holds little of an authority: label, class, dates or parent. The rest is at its own address.
