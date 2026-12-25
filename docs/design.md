# Look and feel

How the web UI looks, where that is written down, and how to add a screen that matches. The decisions and their reasons are in ADR-0072.

**Character:** calm, bookish, precise; a well-made catalogue, not a dashboard. A Yale Blue band over warm paper; serif for what is read, sans for what is operated; one accent colour; quiet borders; no decoration that carries no meaning.

## Where it is

| What | File |
| :-- | :-- |
| Tokens (colours, fonts, radii, shadows), focus ring, selects | `frontend/src/index.css` |
| Shared classes: buttons, headings, cards, tables, badges, messages, dialogs, header, toolbar | `frontend/src/app/styles.ts` |
| Shared classes: form controls, slots, chips, pills, option lists | `frontend/src/widgets/styles.ts` |
| Contrast of every pair, and no stock Tailwind colour in the source | `frontend/src/app/palette.test.ts` |
| Public Reader (its own small stylesheet, the same values written out) | `backend/src/lae/reader/templates/record.html` |

Tailwind's stock palette is switched off: `bg-slate-50` produces nothing, and the palette test fails on it. A second theme (dark mode) would be a second set of token values.

## Colours

| Token | Value | Use |
| :-- | :-- | :-- |
| `paper` | `#faf7f0` | the page |
| `surface` | `#fffefb` | cards, controls, dialogs |
| `sunken`, `sunken-strong` | `#f6f1e7`, `#e9e2d3` | entries inside a card, table headers |
| `ink`, `ink-muted`, `ink-subtle` | `#231f1a`, `#5a5248`, `#6b6256` | text, help text, record addresses |
| `ink-faint` | `#8a8173` | disabled controls only (3.8:1; WCAG exempts them) |
| `line`, `line-strong` | `#ded6c7`, `#8b8170` | decorative rules, borders of controls |
| `accent` | `#00356b` | **Yale Blue**, see below |
| `accent-hover`, `accent-strong` | `#144a85`, `#00254b` | hover, pressed |
| `accent-tint`, `accent-tint-strong`, `accent-line` | `#edf3f9`, `#d8e5f2`, `#9dbbd9` | hovered row and toolbar, selected, link underline and chip border |
| `focus` | `#286dc0` | the focus ring (white on the header, through `--focus-ring`) |
| `success`, `review`, `warning`, `danger` | `#24573a`, `#6b2d5c`, `#7a4b00`, `#96201c` | status text; each has a `-tint` (background) and a `-line` (border) |

**Where Yale Blue is used:** the header band, primary buttons, links, the current navigation item (blue text on a paper pill), selected tabs and pills, checked boxes. It is a choice of colour, not branding: no logo, wordmark or name goes with it.

**Status** is always said in words; the colour only helps. Published and healthy are green, QA findings plum, warnings ochre, errors oxblood. A draft is neutral with a dashed border. None of them is blue, which means "you can act on this".

### Contrast (WCAG 2.2 AA)

Text needs 4.5:1:

| Text on | paper | surface | sunken | accent-tint | accent-tint-strong |
| :-- | --: | --: | --: | --: | --: |
| ink | 15.3 | 16.2 | 14.5 | 14.7 | 12.8 |
| ink-muted | 7.2 | 7.6 | 6.8 | 6.9 | 6.0 |
| ink-subtle | 5.6 | 5.9 | 5.3 | 5.4 | 4.7 |
| accent | 11.4 | 12.1 | 10.8 | 10.9 | 9.5 |
| accent-hover | 8.4 | 8.9 | 7.9 | 8.0 | 7.0 |

White on `accent` 12.2, on `accent-hover` 8.9, on `accent-strong` 15.4; the roles in the header (white at 85 %) 9.2.

| Status | text on its tint | on surface | on paper | border on its tint | border on surface |
| :-- | --: | --: | --: | --: | --: |
| success | 7.3 | 8.3 | 7.9 | 3.2 | 3.7 |
| review | 8.3 | 9.7 | 9.1 | 3.6 | 4.2 |
| warning | 6.5 | 7.3 | 6.9 | 3.6 | 4.0 |
| danger | 7.2 | 8.3 | 7.8 | 3.8 | 4.4 |

