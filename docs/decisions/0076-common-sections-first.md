# ADR-0076: Common sections first in every editing form

**Status:** Accepted · **Date:** 2026-12-24 · **Decided by:** Rob Sanderson (the common sections, their order, and provenance last for objects); the details by Claude Opus as implementer of issue #343 (Rob Sanderson may override) · **Recorded by:** Claude

## Context
Each UI Profile had its own order. "Identification" mixed names, identifiers and the type; statements came near the bottom; the type of a place or concept, and all images and web pages, waited behind "Add details". What every record can have was in a different place in each form.

## Decision
1. **Every profile starts with the same sections, in this order, all visible:**
   1. Names and Identifiers (`identification`), the name first
   2. Statements (`about`): `referred_to_by`
   3. Classifications (`classification`): `classified_as`
   4. the event the entity began with, under its own label: Production, Creation or Authorship, Life, Formation and Dissolution; for an Activity its Date and Place, for a Period its Extent. Place and Type have no visible one, and none is invented.
   5. Images and Web Pages (`digital`): `representation`, `subject_of`. A visual item is the image and has no `representation`, so its section is "Web Pages".
2. **Then the sections of the class, then the `advanced` ones.** Languages of a text and what a set is about have sections of their own ("Language", "Subjects") directly after the common ones.
3. **For objects, provenance comes last,** since it is rare: Ownership and Location is the last section, and the panel of provenance events ends the entry fields instead of preceding the form.
4. **Section ids, slot ids and slot paths are unchanged.** Only the order, the labels and two `advanced` flags per profile at most differ, so stored data, Grid columns, import mappings and drop targets are not affected.
5. **The editor page separates the entry fields from the tools** (the owner's request): one raised sheet for the entry fields; flat, sunken areas above it for checks and diagram, for adding from a web address, and for references and comments. This replaces "a section is a card" in point 5 of ADR-0072: a section is now a part of the sheet. `docs/design.md` has the details.
6. **The class of the record is prominent and has its proper name** (the owner's request): "Linguistic Object", "Human-Made Object", "Visual Item" and "Propositional Object" instead of "Text", "Object", "Visual work" and "Abstract work". The names have one source for the whole editing application, `classes` in `locales/<lang>/editor.json`; `Type` stays "Concept". The class is in the page's title and, for screen readers, in its `<h1>`. The Public Reader keeps its own plainer names (`reader.json`).

This replaces the layout in point 2 of ADR-0043 for `digital` and for the type of a place or concept, and the section lists in ADR-0060, 0061, 0064, 0066 and 0068.

## Consequences
- `backend/tests/profiles/test_section_order.py` enforces the rule. A new profile must follow it, and say there which section is its beginning event.
- An activity's provenance parts and exhibition now come after its date, place and images.
- The order is fixed per class. A provenance event and an exhibition share the Activity form, so neither can have its own section higher.
