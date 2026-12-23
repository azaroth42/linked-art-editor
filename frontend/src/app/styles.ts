/**
 * The shared Tailwind class lists of the application (docs/design.md); the form controls are in
 * `widgets/styles.ts`. Colours are the semantic tokens of `index.css`. Interactive targets are at
 * least 24×24 CSS px (`min-h-6 min-w-6`, WCAG 2.5.8); only logical direction utilities are used
 * (conventions §5).
 */

const BUTTON =
  "inline-flex min-h-6 min-w-6 items-center justify-center gap-1.5 rounded-control border text-sm leading-5 font-medium disabled:cursor-not-allowed";

/** What a disabled button of any kind looks like. */
const DISABLED = "disabled:border-line disabled:bg-sunken disabled:text-ink-faint";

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
  "font-serif text-3xl leading-tight font-semibold tracking-tight text-ink";

/** The heading of a section of a page or form. */
export const SECTION_HEADING = "font-serif text-xl leading-snug font-semibold text-ink";

/** The heading of a panel beside or above the main content (checks, comments, diagram). */
export const PANEL_HEADING = "text-base font-semibold text-ink";

/** A surface that groups related content. */
export const CARD = "rounded-card border border-line bg-surface p-4 shadow-card";

/**
 * A modal `<dialog>`: set its width (`max-w-md`) where it is used. The overlay is warm ink, and
 * the focus ring is reset for a dialog that lives in the header.
 */
export const DIALOG =
  "m-auto w-full rounded-card bg-surface p-6 text-ink shadow-dialog [--focus-ring:var(--color-focus)] backdrop:bg-ink/50";

/** A small status or category label. Combine with one of the `BADGE_*` tones. */
const BADGE =
  "inline-flex items-center gap-1 rounded-control border px-1.5 text-xs leading-5 font-medium";
/** Neutral: a class name, a count. */
export const BADGE_NEUTRAL = `${BADGE} border-line bg-sunken text-ink-muted`;
/** A draft: unfinished, hence the dashed border. */
export const BADGE_DRAFT = `${BADGE} border-dashed border-line-strong bg-surface text-ink`;
/** Something a person must look at: QA findings. */
export const BADGE_REVIEW = `${BADGE} border-review-line bg-review-tint text-review`;

/** Messages in the page: a tinted box with a heavier start edge. */
const MESSAGE = "rounded-control border border-s-4 px-3 py-2 text-ink";
export const MESSAGE_INFO = `${MESSAGE} border-accent-line border-s-accent bg-accent-tint`;
export const MESSAGE_WARNING = `${MESSAGE} border-warning-line bg-warning-tint`;
export const MESSAGE_ERROR = `${MESSAGE} border-danger-line bg-danger-tint`;

/** Controls on the application header (Yale Blue band). */
export const HEADER_BUTTON =
  "inline-flex min-h-8 min-w-8 items-center justify-center gap-1.5 rounded-control border border-white/50 px-2.5 py-1 text-sm font-medium text-white hover:bg-white/15 disabled:cursor-not-allowed disabled:opacity-60";

/** One item of the main navigation; `aria-current="page"` marks the current one. */
export const NAV_ITEM =
  "inline-flex min-h-8 items-center rounded-control px-2.5 py-1 text-sm font-medium text-white hover:bg-white/15 aria-[current=page]:bg-paper aria-[current=page]:font-semibold aria-[current=page]:text-accent";
