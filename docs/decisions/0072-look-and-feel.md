# ADR-0072: Look and feel: tokens, Yale Blue and two self-hosted fonts

**Status:** Accepted · **Date:** 2026-12-23 · **Decided by:** Rob Sanderson (a designed look, Yale Blue `#00356B`, the record's title as the editor's heading); the rest by Claude Opus as implementer of issue #314 (Rob Sanderson may override) · **Recorded by:** Claude

## Context
The UI was accessible and tidy, but it was stock Tailwind: slate greys, `blue-700`, the system font, navigation as a row of underlined links. The owner asked for a functional but pleasant look and feel, not a vanilla web UI, with Yale Blue among the colours. Cataloguers use it all day on long records, so it must stay dense and quiet.

## Decision
1. **Semantic tokens** in Tailwind v4 `@theme` (`frontend/src/index.css`), and Tailwind's stock palette switched off, so a colour outside the tokens cannot be used. `palette.test.ts` fails on stock colour utilities and on any pair below WCAG 2.2 AA.
2. **Yale Blue is the one accent:** header band, primary buttons, links, current and selected states. Neutrals are warm paper and ink. Statuses are green, plum, ochre and oxblood, never blue, and always in words too. No Yale logo or name.
3. **Source Serif 4 and Source Sans 3, self-hosted** (`@fontsource-variable/*`, OFL-1.1), 80 kB for Latin, other alphabets on demand. No font CDN.
4. **Shared class lists** (`app/styles.ts`, `widgets/styles.ts`) carry the patterns. A table is styled by one class on `<table>`.
5. **Rules and indents instead of nested boxes** in the record form: a section is a card, a slot has no box, a repeated entry is a tinted box.
6. **The current page's navigation link has `aria-current="page"`** (React Router's `NavLink`), so that the state is not only visual.
7. **The Public Reader** has the same palette by value in its own inline stylesheet, with system fonts: it loads no app CSS and stays small.
8. **The editor is headed by the record's label**, not by "Edit record": the title of the work is what tells two open tabs apart. It is chosen as for search results and the Public Reader (the reader's languages, then the default label) and follows the live draft; the document title is "Edit: <label>". While no record is loaded both say "Edit record".
9. **The editor's action bar is sticky** from 64rem up, with scroll padding so that it does not cover a focused field (WCAG 2.4.11).

## Alternatives considered
- **System fonts only:** no bytes, but the look differs by platform and stays generic. The Public Reader uses this, since its first load matters more.
- **Remapping Tailwind's `slate` and `blue` scales:** a smaller change, but names that lie, and no check that a colour is meant.
- **A component library:** replaces markup and accessibility work that already exists and is tested.
- **Colour transitions on controls:** removed; axe caught buttons with unreadable text halfway between disabled and enabled.
- **Asking the server for the editor's label:** exact by construction, but it knows only the saved draft, and would lag behind typing.

## Consequences
- The label rule exists in Python and in TypeScript (`crdt/displayLabel.ts`); a change must be made in both. The browser's languages stand in for the `Accept-Language` header, which a page cannot read.
- Dark mode is a second set of token values, plus the reader's stylesheet, the map and the diagram.
- The reader's palette is a copy: a change of token must be made there too.
- The diagram keeps its old light blue and grey, because its colours are part of the Markdown it exports.
