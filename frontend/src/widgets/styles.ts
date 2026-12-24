/**
 * Tailwind class lists shared by the widgets (docs/design.md). Every control is at least 24×24
 * CSS px (`min-h-6 min-w-6`, WCAG 2.5.8); only logical direction utilities are used (conventions
 * §5).
 */

/**
 * A slot: a fieldset whose legend is the slot label. The section's card holds it, so it has no
 * box of its own; a slot inside another (an identifier's "Assigned by") is set off by a rule at
 * its start edge. Inside an entry the entry's own box does that, so deeper slots get no rule and no
 * indent, and a nested entry changes ground instead: the levels do not become a staircase.
 */
export const SLOT =
  "flex w-full min-w-0 flex-col gap-2 in-[fieldset]:border-s-2 in-[fieldset]:border-line in-[fieldset]:ps-3 [.entry_&]:border-s-0 [.entry_&]:ps-0 [fieldset+&]:mt-4";

/** The legend of a slot. */
export const SLOT_LEGEND = "mb-1 font-semibold text-ink";

/** The label of a slot that is one control: as a legend; inside another slot, as a label. */
export const SLOT_LABEL = "font-semibold text-ink in-[fieldset]:text-sm in-[fieldset]:font-medium";

/** Help text under a legend or label. */
export const HELP = "text-sm text-ink-muted";

/** A label above a control. */
export const LABEL = "text-sm font-medium text-ink";

const CONTROL =
  "rounded-control border border-line-strong bg-surface text-ink hover:border-ink-muted aria-invalid:border-danger aria-invalid:bg-danger-tint disabled:cursor-not-allowed disabled:border-line disabled:bg-sunken disabled:text-ink-muted";

/** A one-line text or number input. */
export const INPUT = `min-h-6 w-full px-2.5 py-1.5 ${CONTROL}`;

/** A multi-line text input. */
export const TEXTAREA = `min-h-16 w-full px-2.5 py-1.5 ${CONTROL}`;

/** A select. */
export const SELECT = `min-h-6 max-w-full py-1.5 ps-2.5 pe-8 ${CONTROL}`;

/** One entry of a multi-valued slot. */
export const ENTRY =
  "entry flex flex-col gap-3 rounded-control border border-line bg-sunken p-3 [.entry_&]:bg-surface";

/** A row of controls that wraps. */
export const ROW = "flex flex-wrap items-end gap-3";

/** A labelled control in a {@link ROW}. */
export const FIELD = "flex flex-col gap-1";

/** A small secondary button (add). */
export const SMALL_BUTTON =
  "inline-flex min-h-6 min-w-6 items-center justify-center rounded-control border border-line-strong bg-surface px-2.5 py-1 text-sm font-medium text-ink hover:border-accent hover:bg-accent-tint hover:text-accent active:bg-accent-tint-strong disabled:cursor-not-allowed disabled:border-line disabled:bg-transparent disabled:text-ink-faint";

/** Removing one entry or value: quiet, because a long record has one beside everything. */
export const REMOVE_BUTTON =
  "inline-flex min-h-6 min-w-6 items-center justify-center rounded-control px-2 py-1 text-sm font-medium text-ink-muted underline decoration-line-strong underline-offset-4 hover:bg-danger-tint hover:text-danger hover:decoration-current disabled:cursor-not-allowed disabled:text-ink-faint disabled:no-underline";

/** A toggle pill; `aria-pressed` styles the pressed state. */
export const PILL =
  "inline-flex min-h-6 min-w-6 items-center rounded-full border border-line-strong bg-surface px-3 py-1 text-sm text-ink hover:border-accent hover:bg-accent-tint aria-pressed:border-accent aria-pressed:bg-accent aria-pressed:font-medium aria-pressed:text-white aria-pressed:hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60 aria-disabled:cursor-not-allowed aria-disabled:border-line aria-disabled:text-ink-muted aria-disabled:hover:border-line aria-disabled:hover:bg-surface";

/** An inline error under a control. */
export const ERROR = "text-sm font-medium text-danger";

/** A removable value chip (a button: click, `Delete` or `Backspace` removes it). */
export const CHIP =
  "inline-flex min-h-6 min-w-6 items-center gap-1.5 rounded-full border border-accent-line bg-accent-tint px-3 py-1 text-sm text-ink hover:border-accent hover:bg-accent-tint-strong disabled:cursor-not-allowed disabled:opacity-60";

/** A small status badge inside a pill or chip ("deprecated"). */
export const BADGE = "rounded-control border border-current px-1 text-xs font-medium";

/** A drop-down list of options under a combobox. */
export const LISTBOX =
  "absolute inset-x-0 top-full z-10 mt-1 max-h-72 overflow-auto rounded-control border border-line-strong bg-surface py-1 shadow-popover";

/** One option of a {@link LISTBOX}; `aria-selected` marks the active one. */
export const OPTION =
  "min-h-6 cursor-pointer px-3 py-1.5 text-ink hover:bg-accent-tint aria-selected:bg-accent-tint-strong aria-disabled:cursor-not-allowed aria-disabled:text-ink-muted aria-disabled:hover:bg-transparent aria-disabled:aria-selected:bg-accent-tint";

/** One reference of a field: a row of its own, so that its address is not read with another's. */
export const REFERENCE =
  "flex flex-wrap items-center gap-x-3 gap-y-1 rounded-control border border-line bg-sunken px-3 py-1.5 [.entry_&]:bg-surface";

const ADDRESS =
  "min-h-6 max-w-full wrap-anywhere leading-6 text-ink-subtle [a&]:underline [a&]:decoration-line-strong [a&]:underline-offset-2 [a&]:hover:text-accent";

/** The address of a reference, under its label. */
export const REFERENCE_ADDRESS = `${ADDRESS} text-xs`;

/** The address of a reference that has no label, in the label's place. */
export const REFERENCE_ADDRESS_NAME = `${ADDRESS} text-sm`;

/** The control that opens a reference's card: an "i" in a circle, blue because it can be used. */
export const CARD_BUTTON =
  "inline-flex min-h-6 min-w-6 items-center justify-center rounded-full text-accent hover:bg-accent-tint-strong aria-expanded:bg-accent-tint-strong";

/** A reference's card: over the page, beside its control (`cardPosition.ts`). */
export const REFERENCE_CARD =
  "fixed z-30 flex max-h-[min(32rem,80vh)] w-88 max-w-[calc(100vw-1rem)] flex-col gap-2.5 overflow-y-auto rounded-card border border-line-strong bg-surface p-4 text-start text-sm font-normal text-ink shadow-popover";
