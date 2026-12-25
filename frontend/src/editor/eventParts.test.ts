import { describe, expect, it } from "vitest";

import type { UiProfile } from "../api/hooks/editing.ts";
import { BUNDLE, draft, ORIGIN, projected, slot } from "../widgets/testing.tsx";
import type { RefPayload } from "../workbench/refPayload.ts";
import { applyDrop, dropTargets, validTargets } from "./dropTargets.ts";
import { eventNodeClass, eventParts, withEventParts } from "./eventParts.ts";
import { gridColumnsFor } from "./profileSlots.ts";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

// Issues #199 and #200: a single event slot (a birth, a formation) is one widget in the form; its
// date, place and agents are slots of their own for the Grid, CSV import and drops. The same
// table as `backend/tests/profiles/test_event_parts.py`.

const BIRTH = slot({
  id: "birth",
  label: { en: "Birth" },
  path: "born",
  widget: "event",
  multiple: false,
});
const DEATH = slot({ id: "death", path: "died", widget: "event", multiple: false });
const FORMATION = slot({
  id: "formation",
  label: { en: "Formation" },
  path: "formed_by",
  widget: "event",
  multiple: false,
});
const DISSOLUTION = slot({
  id: "dissolution",
  path: "dissolved_by",
  widget: "event",
  multiple: false,
});
const MEMBER_OF = slot({
  id: "member_of",
  path: "member_of",
  widget: "entity_ref",
  allowed_classes: ["Group"],
});

function profile(cls: string, ...slots: UiProfile["sections"][number]["slots"]): UiProfile {
  return {
    class: cls,
    version: 1,
    sections: [{ id: "life", label: { en: "Life" }, advanced: false, slots }],
    grid_columns: null,
  };
}

const PLACE: RefPayload = { id: "https://data.test/id/leiden", type: "Place", _label: "Leiden" };
const PERSON: RefPayload = {
  id: "https://data.test/id/trumbull",
  type: "Person",
  _label: "John Trumbull",
};
const GROUP: RefPayload = { id: "https://data.test/id/yale", type: "Group", _label: "Yale" };

function table(slots: Parameters<typeof eventParts>[0][]) {
  return slots.flatMap((event) =>
    eventParts(event).map(({ slot: part, field }) => [
      part.id,
      field,
      part.widget,
      part.path,
      part.allowed_classes ?? null,
      part.multiple,
    ]),
  );
}

describe("eventParts", () => {
  it("gives a birth and a death a date and a place, with the ids of the slots they replace", () => {
    expect(table([BIRTH, DEATH])).toEqual([
      ["birth_date", "date", "edtf", "born.timespan", null, false],
      ["birth_place", "place", "entity_ref", "born.took_place_at", ["Place"], true],
      ["death_date", "date", "edtf", "died.timespan", null, false],
      ["death_place", "place", "entity_ref", "died.took_place_at", ["Place"], true],
    ]);
  });

  it("gives a formation its agents too, and a dissolution none", () => {
    expect(table([FORMATION, DISSOLUTION])).toEqual([
      ["formation_date", "date", "edtf", "formed_by.timespan", null, false],
      ["formation_place", "place", "entity_ref", "formed_by.took_place_at", ["Place"], true],
      [
        "formation_agents",
        "agents",
        "entity_ref",
        "formed_by.carried_out_by",
        ["Person", "Group"],
        true,
      ],
      ["dissolution_date", "date", "edtf", "dissolved_by.timespan", null, false],
      ["dissolution_place", "place", "entity_ref", "dissolved_by.took_place_at", ["Place"], true],
    ]);
    expect(eventParts(BIRTH)[0]?.slot.label).toEqual({ en: "Birth (date)" });
  });

  it("gives nothing else parts", () => {
    expect(eventParts({ ...BIRTH, multiple: true })).toEqual([]);
    expect(eventParts({ ...BIRTH, widget: "edtf" })).toEqual([]);
    expect(eventParts(slot({ id: "x", path: "carried_out[Activity]", widget: "event" }))).toEqual(
      [],
    );
    expect(eventNodeClass("born.timespan")).toBeNull();
    expect(eventNodeClass("not a path")).toBeNull();
    expect(eventNodeClass("destroyed_by")).toBe("Destruction");
    expect(withEventParts([MEMBER_OF, BIRTH]).map((s) => s.id)).toEqual([
      "member_of",
      "birth",
      "birth_date",
      "birth_place",
    ]);
  });
});

describe("the parts in the Grid and for drops", () => {
  it("lets a Grid column name a part", () => {
    const person = {
      ...profile("Person", BIRTH, MEMBER_OF),
      grid_columns: [{ slot: "birth_date", label: { en: "Birth Date" } }, { slot: "member_of" }],
    };
    const columns = gridColumnsFor(person);
    expect(columns.map(({ slot: s, label }) => [s.id, s.widget, s.path, label])).toEqual([
      ["birth_date", "edtf", "born.timespan", { en: "Birth Date" }],
      ["member_of", "entity_ref", "member_of", { en: "Member_of" }],
    ]);
  });

  it("drops a place on a birth into its place, in one undo step", () => {
    const person = profile("Person", BIRTH, MEMBER_OF);
    expect([...validTargets(PLACE, "Person", person, BUNDLE)]).toEqual(["birth"]);
    expect([...validTargets(PERSON, "Person", person, BUNDLE)]).toEqual([]);
    expect([...validTargets(GROUP, "Person", person, BUNDLE)]).toEqual(["member_of"]);
    const doc = draft({ type: "Person" });
    const [target] = dropTargets(doc, PLACE, person, BUNDLE);
    if (target === undefined) {
      throw new Error("no target");
    }
    expect([target.key, target.slotId, target.slot.path]).toEqual([
      "birth",
      "birth",
      "born.took_place_at",
    ]);
    expect(applyDrop(doc, target, PLACE, ORIGIN, NOTHING_KNOWN)).toBe("added");
    expect(applyDrop(doc, target, PLACE, ORIGIN, NOTHING_KNOWN)).toBe("present");
    expect(projected(doc).born).toEqual({
      type: "Birth",
      id: "<node>",
      took_place_at: [{ id: PLACE.id, type: "Place", _label: "Leiden" }],
    });
  });

  it("drops a person or a group on a formation into who formed the group", () => {
    const group = profile("Group", FORMATION, DISSOLUTION);
    expect([...validTargets(PERSON, "Group", group, BUNDLE)]).toEqual(["formation"]);
    expect([...validTargets(PLACE, "Group", group, BUNDLE)]).toEqual(["formation", "dissolution"]);
    const doc = draft({ type: "Group" });
    const [target] = dropTargets(doc, GROUP, group, BUNDLE);
    if (target === undefined) {
      throw new Error("no target");
    }
    expect(target.slot.path).toBe("formed_by.carried_out_by");
    applyDrop(doc, target, GROUP, ORIGIN, NOTHING_KNOWN);
    expect(projected(doc).formed_by).toEqual({
      type: "Formation",
      id: "<node>",
      carried_out_by: [{ id: GROUP.id, type: "Group", _label: "Yale" }],
    });
  });
});