Borders of controls and the focus ring need 3:1: `line-strong` 3.6 on paper, 3.8 on surface, 3.4 on sunken; `focus` 4.9, 5.2, 4.6, and 4.1 on `accent-tint-strong`; the header buttons' border 4.2.

## Type

Source Serif 4 for page, section and dialog headings and for record titles in lists; Source Sans 3 for everything else. Both are self-hosted (`@fontsource-variable/*`, OFL-1.1). A browser fetches only the alphabets a page uses: 80 kB for Latin, 102 kB more when Latin Extended letters (macrons, carons) appear; Greek, Cyrillic and Vietnamese likewise. Other scripts use the reader's system fonts.

Page heading 30 px (24 on narrow screens), section 20, panel 16 semibold, text and fields 16, labels, help, tables and buttons 14, badges and addresses 12. Figures in tables are tabular.

## Records and their titles

A record is headed by its label in the serif: the `<h1>` of the editor and of the Public Reader, with the class above it (in the editor after "Editing", in `CLASS_LABEL`: 18 px semibold on `sunken-strong`, ink 12.8:1, with a Yale Blue start edge; in the reader a chip) and the id below in `RECORD_ADDRESS`. The label follows one rule everywhere (search results, references, the grid, the reader, the editor): the name in the reader's language, else the installation's default label. The browser's copy of the rule is `frontend/src/crdt/displayLabel.ts`; `editor/RecordHeading.tsx` applies it to the live draft. A record without a label is "Untitled record", muted and italic. Long titles are cut after three lines (four on narrow screens), with the whole title in `title`.

In the editor, the bar with the connection state and the record's actions (`TOOLBAR`) stays at the top of the window on wide screens. Focused fields are kept clear of it by `scroll-padding` in `index.css`.

### The editor page

Three kinds of thing are on it, and each is a labelled region with a heading of its own:

| Area | Looks like | Holds |
| :-- | :-- | :-- |
| **Entry fields** | `SHEET`: the one raised, white surface, with Yale Blue along its top edge; its sections (`SHEET_PART`) are divided by rules across the whole sheet | the form, and an object's Provenance |
| **Checks and diagram** | `TOOL_AREA`: flat and sunken, small sans headings | the checks and the record diagram |
| **Add from a web address** | `TOOL_AREA` | what brings content in from outside |

A third tool area, **References and comments**, holds what others say about the record. The tools stand above the form, under the action bar: two side by side where there is room, one column on narrow screens and while the diagram is open, which needs the width. "Go to the entry fields", directly after the title, goes past them; it is always visible on narrow screens, and on wide ones when it has the focus.

Every record form starts with the same sections: Names and Identifiers, Statements, Classifications, the event the entity began with, Images and Web Pages; then what is particular to the class, and "Add details" sections last (ADR-0076). On an object, Provenance is the last part of the sheet.

Inside a section, fields that held a value when the record was opened come first, then a quiet "More fields" divider (`editor/MoreFields.tsx`), then the empty ones (ADR-0081). Nothing moves while the record is open. Fields behind "Add details" stay hidden when they hold a value; the button says how many do ("Add details (2 with values)"), per section and kept current. Any new button that hides fields should do the same (`useFilledCount` in `editor/valuesFirst.ts`).

In a form, a slot inside a slot has a rule at its start edge; inside an entry there is no further rule or indent, and a nested entry changes from tinted to white. So three levels (Production, a contributor, its attribution) do not become a staircase.

## References in a form

Every value of a property is shown, in the record's order, whatever is known about it (issue #346). `widgets/ReferenceList.tsx` gives each reference a boxed row (`REFERENCE`): its label, its class and, under them, its own address as a link. Without a label the address stands in its place, with a neutral badge: "Not known here" (the server has no entry for it), "No published record" (an address of this installation without one) or "Described in this record" (never with its internal address). Classification chips carry the same badges. A control that shows one value of several (a select, a web address field) lists the others under it (`widgets/OtherReferences.tsx`), and changes only the one it shows.

A picker shows what the list already has, but disabled and with the reason: "already added", or "already added as preferred terms" when it is there under another address (ADR-0079). It uses `widgets/useAlreadyGiven.ts`; so should any new control that adds to a list.

