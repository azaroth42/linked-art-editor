/**
 * The chevron of a heading that opens a panel (`aria-expanded`): points to the text's end while
 * closed (mirrored right to left) and down while open. Decorative: the button says its state.
 */
export function DisclosureIcon({ open }: { open: boolean }) {
  return (
    <svg
      viewBox="0 0 12 12"
      className={`size-3 shrink-0 text-ink-muted transition-transform ${open ? "rotate-90" : "rtl:rotate-180"}`}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="m4.5 2.5 3.5 3.5-3.5 3.5" />
    </svg>
  );
}
