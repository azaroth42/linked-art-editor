/**
 * What the editor shares with its drop targets and the Entity Workbench (Step 2.11): the drag in
 * progress, the targets it may go to, and the write that links a payload to a target.
 * `DropProvider` provides it; without it (widget tests, the Grid view) nothing is a target.
 */
import { useDroppable } from "@dnd-kit/core";
import { createContext, type DragEvent, useContext, useId } from "react";

import type { EntityLabelRouting } from "../vocab/useVocabBundle.ts";
import { carriesPayload, readDragData, type RefPayload } from "../workbench/refPayload.ts";
import type { DropTarget } from "./dropTargets.ts";

export interface EditorDrop {
  /** The payload being dragged (with `@dnd-kit`, or natively from this tab), or `null`. */
  active: RefPayload | null;
  /** The keys of the targets the active payload may be dropped on. */
  valid: ReadonlySet<string>;
  /** The slot ids that hold such a target (highlighted while dragging). */
  validSlots: ReadonlySet<string>;
  /** No writes (not connected, read-only, or without `edit_draft`). */
  disabled: boolean;
  /** The targets in the record for `payload` (none when `disabled`). */
  targetsFor: (payload: RefPayload, facts: EntityLabelRouting | null) => DropTarget[];
  /** The name of a target as the "Link to slot…" menu and announcements say it. */
  targetName: (target: DropTarget) => string;
  /** Write `payload` into `target` and announce the result. */
  link: (payload: RefPayload, target: DropTarget) => void;
  /** A native drag of `payload` started (`null`: it ended) in this tab. */
  setNativeActive: (payload: RefPayload | null) => void;
  /** A native drop on target `key` (the payload is read from the drop). */
  dropNative: (key: string, payload: RefPayload | null) => void;
}

export const EditorDropContext = createContext<EditorDrop | null>(null);

/** The editor's {@link EditorDrop}, or `null` outside one. */
export function useEditorDrop(): EditorDrop | null {
  return useContext(EditorDropContext);
}

/** The `@dnd-kit` id of the auto-expand zone of a collapsed section. */
export function sectionZoneId(sectionId: string): string {
  return `section:${sectionId}`;
}

/** Native drag handlers of a drop zone. */
export interface NativeDropHandlers {
  onDragOver: (event: DragEvent<HTMLElement>) => void;
  onDrop: (event: DragEvent<HTMLElement>) => void;
}

/** What {@link useDropZone} returns. */
export interface DropZone {
  /** Attach to the zone's element (`@dnd-kit` measures it). */
  setNodeRef: (element: HTMLElement | null) => void;
  /** A payload is being dragged. */
  dragging: boolean;
  /** The payload being dragged may be dropped here. */
  valid: boolean;
  /** It is over this zone right now (`@dnd-kit` drags). */
  isOver: boolean;
  handlers: NativeDropHandlers;
}

/**
 * Make an element the drop zone of target `key` (`null`: none): a `@dnd-kit` droppable while a
 * valid payload is dragged, and a native drop zone for payloads dragged from this tab or another
 * (a payload from another tab is checked on drop, as its data cannot be read before).
 */
export function useDropZone(key: string | null): DropZone {
  const drop = useEditorDrop();
  const fallback = useId();
  const valid = drop !== null && key !== null && drop.valid.has(key);
  const { setNodeRef, isOver } = useDroppable({ id: key ?? fallback, disabled: !valid });
  const accepts = (event: DragEvent<HTMLElement>): boolean =>
    drop !== null &&
    key !== null &&
    !drop.disabled &&
    carriesPayload(event.dataTransfer) &&
    (drop.active === null || drop.valid.has(key));
  return {
    setNodeRef,
    dragging: drop?.active !== null && drop?.active !== undefined,
    valid,
    isOver: valid && isOver,
    handlers: {
      onDragOver: (event) => {
        if (accepts(event)) {
          event.preventDefault();
          event.stopPropagation();
          event.dataTransfer.dropEffect = "link";
        }
      },
      onDrop: (event) => {
        if (accepts(event) && drop !== null && key !== null) {
          event.preventDefault();
          event.stopPropagation();
          drop.dropNative(key, readDragData(event.dataTransfer));
        }
      },
    },
  };
}

/**
 * Tailwind classes of a slot or target while a payload is dragged: valid ones outlined (solid
 * while the payload is over them), the others dimmed.
 */
export function zoneClass(dragging: boolean, valid: boolean, isOver: boolean): string {
  if (!dragging) {
    return "";
  }
  if (!valid) {
    return "opacity-50";
  }
  return `rounded outline-2 outline-offset-4 outline-blue-700 ${
    isOver ? "bg-blue-50 outline-solid" : "outline-dashed"
  }`;
}
