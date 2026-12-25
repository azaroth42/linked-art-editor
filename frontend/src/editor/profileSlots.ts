/**
 * What `ProfileRenderer` and the Grid view (Step 2.8) share about a UI Profile: its slots in
 * form order, and the widget environment its slots are drawn in.
 */
import { useMemo } from "react";
import type * as Y from "yjs";

import type { ProfileSlot, UiProfile, VocabBundle } from "../api/hooks/editing.ts";
import type { EquivalentsOf } from "../vocab/concepts.ts";
import { classificationGroups } from "../widgets/classifications.ts";
import type { WidgetEnv } from "../widgets/environment.ts";
import { withEventParts } from "./eventParts.ts";

export interface SlotsOptions {
  /** Include the slots of `advanced` sections and the `advanced` slots (default: no). */
  advanced?: boolean;
}

/**
 * The slots of `profile` in the order the form shows them: section by section. Without
 * `advanced`, only what the form shows before "Add details" is pressed.
 */
export function slotsFor(
  profile: UiProfile,
  { advanced = false }: SlotsOptions = {},
): ProfileSlot[] {
  return profile.sections.flatMap((section) =>
    !advanced && section.advanced === true
      ? []
      : section.slots.filter((slot) => advanced || !slot.advanced),
  );
}

/** A column of the Grid view: a slot, and the heading the profile gives it. */
export interface GridColumnSlot {
  slot: ProfileSlot;
  label: Record<string, string>;
}

/**
 * The Grid view's columns for `profile`: its `grid_columns` in order (each heading defaults to
 * the slot label), or, without them, every slot the form shows before "Add details". A column
 * may name the date, place or agents of a single event slot (`eventParts.ts`: `birth_date`).
 */
export function gridColumnsFor(profile: UiProfile): GridColumnSlot[] {
  const columns = profile.grid_columns ?? null;
  if (columns === null || columns.length === 0) {
    return slotsFor(profile).map((slot) => ({ slot, label: slot.label }));
  }
  const byId = new Map(
    withEventParts(slotsFor(profile, { advanced: true })).map((slot) => [slot.id, slot]),
  );
  return columns.flatMap((column) => {
    const slot = byId.get(column.slot);
    return slot === undefined ? [] : [{ slot, label: column.label ?? slot.label }];
  });
}

export interface ProfileEnvOptions {
  profile: UiProfile;
  doc: Y.Doc;
  /** `RecordSession.localOrigin`: every write carries it so that undo tracks it. */
  origin: object;
  disabled: boolean;
  bundle: VocabBundle | null;
  /** What the concept records here state (`useRecognisedConcepts`, read once by the page). */
  known: EquivalentsOf;
  refLabels: ReadonlyMap<string, string>;
  profileClasses: ReadonlySet<string> | null;
}

/** The {@link WidgetEnv} of one record's slots under `profile` (memoized). */
export function useProfileWidgetEnv({
  profile,
  doc,
  origin,
  disabled,
  bundle,
  known,
  refLabels,
  profileClasses,
}: ProfileEnvOptions): WidgetEnv {
  const groups = useMemo(() => classificationGroups(profile, bundle), [profile, bundle]);
  return useMemo<WidgetEnv>(
    () => ({
      doc,
      origin,
      disabled,
      recordClass: profile.class,
      bundle,
      known,
      refLabels,
      classificationGroups: groups,
      profileClasses,
    }),
    [doc, origin, disabled, profile.class, bundle, known, refLabels, groups, profileClasses],
  );
}
