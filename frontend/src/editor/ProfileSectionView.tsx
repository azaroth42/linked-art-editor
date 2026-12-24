import { useDroppable } from "@dnd-kit/core";
import { type DragEvent, useCallback, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type { ProfileSection, ProfileSlot } from "../api/hooks/editing.ts";
import { CARD, SECONDARY_BUTTON, SECTION_HEADING } from "../app/styles.ts";
import { useLanguage } from "../widgets/environment.ts";
import { localized } from "../widgets/vocab.ts";
import { carriesPayload } from "../workbench/refPayload.ts";
import { sectionZoneId, useDropZone, useEditorDrop, zoneClass } from "./dropContext.ts";
import { focusSlotFrame, useSlotFocus } from "./slotFocus.ts";
import { useUrlDrop } from "./useUrlDrop.ts";
import { widgetFor } from "./widgets/registry.ts";

/** Hovering a collapsed section this long during a drag opens its details (spec §6.4). */
export const EXPAND_DELAY = 400;

/**
 * One slot's widget, in a frame that takes the focus when a diagnostic asks for the slot. While
 * a workbench item is dragged, a slot that takes it is outlined (`data-drop-valid="true"`) and
 * the others are dimmed (`"false"`); the frame is the slot's drop zone (`useDropZone`), except
 * for slots whose targets are inside it (an identifier's "Assigned by"). A link dragged from
 * elsewhere onto a `digital_object` or `entity_ref` slot is looked up and added to it
 * (`useUrlDrop`, Step 2.12).
 */
function SlotFrame({ slot }: { slot: ProfileSlot }) {
  const Widget = widgetFor(slot.widget);
  const frame = useRef<HTMLDivElement | null>(null);
  const { request, done } = useSlotFocus();
  const drop = useEditorDrop();
  const zone = useDropZone(slot.id);
  const urlDrop = useUrlDrop(slot);
  const { setNodeRef } = zone;
  const setFrame = useCallback(
    (element: HTMLDivElement | null) => {
      frame.current = element;
      setNodeRef(element);
    },
    [setNodeRef],
  );
  const highlighted = drop?.validSlots.has(slot.id) ?? false;
  useEffect(() => {
    if (request?.slotId === slot.id && frame.current !== null) {
      focusSlotFrame(frame.current);
      done(request.nonce);
    }
  }, [request, slot.id, done]);
  return (
    // The frame itself is focused only when the slot has no control to focus. It is a drop zone
    // for pointer drags; "Link to slot…" in the workbench is the keyboard equivalent.
    <div
      ref={setFrame}
      data-slot={slot.id}
      data-drop-valid={zone.dragging ? String(highlighted) : undefined}
      tabIndex={-1}
      className={`w-full border-line not-first-of-type:border-t not-first-of-type:pt-5 ${zoneClass(zone.dragging, highlighted, zone.isOver)}`}
      aria-busy={urlDrop.busy || undefined}
      onDragOver={(event) => {
        zone.handlers.onDragOver(event);
        urlDrop.onDragOver(event);
      }}
      onDrop={(event) => {
        zone.handlers.onDrop(event);
        urlDrop.onDrop(event);
      }}
    >
      <Widget slot={slot} base={null} />
    </div>
  );
}

function renderSlot(slot: ProfileSlot) {
  return <SlotFrame key={slot.id} slot={slot} />;
}

/**
 * Open a collapsed section after {@link EXPAND_DELAY} of hovering it with a payload, by a
 * `@dnd-kit` drag (the section is a zone while collapsed) or a native one.
 */
function useExpandOnHover(sectionId: string, collapsed: boolean, expand: () => void) {
  const drop = useEditorDrop();
  const dragging = drop?.active !== null && drop?.active !== undefined;
  const { setNodeRef, isOver } = useDroppable({
    id: sectionZoneId(sectionId),
    disabled: !collapsed || !dragging,
  });
  const [nativeOver, setNativeOver] = useState(false);
  const hovering = collapsed && ((dragging && isOver) || nativeOver);
  useEffect(() => {
    if (!hovering) {
      return;
    }
    const timer = setTimeout(expand, EXPAND_DELAY);
    return () => clearTimeout(timer);
  }, [hovering, expand]);
  useEffect(() => {
    if (!collapsed) {
      setNativeOver(false);
    }
  }, [collapsed]);
  return {
    setNodeRef,
    onDragEnter: (event: DragEvent<HTMLElement>) => {
      if (collapsed && carriesPayload(event.dataTransfer)) {
        setNativeOver(true);
      }
    },
    onDragLeave: (event: DragEvent<HTMLElement>) => {
      const next = event.relatedTarget;
      if (!(next instanceof Node && event.currentTarget.contains(next))) {
        setNativeOver(false);
      }
    },
    onDrop: () => setNativeOver(false),
  };
}

/**
 * One profile section: its heading and slots. An `advanced` section shows only its heading
 * until "Add details" is pressed; in other sections only the `advanced` slots wait behind it.
 * A slot a diagnostic asks for (`slotFocus.ts`) opens the details it waits behind, and so does
 * hovering the section for {@link EXPAND_DELAY} while dragging a workbench item; while dragging,
 * the details button is outlined if a slot behind it takes the item.
 */
export function ProfileSectionView({ section }: { section: ProfileSection }) {
  const { t } = useTranslation("editor");
  const language = useLanguage();
  const headingId = useId();
  const detailsId = useId();
  const [expanded, setExpanded] = useState(false);
  const advanced = section.advanced === true;
  const visible = advanced ? [] : section.slots.filter((slot) => !slot.advanced);
  const hidden = advanced ? section.slots : section.slots.filter((slot) => slot.advanced);
  const { request } = useSlotFocus();
  const wanted = request !== null && hidden.some((slot) => slot.id === request.slotId);
  useEffect(() => {
    if (wanted) {
      setExpanded(true);
    }
  }, [wanted, request]);
  const drop = useEditorDrop();
  const dragging = drop?.active !== null && drop?.active !== undefined;
  const collapsed = hidden.length > 0 && !expanded;
  const expand = useCallback(() => setExpanded(true), []);
  const expandZone = useExpandOnHover(section.id, collapsed, expand);
  const hiddenValid = collapsed && hidden.some((slot) => drop?.validSlots.has(slot.id) === true);
  return (
    <section
      ref={expandZone.setNodeRef}
      aria-labelledby={headingId}
      data-section={section.id}
      className={`${CARD} flex w-full flex-col gap-5 sm:p-6`}
      onDragEnter={expandZone.onDragEnter}
      onDragLeave={expandZone.onDragLeave}
      onDrop={expandZone.onDrop}
    >
      <h2 id={headingId} className={SECTION_HEADING}>
        {localized(section.label, language)}
      </h2>
      {visible.map(renderSlot)}
      {hidden.length > 0 && (
        <>
          <div
            data-drop-valid={dragging && collapsed ? String(hiddenValid) : undefined}
            className={collapsed ? zoneClass(dragging, hiddenValid, false) : ""}
          >
            <button
              type="button"
              className={SECONDARY_BUTTON}
              aria-expanded={expanded}
              aria-controls={detailsId}
              onClick={() => setExpanded((open) => !open)}
            >
              {t(expanded ? "profile.hide_details" : "profile.add_details")}
            </button>
          </div>
          <div id={detailsId} hidden={!expanded} className="flex w-full flex-col gap-5">
            {expanded && hidden.map(renderSlot)}
          </div>
        </>
      )}
    </section>
  );
}
