import { useDroppable } from "@dnd-kit/core";
import {
  type DragEvent,
  Fragment,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";

import type { ProfileSection, ProfileSlot } from "../api/hooks/editing.ts";
import { SECONDARY_BUTTON, SECTION_HEADING, SHEET_PART } from "../app/styles.ts";
import { useEntityLabels } from "../vocab/useEntityLabels.ts";
import { useLanguage, useWidgetEnv } from "../widgets/environment.ts";
import { localized } from "../widgets/vocab.ts";
import { carriesPayload } from "../workbench/refPayload.ts";
import { sectionZoneId, useDropZone, useEditorDrop, zoneClass } from "./dropContext.ts";
import { MoreFields } from "./MoreFields.tsx";
import { focusSlotFrame, useSlotFocus } from "./slotFocus.ts";
import { useUrlDrop } from "./useUrlDrop.ts";
import {
  classificationUris,
  FormReadyContext,
  inOrder,
  SlotListContext,
  type SlotOrder,
  slotOrder,
  useFilledCount,
} from "./valuesFirst.ts";
import { widgetFor } from "./widgets/registry.ts";

/** Hovering a collapsed section this long during a drag opens its details (spec §6.4). */
export const EXPAND_DELAY = 400;

/**
 * One slot's widget, in a frame that takes the focus when a diagnostic asks for the slot. While
 * a workbench item is dragged, a slot that takes it is outlined (`data-drop-valid="true"`) and
 * the others are dimmed (`"false"`); the frame is the slot's drop zone (`useDropZone`), except
 * for slots whose targets are inside it (an identifier's "Assigned by"). A link dragged from
 * elsewhere onto a `digital_object` or `entity_ref` slot is looked up and added to it
 * (`useUrlDrop`, Step 2.12). A `divided` slot follows `MoreFields`, which has the rule.
 */
function SlotFrame({ slot, divided }: { slot: ProfileSlot; divided: boolean }) {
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
      className={`w-full ${divided ? "" : "border-line not-first-of-type:border-t not-first-of-type:pt-5"} ${zoneClass(zone.dragging, highlighted, zone.isOver)}`}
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

const NO_URIS: string[] = [];
const NO_HOSTS: ReadonlyMap<string, string> = new Map();

/**
 * A section's slots, those that held a value when the list was mounted first (`valuesFirst.ts`,
 * issue #361). Until the record and the facts of its classifications are here the profile's
 * order stands; the order is then decided once. Entering the list first (as soon as it can be
 * edited, even before the Value Sets are here) keeps it as it is.
 */
function SlotList({ slots }: { slots: ProfileSlot[] }) {
  const env = useWidgetEnv();
  const ready = useContext(FormReadyContext);
  const [touched, setTouched] = useState(false);
  const [decided, setDecided] = useState<SlotOrder | null>(null);
  const waiting = ready && decided === null;
  const uris = useMemo(
    () => (waiting ? classificationUris(env.doc, slots) : NO_URIS),
    [waiting, env.doc, slots],
  );
  const labels = useEntityLabels(uris);
  if (touched && decided === null) {
    setDecided({ keys: slots.map((slot) => slot.id), divideBefore: null, hosts: NO_HOSTS });
  } else if (waiting && (labels.isError || uris.every((uri) => labels.known.has(uri)))) {
    setDecided(slotOrder(env, slots, labels));
  }
  const hosts = decided?.hosts ?? NO_HOSTS;
  const settled = decided !== null;
  const state = useMemo(() => ({ settled, touched, hosts }), [settled, touched, hosts]);
  return (
    <SlotListContext.Provider value={state}>
      <div
        className="flex w-full flex-col gap-5"
        onFocusCapture={(ready || !env.disabled) && !touched ? () => setTouched(true) : undefined}
      >
        {inOrder(slots, decided?.keys ?? [], (slot) => slot.id).map((slot) => {
          const divided = decided?.divideBefore === slot.id;
          return (
            <Fragment key={slot.id}>
              {divided && <MoreFields />}
              <SlotFrame slot={slot} divided={divided} />
            </Fragment>
          );
        })}
      </div>
    </SlotListContext.Provider>
  );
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

/** "Add details", with how many of the fields behind it hold a value, if any (issue #373). */
function AddDetailsLabel({ slots }: { slots: ProfileSlot[] }) {
  const { t } = useTranslation("editor");
  return t("profile.add_details", { count: useFilledCount(slots) });
}

/**
 * One profile section: its heading and slots. An `advanced` section shows only its heading
 * until "Add details" is pressed; in other sections only the `advanced` slots wait behind it.
 * The button says how many of the fields it hides hold a value ({@link AddDetailsLabel}).
 * Either list of slots shows those with a value first ({@link SlotList}).
 * A slot a diagnostic asks for (`slotFocus.ts`) opens the details it waits behind, and so does
 * hovering the section for {@link EXPAND_DELAY} while dragging a workbench item; while dragging,
 * the details button is outlined if a slot behind it takes the item.
 */
export function ProfileSectionView({ section }: { section: ProfileSection }) {
  const { t } = useTranslation("editor");
  const language = useLanguage();
  const { doc } = useWidgetEnv();
  const headingId = useId();
  const detailsId = useId();
  const [expanded, setExpanded] = useState(false);
  const advanced = section.advanced === true;
  const visible = advanced ? [] : section.slots.filter((slot) => !slot.advanced);
  const hidden = useMemo(
    () => (advanced ? section.slots : section.slots.filter((slot) => slot.advanced)),
    [advanced, section.slots],
  );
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
      className={`${SHEET_PART} flex flex-col gap-5`}
      onDragEnter={expandZone.onDragEnter}
      onDragLeave={expandZone.onDragLeave}
      onDrop={expandZone.onDrop}
    >
      <h3 id={headingId} className={SECTION_HEADING}>
        {localized(section.label, language)}
      </h3>
      {/* Another document (a new epoch after a publish) is the record opened again. */}
      {visible.length > 0 && <SlotList key={doc.guid} slots={visible} />}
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
              {expanded ? (
                t("profile.hide_details")
              ) : (
                <AddDetailsLabel key={doc.guid} slots={hidden} />
              )}
            </button>
          </div>
          <div id={detailsId} hidden={!expanded} className="w-full">
            {expanded && <SlotList key={doc.guid} slots={hidden} />}
          </div>
        </>
      )}
    </section>
  );
}
