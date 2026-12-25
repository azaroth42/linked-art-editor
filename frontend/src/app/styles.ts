/**
 * The shared Tailwind class lists of the application (docs/design.md); the form controls are in
 * `widgets/styles.ts`. Colours are the semantic tokens of `index.css`. Interactive targets are at
 * least 24×24 CSS px (`min-h-6 min-w-6`, WCAG 2.5.8); only logical direction utilities are used
 * (conventions §5).
 */

const BUTTON =
  "inline-flex min-h-6 min-w-6 items-center justify-center gap-1.5 rounded-control border text-sm leading-5 font-medium disabled:cursor-not-allowed";

/** What a disabled button of any kind looks like: an empty outline, never a fill. */
const DISABLED = "disabled:border-line disabled:bg-transparent disabled:text-ink-faint";

/** A primary action: `<button>`, or a link that starts an action. */
export const PRIMARY_BUTTON = `${BUTTON} ${DISABLED} border-accent bg-accent px-4 py-1.5 text-white hover:border-accent-hover hover:bg-accent-hover active:bg-accent-strong`;

/** A secondary action. */
export const SECONDARY_BUTTON = `${BUTTON} ${DISABLED} border-line-strong bg-surface px-3 py-1.5 text-ink hover:border-accent hover:bg-accent-tint hover:text-accent active:bg-accent-tint-strong`;

/** An action that destroys something: outlined, so that the primary action stays the loudest. */
export const DESTRUCTIVE_BUTTON = `${BUTTON} ${DISABLED} border-danger-line bg-surface px-3 py-1.5 text-danger hover:border-danger hover:bg-danger-tint active:bg-danger-tint`;

/** A text link standing on its own (not inside a sentence). */
export const STANDALONE_LINK =
  "inline-flex min-h-6 items-center text-accent underline decoration-accent-line underline-offset-4 hover:text-accent-hover hover:decoration-current";

/** The page's `<h1>`. */
export const PAGE_HEADING =
  "font-serif text-2xl leading-tight font-semibold tracking-tight sm:text-3xl";

/**
 * The class of the record a page is about ("Linguistic Object"), above its title: large enough to
 * be seen at a glance, and marked like a label on a spine, not filled like a button.
 */
export const CLASS_LABEL =
  "inline-flex items-center rounded-control border-s-4 border-accent bg-sunken-strong px-3 py-1 text-lg leading-6 font-semibold text-ink";

/** The heading of a section of a page or form. */
export const SECTION_HEADING = "font-serif text-xl leading-snug font-semibold text-ink";

/** The heading of a panel beside or above the main content (checks, comments, diagram). */
export const PANEL_HEADING = "text-base font-semibold text-ink";

/** A surface that groups related content. */
export const CARD = "rounded-card border border-line bg-surface p-4 shadow-card";

/**
 * A tool beside the main content of a page (import, checks, comments): flat and sunken, so that
 * it stays behind the {@link SHEET} it serves. Its parts are divided by rules, not boxed.
 */
export const TOOL_AREA =
  "flex w-full min-w-0 flex-col gap-3 rounded-card border border-line bg-sunken p-4";

/** The heading of a {@link TOOL_PART}; the area's own is {@link PANEL_HEADING}. */
export const TOOL_PART_HEADING = "text-sm font-semibold text-ink";

/** A part of a {@link TOOL_AREA} after its heading, or after another part. */
export const TOOL_PART = "flex w-full flex-col gap-3 border-t border-line pt-3";

/**
 * The one primary surface of a page, such as the entry fields of a record: raised, with Yale Blue
 * along its top edge. Its {@link SHEET_PART}s are divided by rules across its whole width.
 */
export const SHEET =
  "w-full rounded-card border border-t-4 border-line-strong border-t-accent bg-surface shadow-sheet";

/** A part of a {@link SHEET}. */
export const SHEET_PART = "w-full border-t border-line-strong px-4 py-6 sm:px-8";

/**
 * A modal `<dialog>`: set its width (`max-w-md`) where it is used. The overlay is warm ink, and
 * the focus ring is reset for a dialog that lives in the header.
 */
export const DIALOG =
  "m-auto w-full rounded-card bg-surface p-6 text-ink shadow-dialog [--focus-ring:var(--color-focus)] backdrop:bg-ink/50";

/**
 * The action bar of an editor: tinted, so that it reads as a tool and not as another section. It
 * stays in view on wide screens; mark it `data-sticky-toolbar` (`index.css`).
 */
export const TOOLBAR =
  "flex w-full flex-wrap items-center justify-between gap-x-6 gap-y-2 rounded-card border border-accent-line bg-accent-tint px-4 py-2.5 shadow-card lg:sticky lg:top-2 lg:z-20";

