import type { ReactNode } from "react";

interface DualPaneProps {
  /** Accessible name of the start pane (a `<section>` region). */
  startLabel: string;
  /** Accessible name of the end pane. */
  endLabel: string;
  start: ReactNode;
  end: ReactNode;
}

/**
 * Two records side by side (the merge workbench, Step 2.6; later the split and proposal views):
 * two labelled regions, stacked on narrow screens. Logical properties only (conventions §5).
 */
export function DualPane({ startLabel, endLabel, start, end }: DualPaneProps) {
  return (
    <div className="grid w-full gap-4 md:grid-cols-2" data-testid="dual-pane">
      <section aria-label={startLabel} className="min-w-0 rounded border border-slate-300 p-4">
        {start}
      </section>
      <section aria-label={endLabel} className="min-w-0 rounded border border-slate-300 p-4">
        {end}
      </section>
    </div>
  );
}