A concept here that names a well-known one as its `equivalent` is that concept on every screen (ADR-0082, contract 1.19c §3). A select shows the term it stands for, not "Not set": a local "Materials description" is shown as Materials description, a local French as French. The record keeps the local address until another option is chosen; choosing the option already shown writes nothing. A field that recognises a kind (an exhibition, a provenance activity, an EDTF date, a dimension statement, a publication) recognises the local concept too. Compare a reference with a well-known address only through `standsFor`/`isConcept` (`vocab/concepts.ts`), with the `known` of the widget environment; for a term outside the recognised list, `widgets/useKnownAddresses.ts` asks the server. The pickers still list each term once, under its well-known address.

In search, a type, material or language is one facet value whatever address the records use: the local copy and the AAT concept count together, and either finds both. The value shown is the one selected, else the most frequent.

### The card of a reference

`widgets/ReferenceCardButton.tsx` puts an "About …" button (`CARD_BUTTON`) after a reference; it opens `ReferenceCard.tsx` (`REFERENCE_CARD`): name, class, where it is from, description, dates or what it is under, types, identifiers, its records in AAT, ULAN, TGN, LCSH and LCNAF (`STANDALONE_LINK`, "AAT 300404670"), address, and the way to the whole of it (ADR-0077). Add the button to any new control that shows a chosen entity.

- It is a non-modal dialog: Escape, a click elsewhere, or Tab out of it closes it, and only one is open. Escape returns the focus to the button.
- It is placed below the button, or above when there is no room, and always inside the window (`cardPosition.ts`).
- Its texts are in the reader's language, else in no language, else in English. The rule for titles above does not have the middle step yet, so a card may name an entity otherwise than the form does; ADR-0082 (issue #368) gives both one rule.
- For a record here it ends with "View record" (`STANDALONE_LINK`, the public page), then "Edit" (`SMALL_BUTTON` on a link, the editor). Reading is the plain link; editing, which starts a draft, is a deliberate act. A record never published has only "Edit" and says why; without `edit_draft` there is only "View record".
- It says so while it loads, and offers "Try again" when that fails. An address nothing here knows still has a card.

## Adding a screen

1. Start with `PAGE_HEADING`, then `CARD`s. If one thing on the page is the work and the rest serves it, make that a `SHEET` and the others `TOOL_AREA`s. Inside a card use `SECTION_HEADING` (a part of the form or page) or `PANEL_HEADING` (a tool or side panel).
2. Controls: `INPUT`, `SELECT`, `TEXTAREA` under a `LABEL`, with `HELP` and `ERROR`. Mark an invalid field with `aria-invalid`; the style follows.
3. One `PRIMARY_BUTTON` per task; the rest `SECONDARY_BUTTON`, or `SMALL_BUTTON` inside a form. `REMOVE_BUTTON` takes away one entry; `DESTRUCTIVE_BUTTON` destroys a record. A disabled button is an empty outline.
4. Tables: `TABLE_CARD` on the `<table>`, or `TABLE` inside a card. Cells need no classes.
5. States: `EMPTY` where the list would be; `MESSAGE_*` for a message in the page; `BADGE_*` for a status. A record's address or id is `RECORD_ADDRESS`.
6. Dialogs: `DIALOG` plus a `max-w-*`. Lists under a combobox: `LISTBOX` and `OPTION`.
7. If a pattern is missing, add it to the shared lists rather than to the screen. Use only tokens and logical utilities (conventions §5).
8. Do not animate colour when a state changes (a button becoming enabled): the text is unreadable part of the way, and axe catches it. Hover needs no transition either.

Two places keep their own colours: the diagram, whose colours are part of the Markdown people copy out of it (`diagram/toMermaid.ts`); the labels of its arrows stand on an opaque box in `surface`, so that no line runs through the words (`diagram/renderMermaid.ts`), and the map, which takes literal values (`widgets/WktMap.tsx`, the palette written out).

Before and after pairs from issue #314 are in `docs/images/look-and-feel/`; `editor-areas.webp` there shows the editor page before and after its areas were separated (issue #343).