/**
 * A data table: put it on the `<table>`, the cells need nothing. The header sticks to the top of
 * the window (or of the box that scrolls the table).
 */
export const TABLE =
  "w-full border-separate border-spacing-0 text-start text-sm text-ink [&>tbody>tr:hover]:bg-accent-tint [&>tbody>tr:last-child>*]:border-b-0 [&>tbody>tr>*]:border-b [&>tbody>tr>*]:border-line [&>tbody>tr>*]:px-3 [&>tbody>tr>*]:py-2 [&>tbody>tr>*]:text-start [&>tbody>tr>*]:align-top [&>tbody>tr>th]:font-medium [&>thead>tr>*]:sticky [&>thead>tr>*]:top-0 [&>thead>tr>*]:z-10 [&>thead>tr>*]:border-b [&>thead>tr>*]:border-line-strong [&>thead>tr>*]:bg-sunken [&>thead>tr>*]:px-3 [&>thead>tr>*]:py-2 [&>thead>tr>*]:text-start [&>thead>tr>*]:align-bottom [&>thead>tr>*]:font-semibold";

/** A {@link TABLE} that stands on the page rather than in a card. */
export const TABLE_CARD = `${TABLE} rounded-card border border-line bg-surface shadow-card [&>thead>tr>*]:first:rounded-ss-card [&>thead>tr>*]:last:rounded-se-card`;

/** Said where a list or table would be, when there is nothing to list. */
export const EMPTY =
  "w-full rounded-card border border-dashed border-line-strong px-4 py-6 text-center text-ink-muted";

/** A record's address or id: quiet small print, on one line. */
export const RECORD_ADDRESS = "max-w-full truncate font-mono text-xs text-ink-subtle";

/** A small status or category label. Combine with one of the `BADGE_*` tones. */
const BADGE =
  "inline-flex items-center gap-1 rounded-control border px-1.5 text-xs leading-5 font-medium";
/** Neutral: a class name, a count. */
export const BADGE_NEUTRAL = `${BADGE} border-line bg-sunken text-ink-muted`;
/** A draft: unfinished, hence the dashed border. */
export const BADGE_DRAFT = `${BADGE} border-dashed border-line-strong bg-surface text-ink`;
/** Something a person must look at: QA findings. */
export const BADGE_REVIEW = `${BADGE} border-review-line bg-review-tint text-review`;

/** Done, healthy, published. */
export const BADGE_SUCCESS = `${BADGE} border-success-line bg-success-tint text-success`;
/** Under way. */
export const BADGE_ACTIVE = `${BADGE} border-accent bg-accent-tint text-accent`;
export const BADGE_WARNING = `${BADGE} border-warning-line bg-warning-tint text-warning`;
export const BADGE_DANGER = `${BADGE} border-danger-line bg-danger-tint text-danger`;

/** Messages in the page: a tinted box with a heavier start edge. */
const MESSAGE = "rounded-control border border-s-4 px-3 py-2 text-ink";
export const MESSAGE_INFO = `${MESSAGE} border-accent-line border-s-accent bg-accent-tint`;
export const MESSAGE_SUCCESS = `${MESSAGE} border-success-line bg-success-tint`;
export const MESSAGE_WARNING = `${MESSAGE} border-warning-line bg-warning-tint`;
export const MESSAGE_ERROR = `${MESSAGE} border-danger-line bg-danger-tint`;

/** Controls on the application header (Yale Blue band). */
export const HEADER_BUTTON =
  "inline-flex min-h-8 min-w-8 items-center justify-center gap-1.5 rounded-control border border-white/50 px-2.5 py-1 text-sm font-medium text-white hover:bg-white/15 disabled:cursor-not-allowed disabled:opacity-60";

/**
 * The one action of the header that starts new work ("New record"): white with Yale Blue text
 * (12.2:1), so it is found at a glance among the outlined buttons.
 */
export const HEADER_PRIMARY_BUTTON =
  "inline-flex min-h-8 shrink-0 items-center justify-center gap-1.5 rounded-control border border-white bg-white px-2.5 py-1 text-sm font-semibold text-accent hover:bg-accent-tint-strong disabled:cursor-not-allowed disabled:opacity-60";

/** One item of the main navigation; `aria-current="page"` marks the current one. */
export const NAV_ITEM =
  "inline-flex min-h-8 shrink-0 items-center rounded-control px-2.5 py-1 text-sm font-medium text-white hover:bg-white/15 aria-[current=page]:bg-paper aria-[current=page]:font-semibold aria-[current=page]:text-accent max-lg:focus-visible:-outline-offset-3";
