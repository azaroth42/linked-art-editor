import { type DragEvent, type ReactNode, useState } from "react";
import { useTranslation } from "react-i18next";

import { DisclosureIcon } from "../app/DisclosureIcon.tsx";
import { SECONDARY_BUTTON } from "../app/styles.ts";
import { mayCarryUrl, urlFromDataTransfer } from "./introspection.ts";

/** One tool of the record: a button on the bar, and the area it opens under it. */
export interface RecordTool {
  id: string;
  label: string;
  /** The `id` of the area the button shows and hides (`aria-controls`). */
  controls: string;
  open: boolean;
  /** Said after the label while there is something to say: the findings, for the checks. */
  note?: ReactNode;
}

interface RecordToolsBarProps {
  tools: readonly RecordTool[];
  onToggle: (id: string) => void;
  /** A web address was dropped on the bar; no drop target without it. */
  onDropUrl?: ((url: string) => void) | null;
}

/**
 * The tools of a record as one bar above its form (issue #392): checks and diagram, adding from a
 * web address, references and comments. Each starts closed, so that the form starts on the first
 * screen; its button opens the area under the bar (`aria-expanded`, `aria-controls`). The areas
 * stay rendered while closed: the checks go on running, and what they find is counted on the
 * button, so that nothing is found without being shown.
 *
 * A web address may be dropped on the bar itself, as on the drop zone of the open area.
 */
export function RecordToolsBar({ tools, onToggle, onDropUrl = null }: RecordToolsBarProps) {
  const { t } = useTranslation("editor");
  const [over, setOver] = useState(false);
  const onDragOver = (event: DragEvent<HTMLElement>) => {
    if (onDropUrl !== null && mayCarryUrl(event.dataTransfer)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      setOver(true);
    }
  };
  const onDrop = (event: DragEvent<HTMLElement>) => {
    setOver(false);
    const dropped = onDropUrl === null ? null : urlFromDataTransfer(event.dataTransfer);
    if (dropped !== null) {
      event.preventDefault();
      onDropUrl?.(dropped);
    }
  };
  return (
    <div
      role="group"
      aria-label={t("areas.tools")}
      data-testid="record-tools"
      className={`flex w-full flex-wrap items-center gap-x-3 gap-y-2 rounded-card border px-4 py-2.5 shadow-card ${
        over ? "border-accent bg-accent-tint-strong" : "border-accent-line bg-accent-tint"
      }`}
      onDragOver={onDragOver}
      onDragLeave={() => setOver(false)}
      onDrop={onDrop}
    >
      {tools.map((tool) => (
        <button
          key={tool.id}
          type="button"
          className={`${SECONDARY_BUTTON} gap-2`}
          aria-expanded={tool.open}
          aria-controls={tool.controls}
          data-tool={tool.id}
          onClick={() => onToggle(tool.id)}
        >
          <DisclosureIcon open={tool.open} />
          {tool.label}
          {tool.note}
        </button>
      ))}
    </div>
  );
}
