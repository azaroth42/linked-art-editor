import { useDraggable } from "@dnd-kit/core";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { useEditorDrop } from "../editor/dropContext.ts";
import { SMALL_BUTTON } from "../widgets/styles.ts";
import { LinkToSlotMenu } from "./LinkToSlotMenu.tsx";
import { payloadOf, type WorkbenchEntity, writeDragData } from "./refPayload.ts";

interface WorkbenchItemProps {
  entity: WorkbenchEntity;
  /** The list the item is in (`@dnd-kit` ids are unique per list). */
  list: string;
  pinned: boolean;
  onTogglePin: () => void;
}

/** Six dots: the grip an item is dragged by. */
function GripIcon() {
  return (
    <svg viewBox="0 0 12 16" className="size-4" fill="currentColor" aria-hidden="true">
      {[3, 8, 13].flatMap((y) => [
        <circle key={`a${String(y)}`} cx="3" cy={y} r="1.5" />,
        <circle key={`b${String(y)}`} cx="9" cy={y} r="1.5" />,
      ])}
    </svg>
  );
}

/**
 * One record in the Entity Workbench: its label (a link to its editor) and class, "Link to
 * slot…", and a pin toggle. It is dragged by its grip with `@dnd-kit` onto a slot of the open
 * record; the label link is also a native HTML5 drag carrying the reference as
 * `application/x-linked-art-ref+json` and `text/uri-list`, for another tab or window. The grip is
 * for pointers only: "Link to slot…" is the keyboard and single-pointer equivalent.
 */
export function WorkbenchItem({ entity, list, pinned, onTogglePin }: WorkbenchItemProps) {
  const { t } = useTranslation("editor");
  const drop = useEditorDrop();
  const payload = payloadOf(entity);
  const { setNodeRef, listeners, isDragging } = useDraggable({
    id: `${list}:${entity.id}`,
    data: { payload },
    disabled: drop === null || drop.disabled,
  });
  const className = t(`classes.${entity.type}`, { defaultValue: entity.type });
  const label = <span className="break-words">{entity._label}</span>;
  return (
    <li
      className={`flex flex-col gap-2 rounded-control border border-line bg-paper p-2 ${
        isDragging ? "opacity-60" : ""
      }`}
      data-testid="workbench-item"
    >
      <div className="flex items-start gap-2">
        <span
          ref={setNodeRef}
          {...listeners}
          className="flex min-h-6 min-w-6 cursor-grab touch-none items-center justify-center text-ink-muted"
          data-testid="workbench-grip"
        >
          <GripIcon />
        </span>
        <div className="flex min-w-0 flex-col">
          {entity.recordId === null ? (
            label
          ) : (
            <Link
              to={`/edit/${entity.recordId}`}
              className="font-medium text-accent underline decoration-accent-line underline-offset-4 hover:text-accent-hover hover:decoration-current"
              draggable
              onDragStart={(event) => {
                writeDragData(event.dataTransfer, payload);
                drop?.setNativeActive(payload);
              }}
              onDragEnd={() => drop?.setNativeActive(null)}
            >
              {label}
            </Link>
          )}
          <span className="text-sm text-ink-muted">{className}</span>
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <LinkToSlotMenu payload={payload} />
        <button
          type="button"
          className={SMALL_BUTTON}
          aria-pressed={pinned}
          aria-label={t("workbench.pin_named", { name: entity._label })}
          onClick={onTogglePin}
        >
          {t("workbench.pin")}
        </button>
      </div>
    </li>
  );
}
