# ADR-0081: Existing values before empty entry fields

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** Rob Sanderson (values first, issue #361); the details by Claude Opus as implementer (Rob Sanderson may override) · **Recorded by:** Claude

## Context
A section showed its fields in the profile's order whatever they held. In Classifications the empty "Type of Work" and "Style" stood above "Other classifications: Journals", so the one thing the record said came last.

## Decision
1. **Inside a section, fields with a value come first, then the empty ones, each group in the profile's order.** The order of the sections stays as ADR-0076 sets it. The same holds for the cards of one classification path, also inside an entry (an activity's type).
2. **The order is decided once, when the record has loaded:** the draft is synced, the Value Sets are here, and the facts that say which card each classification belongs to have arrived. It is then kept until the record is opened again (a new page, or the new draft after a publish or discard). The fields behind "Add details" are ordered each time they are opened.
3. **Nothing moves under a person's hands.** A field that is filled or emptied stays where it is. Someone who enters a section before its order is decided keeps the order they see.
4. **A collaborator's value appears in place too.** Moving the field would shift the page under everyone who has the record open, at a moment they did not choose.
5. **The order is that of the document,** not of the style sheet, so tab order and screen readers follow it.
6. **"More fields", a quiet divider,** separates the two groups when a section has both. It does not say "empty", which would be wrong as soon as one is filled.
7. **What counts as a value:** what the field itself shows. An activity with only a date fills "Production Date", not "Production". An embedded node with nothing but a class and an internal id is empty.
8. **"Other classifications" goes with the classifications.** Where several slots share one path (a person's Occupation and Nationality), the last of them with a value shows it, or the first if none has one. A field that has both filled and empty cards comes last of the filled ones, so that no empty card stands above a value.

The fields inside one entry (an event's type, date and place) keep their fixed order: an entry is one value, and entries in a list should look alike. Fields with a value behind "Add details" stay there, and the button says how many there are (addendum).

## Consequences
- The same class can show its fields in a different order from record to record; the sections do not move.
- `frontend/src/editor/valuesFirst.ts` holds the rule. A new widget that shows something other than the values at its slot's path must be named in `shownPaths` there.
- Profiles, stored data, Grid columns and drop targets are unchanged. An open Grid row orders the cards inside a classification cell by the same rule.

## Addendum, 2026-12-24: the count on "Add details" (issue #373)
The owner on question B55 (show such a field, or say how many there are): "the count". He also confirmed items 2 and 3: the order is fixed when a record opens. The details are the implementer's:

1. **The button counts fields, not values:** "Add details (2 with values)", "Add details (1 with a value)", and plain "Add details" for none. A field holds a value by the rule of item 7 and, for classifications, item 8, so the number is that of the fields that come first once it is opened. A count of values would have no clear unit: an activity with a date, a place and three people is one entry or five values.
2. **One count per button,** as each section has its own: a person's Gender in Classifications, and each whole section such as Relationships. There is no total.
3. **It is live,** a collaborator's changes included, but opens and moves nothing: the button stands on a line of its own and only its width changes. The number appears when the record has loaded; while the facts of a new classification are fetched, the last number stays.
4. **It is part of the button's text,** and so of its accessible name. It is not announced when it changes. "Hide details" has no count, as the fields are in view.
5. **Read-only drafts** show it too: there it tells a reader whether opening is worthwhile. The Grid's row editor has no such button and hides no field of its columns, so it has no count.
