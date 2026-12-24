import {
  type Announcements,
  type ClientRect,
  type CollisionDetection,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  MeasuringStrategy,
  PointerSensor,
  pointerWithin,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { type ReactNode, useCallback, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type * as Y from "yjs";

import type { ProfileSlot, UiProfile, VocabBundle } from "../api/hooks/editing.ts";
import { setScalar } from "../crdt/paths.ts";
import {
  useEntityLabels,
  useFetchEquivalents,
  useRememberMembership,
} from "../vocab/useEntityLabels.ts";
import { getVocabulary } from "../vocab/useVocabBundle.ts";
import { useLanguage } from "../widgets/environment.ts";
import { type EquivalentsOf, NO_EQUIVALENTS } from "../widgets/sameConcept.ts";
import { localized } from "../widgets/vocab.ts";
import { readPayload, type RefPayload } from "../workbench/refPayload.ts";
import { type EditorDrop, EditorDropContext } from "./dropContext.ts";
import { applyDrop, comparedUris, type DropTarget, dropTargets, isConcept } from "./dropTargets.ts";
import {
  addIntrospected,
  addToDigitalObjectSlot,
  type IntrospectResult,
  type IntrospectTarget,
  referenceClassFor,
} from "./introspection.ts";

interface DropProviderProps {
  /** The live draft, or `null` while there is none (nothing is a target). */
  doc: Y.Doc | null;
  profile: UiProfile | null;
  bundle: VocabBundle | null;
  /** `RecordSession.localOrigin`: drops are undoable like any other edit. */
  origin: object | null;
  /** The record's class (an `equivalent` added from a URL is a reference of this class). */
  recordClass: string | null;
  disabled: boolean;
  /** Say something in the page's polite live region. */
  onAnnounce: (message: string) => void;
  children: ReactNode;
}

const NO_URIS: string[] = [];

/** How an introspected URL is named in announcements: its title, else the URL. */
function resultName(result: IntrospectResult): string {
  return result.title === null || result.title === "" ? result.url : result.title;
}

/** Measure the drop zones while dragging, as they are enabled only then. */
const MEASURING = { droppable: { strategy: MeasuringStrategy.Always } };

function area(rect: ClientRect | undefined): number {
  return rect === undefined ? Infinity : rect.width * rect.height;
}

/**
 * The zone under the pointer, the innermost first: an identifier's "Assigned by" inside its
 * slot, a slot inside a collapsed section's zone.
 */
const innermostUnderPointer: CollisionDetection = (args) =>
  pointerWithin(args).sort(
    (first, second) =>
      area(args.droppableRects.get(first.id)) - area(args.droppableRects.get(second.id)),
  );

/** The payload a `@dnd-kit` draggable carries (`data.payload`). */
function draggedPayload(data: unknown): RefPayload | null {
  return typeof data === "object" && data !== null
    ? readPayload((data as { payload?: unknown }).payload)
    : null;
}

/**
 * The editor's drag-and-drop (Step 2.11): a `@dnd-kit` context for the Entity Workbench's items
 * and the form's drop zones, the drag in progress (also a native drag started in this tab), its
 * valid targets (`dropTargets.ts`), and the write a drop or "Link to slot…" makes, announced in
 * the page's polite live region. Writes carry the session's local origin, so Undo takes them
 * back.
 */
export function DropProvider({
  doc,
  profile,
  bundle,
  origin,
  recordClass,
  disabled,
  onAnnounce,
  children,
}: DropProviderProps) {
  const { t } = useTranslation("editor");
  const language = useLanguage();
  const remember = useRememberMembership();
  const fetchEquivalents = useFetchEquivalents();
  const [dragged, setDragged] = useState<RefPayload | null>(null);
  const [native, setNative] = useState<RefPayload | null>(null);
  const active = dragged ?? native;
  const conceptUris = useMemo(
    () => (active !== null && isConcept(active) ? [active.id] : NO_URIS),
    [active],
  );
  const labels = useEntityLabels(conceptUris);
  const activeFacts = active === null ? null : (labels.facts.get(active.id) ?? null);
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }));

  const targetsFor = useCallback(
    (payload: RefPayload, facts: Parameters<EditorDrop["targetsFor"]>[1]) =>
      doc === null || profile === null || disabled
        ? []
        : dropTargets(doc, payload, profile, bundle, facts),
    [doc, profile, bundle, disabled],
  );
  const activeTargets = useMemo(
    () => (active === null ? [] : targetsFor(active, activeFacts)),
    [active, activeFacts, targetsFor],
  );

  const targetName = useCallback(
    (target: DropTarget): string => {
      const slotLabel = localized(target.slot.label, language);
      switch (target.kind) {
        case "contributor":
          return t("widgets.production.contributors", { name: slotLabel });
        case "assigner":
          return t("widgets.identifier.assigned_by", {
            name: t("widgets.entry", { label: slotLabel, number: target.number ?? 1 }),
          });
        case "classification": {
          const card =
            target.vocabularyId === (target.slot.value_set ?? null)
              ? null
              : getVocabulary(bundle, target.vocabularyId);
          return card === null ? slotLabel : localized(card.label, language);
        }
        case "reference":
          return slotLabel;
      }
    },
    [t, language, bundle],
  );

  const link = useCallback(
    (payload: RefPayload, target: DropTarget) => {
      if (doc === null || origin === null || disabled) {
        return;
      }
      const name = targetName(target);
      const write = (equivalentsOf: EquivalentsOf) => {
        try {
          const result = applyDrop(doc, target, payload, origin, equivalentsOf);
          if (result === "added" && target.vocabularyId !== null) {
            remember(payload.id, target.vocabularyId);
          }
          onAnnounce(
            t(result === "added" ? "workbench.linked" : "workbench.already_linked", {
              name: payload._label,
              target: name,
            }),
          );
        } catch {
          onAnnounce(t("workbench.link_failed", { name: payload._label, target: name }));
        }
      };
      // A concept may be in the list by another address: ask before it is written.
      const compared = comparedUris(doc, target, payload);
      if (compared.length === 0) {
        write(NO_EQUIVALENTS);
      } else {
        void fetchEquivalents(compared).then(write);
      }
    },
    [doc, origin, disabled, targetName, remember, fetchEquivalents, onAnnounce, t],
  );

  const dropNative = useCallback(
    (key: string, payload: RefPayload | null) => {
      setNative(null);
      if (payload === null) {
        return;
      }
      const facts = labels.facts.get(payload.id) ?? null;
      const target = targetsFor(payload, facts).find((candidate) => candidate.key === key);
      if (target === undefined) {
        onAnnounce(t("workbench.not_here", { name: payload._label }));
      } else {
        link(payload, target);
      }
    },
    [labels.facts, targetsFor, link, onAnnounce, t],
  );

  const addUrl = useCallback(
    (result: IntrospectResult, target: IntrospectTarget) => {
      if (doc === null || origin === null || disabled || recordClass === null) {
        return;
      }
      const name = resultName(result);
      try {
        addIntrospected(doc, result, target, { recordClass, origin });
        onAnnounce(t("introspect.added", { name, target: t(`introspect.target.${target}`) }));
      } catch {
        onAnnounce(t("introspect.add_failed", { name }));
      }
    },
    [doc, origin, disabled, recordClass, onAnnounce, t],
  );

  const dropUrlOnSlot = useCallback(
    (slot: ProfileSlot, result: IntrospectResult) => {
      if (doc === null || origin === null || disabled) {
        return;
      }
      const name = resultName(result);
      const slotLabel = localized(slot.label, language);
      if (slot.widget === "digital_object") {
        try {
          const added = addToDigitalObjectSlot(doc, slot, result, { base: null, origin });
          onAnnounce(
            added === null
              ? t("workbench.not_here", { name })
              : t("workbench.linked", { name, target: slotLabel }),
          );
        } catch {
          onAnnounce(t("workbench.link_failed", { name, target: slotLabel }));
        }
        return;
      }
      const type = referenceClassFor(slot, result);
      const equivalent = result.fragments.equivalent?.id;
      const id = typeof equivalent === "string" ? equivalent : result.url;
      const payload: RefPayload | null = type === null ? null : { id, type, _label: name };
      const target =
        payload === null
          ? undefined
          : targetsFor(payload, null).find((candidate) => candidate.key === slot.id);
      if (payload === null || target === undefined) {
        onAnnounce(t("workbench.not_here", { name }));
      } else {
        link(payload, target);
      }
    },
    [doc, origin, disabled, language, targetsFor, link, onAnnounce, t],
  );

  const wktSlot = useMemo<ProfileSlot | null>(
    () =>
      profile?.sections
        .flatMap((section) => section.slots)
        .find((slot) => slot.widget === "wkt" && !slot.path.includes(".")) ?? null,
    [profile],
  );
  const setWkt = useCallback(
    (wkt: string) => {
      if (doc === null || origin === null || disabled || wktSlot === null) {
        return;
      }
      setScalar(doc, wktSlot.path, wkt, { origin });
      onAnnounce(t("introspect.wkt_set", { target: localized(wktSlot.label, language) }));
    },
    [doc, origin, disabled, wktSlot, onAnnounce, t, language],
  );

  const value = useMemo<EditorDrop>(
    () => ({
      active,
      valid: new Set(activeTargets.map((target) => target.key)),
      validSlots: new Set(activeTargets.map((target) => target.slotId)),
      disabled: disabled || doc === null || origin === null,
      targetsFor,
      targetName,
      link,
      setNativeActive: setNative,
      dropNative,
      announce: onAnnounce,
      addUrl,
      dropUrlOnSlot,
      wktSlot,
      setWkt,
    }),
    [
      active,
      activeTargets,
      disabled,
      doc,
      origin,
      targetsFor,
      targetName,
      link,
      dropNative,
      onAnnounce,
      addUrl,
      dropUrlOnSlot,
      wktSlot,
      setWkt,
    ],
  );

  const labelOf = (data: unknown) => draggedPayload(data)?._label ?? "";
  const targetOf = (id: string | number | undefined) =>
    activeTargets.find((target) => target.key === id);
  const announcements: Announcements = {
    onDragStart: ({ active: item }) =>
      t("workbench.dnd.picked_up", { name: labelOf(item.data.current) }),
    onDragOver: ({ active: item, over }) => {
      const target = targetOf(over?.id);
      return target === undefined
        ? undefined
        : t("workbench.dnd.over", { name: labelOf(item.data.current), target: targetName(target) });
    },
    // The result of the drop is announced in the page's live region.
    onDragEnd: () => undefined,
    onDragCancel: ({ active: item }) =>
      t("workbench.dnd.cancelled", { name: labelOf(item.data.current) }),
  };

  const onDragStart = ({ active: item }: DragStartEvent) => {
    setDragged(draggedPayload(item.data.current));
  };
  const onDragEnd = ({ active: item, over }: DragEndEvent) => {
    const payload = draggedPayload(item.data.current);
    const target = targetOf(over?.id);
    setDragged(null);
    if (payload !== null && target !== undefined) {
      link(payload, target);
    }
  };

  return (
    <EditorDropContext.Provider value={value}>
      <DndContext
        sensors={sensors}
        collisionDetection={innermostUnderPointer}
        // The zones are enabled once the drag has started (they depend on what is dragged).
        measuring={MEASURING}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
        onDragCancel={() => setDragged(null)}
        accessibility={{
          announcements,
          screenReaderInstructions: { draggable: t("workbench.dnd.instructions") },
        }}
      >
        {children}
        <DragOverlay dropAnimation={null}>
          {dragged === null ? null : (
            <div className="rounded-control border border-accent bg-surface px-3 py-1 text-ink shadow-popover">
              {dragged._label}
            </div>
          )}
        </DragOverlay>
      </DndContext>
    </EditorDropContext.Provider>
  );
}
