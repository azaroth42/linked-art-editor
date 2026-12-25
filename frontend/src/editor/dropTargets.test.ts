import * as Y from "yjs";
import { describe, expect, it } from "vitest";

import type { UiProfile } from "../api/hooks/editing.ts";
import { AAT, BUNDLE, draft, ORIGIN, projected, slot } from "../widgets/testing.tsx";
import type { RefPayload } from "../workbench/refPayload.ts";
import {
  applyDrop,
  comparedUris,
  dropTargets,
  entryTargetKey,
  validTargets,
} from "./dropTargets.ts";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

const PERSON: RefPayload = {
  id: "https://data.test/id/rembrandt",
  type: "Person",
  _label: "Rembrandt",
};
const GROUP: RefPayload = { id: "https://data.test/id/museum", type: "Group", _label: "Museum" };
const PLACE: RefPayload = { id: "https://data.test/id/leiden", type: "Place", _label: "Leiden" };
const BAROQUE: RefPayload = { id: `${AAT}300021140`, type: "Type", _label: "Baroque" };
const PAINTING: RefPayload = { id: `${AAT}300033618`, type: "Type", _label: "painting" };
/** A concept no Value Set lists, with the Style metatype inline. */
const ROCOCO: RefPayload = {
  id: `${AAT}300021147`,
  type: "Type",
  _label: "Rococo",
  classified_as: [{ id: `${AAT}300015646` }],
};
const OAK: RefPayload = { id: `${AAT}300012264`, type: "Material", _label: "oak" };

const PROFILE: UiProfile = {
  class: "HumanMadeObject",
  version: 1,
  sections: [
    {
      id: "main",
      label: { en: "Main" },
      advanced: false,
      slots: [
        slot({ id: "identifiers", path: "identified_by[Identifier]", widget: "identifier" }),
        slot({
          id: "type_of_work",
          path: "classified_as",
          widget: "classification",
          value_set: "vocab:type_of_work",
        }),
        slot({
          id: "style",
          path: "classified_as",
          widget: "classification",
          value_set: "vocab:style",
        }),
        slot({ id: "production", path: "produced_by", widget: "production", multiple: false }),
        slot({
          id: "production_place",
          path: "produced_by.took_place_at",
          widget: "entity_ref",
          allowed_classes: ["Place"],
        }),
        slot({
          id: "materials",
          path: "made_of",
          widget: "classification",
          value_set: "vocab:material",
        }),
        slot({ id: "dimensions", path: "dimension", widget: "dimension" }),
      ],
    },
    {
      id: "ownership",
      label: { en: "Ownership" },
      advanced: true,
      slots: [
        slot({
          id: "current_owner",
          path: "current_owner",
          widget: "entity_ref",
          allowed_classes: ["Person", "Group"],
        }),
        slot({
          id: "current_location",
          path: "current_location",
          widget: "entity_ref",
          allowed_classes: ["Place"],
          multiple: false,
        }),
      ],
    },
  ],
};

const valid = (payload: RefPayload) =>
  validTargets(payload, "HumanMadeObject", PROFILE, BUNDLE, null);

/** The single target of `key` for `payload` in `doc`. */
function target(doc: Y.Doc, payload: RefPayload, key: string) {
  const found = dropTargets(doc, payload, PROFILE, BUNDLE).find(
    (candidate) => candidate.key === key,
  );
  if (found === undefined) {
    throw new Error(`no target ${key}`);
  }
  return found;
}

describe("validTargets", () => {
  it("takes a Person into the contributors, owner and identifiers, advanced sections included", () => {
    expect(valid(PERSON)).toEqual(new Set(["identifiers", "production", "current_owner"]));
    expect(valid(GROUP)).toEqual(new Set(["identifiers", "production", "current_owner"]));
  });

  it("takes a Place into the reference slots that allow it", () => {
    expect(valid(PLACE)).toEqual(new Set(["production_place", "current_location"]));
  });

  it("routes a concept to the one card that claims it", () => {
    expect(valid(BAROQUE)).toEqual(new Set(["style"]));
    expect(valid(PAINTING)).toEqual(new Set(["type_of_work"]));
    // By the metatype it carries, as validation claims it (ADR-0040).
    expect(valid(ROCOCO)).toEqual(new Set(["style"]));
  });

  it("takes any concept on a path with a single binding (ADR-0048)", () => {
    expect(valid(OAK)).toEqual(new Set(["materials"]));
  });

  it("uses the entity_labels facts for membership", () => {
    const unknown: RefPayload = { id: `${AAT}300000001`, type: "Type", _label: "unknown" };
    expect(valid(unknown)).toEqual(new Set());
    expect(
      validTargets(unknown, "HumanMadeObject", PROFILE, BUNDLE, {
        vocab_ids: ["vocab:type_of_work"],
        metatype_uris: [],
      }),
    ).toEqual(new Set(["type_of_work"]));
  });

  it("never offers a Person to a classification, even where every value is claimed", () => {
    expect(valid(PERSON).has("materials")).toBe(false);
  });
});

describe("dropTargets", () => {
  it("has one Assigned by target per identifier, none while there is none", () => {
    const empty = draft();
    expect(dropTargets(empty, PERSON, PROFILE, BUNDLE).map((found) => found.key)).toEqual([
      "production",
      "current_owner",
    ]);
    const doc = draft({
      identified_by: [
        { type: "Identifier", content: "A 1" },
        { type: "Identifier", content: "A 2" },
      ],
    });
    const targets = dropTargets(doc, PERSON, PROFILE, BUNDLE).filter(
      (found) => found.kind === "assigner",
    );
    expect(targets.map((found) => found.number)).toEqual([1, 2]);
    expect(targets[0]?.key).toBe(entryTargetKey("identifiers", targets[0]?.entryKey ?? ""));
  });
});

describe("applyDrop", () => {
  it("adds a contributor part carried out by the person, once", () => {
    const doc = draft();
    const contributors = target(doc, PERSON, "production");
    expect(applyDrop(doc, contributors, PERSON, ORIGIN, NOTHING_KNOWN)).toBe("added");
    expect(applyDrop(doc, contributors, PERSON, ORIGIN, NOTHING_KNOWN)).toBe("present");
    expect(projected(doc).produced_by).toEqual({
      id: "<node>",
      type: "Production",
      part: [
        {
          id: "<node>",
          type: "Production",
          carried_out_by: [{ id: PERSON.id, type: "Person", _label: "Rembrandt" }],
        },
      ],
    });
  });

  it("moves old-shape agents into parts in the same undo step", () => {
    const doc = draft({
      produced_by: {
        type: "Production",
        carried_out_by: [{ id: GROUP.id, type: "Group" }],
      },
    });
    const undo = new Y.UndoManager(doc.getMap("record"), {
      trackedOrigins: new Set([ORIGIN]),
      captureTimeout: 0,
    });
    // The group is already a contributor (old shape): nothing is written.
    expect(applyDrop(doc, target(doc, GROUP, "production"), GROUP, ORIGIN, NOTHING_KNOWN)).toBe(
      "present",
    );
    expect(undo.undoStack).toHaveLength(0);
    expect(applyDrop(doc, target(doc, PERSON, "production"), PERSON, ORIGIN, NOTHING_KNOWN)).toBe(
      "added",
    );
    const production = projected(doc).produced_by as Record<string, unknown>;
    expect(production.carried_out_by).toBeUndefined();
    expect(production.part).toEqual([
      { id: "<node>", type: "Production", carried_out_by: [{ id: GROUP.id, type: "Group" }] },
      {
        id: "<node>",
        type: "Production",
        carried_out_by: [{ id: PERSON.id, type: "Person", _label: "Rembrandt" }],
      },
    ]);
    expect(undo.undoStack).toHaveLength(1);
    undo.undo();
    expect(projected(doc).produced_by).toEqual({
      id: "<node>",
      type: "Production",
      carried_out_by: [{ id: GROUP.id, type: "Group" }],
    });
  });

  it("sets who assigned one identifier, creating the assignment, once", () => {
    const doc = draft({
      identified_by: [
        { type: "Identifier", content: "A 1" },
        { type: "Identifier", content: "A 2" },
      ],
    });
    const second = dropTargets(doc, GROUP, PROFILE, BUNDLE).find((found) => found.number === 2);
    if (second === undefined) {
      throw new Error("no target");
    }
    expect(applyDrop(doc, second, GROUP, ORIGIN, NOTHING_KNOWN)).toBe("added");
    expect(applyDrop(doc, second, GROUP, ORIGIN, NOTHING_KNOWN)).toBe("present");
    const identifiers = projected(doc).identified_by as Record<string, unknown>[];
    expect(identifiers[0]?.assigned_by).toBeUndefined();
    expect(identifiers[1]?.assigned_by).toEqual([
      {
        id: "<node>",
        type: "AttributeAssignment",
        carried_out_by: [{ id: GROUP.id, type: "Group", _label: "Museum" }],
      },
    ]);
  });

  it("adds a reference to a multi-valued slot once, and replaces a single-valued one", () => {
    const doc = draft({ current_location: { id: "https://data.test/id/paris", type: "Place" } });
    const owner = target(doc, PERSON, "current_owner");
    expect(applyDrop(doc, owner, PERSON, ORIGIN, NOTHING_KNOWN)).toBe("added");
    expect(applyDrop(doc, owner, PERSON, ORIGIN, NOTHING_KNOWN)).toBe("present");
    expect(
      applyDrop(doc, target(doc, PLACE, "current_location"), PLACE, ORIGIN, NOTHING_KNOWN),
    ).toBe("added");
    const record = projected(doc);
    expect(record.current_owner).toEqual([{ id: PERSON.id, type: "Person", _label: "Rembrandt" }]);
    expect(record.current_location).toEqual({ id: PLACE.id, type: "Place", _label: "Leiden" });
  });

  it("adds a concept to its classification path", () => {
    const doc = draft({ classified_as: [{ id: PAINTING.id, type: "Type" }] });
    expect(applyDrop(doc, target(doc, BAROQUE, "style"), BAROQUE, ORIGIN, NOTHING_KNOWN)).toBe(
      "added",
    );
    expect(projected(doc).classified_as).toEqual([
      { id: PAINTING.id, type: "Type" },
      { id: BAROQUE.id, type: "Type", _label: "Baroque" },
    ]);
  });

  it("leaves a list that has the same concept by another address (issue #359)", () => {
    const local = "https://data.test/id/01a2a4c4-0af4-7464-a5cb-fd3cf8aaf6e3";
    const held = [{ id: local, type: "Type" }];
    const doc = draft({ classified_as: held, produced_by: { type: "Production" } });
    const style = target(doc, BAROQUE, "style");
    expect(comparedUris(doc, style, BAROQUE)).toEqual([BAROQUE.id, local]);
    const equivalentsOf = (uri: string) => (uri === local ? [BAROQUE.id] : []);
    expect(applyDrop(doc, style, BAROQUE, ORIGIN, equivalentsOf)).toBe("present");
    expect(projected(doc).classified_as).toEqual(held);
    // Nothing to compare: an empty list, or a list that is not one of concepts.
    expect(comparedUris(draft(), style, BAROQUE)).toEqual([]);
    const owned = draft({ current_owner: [{ id: GROUP.id, type: "Group" }] });
    expect(comparedUris(owned, target(owned, PERSON, "current_owner"), PERSON)).toEqual([]);
  });

  it("keeps no label that is only the URI", () => {
    const doc = draft();
    const bare: RefPayload = { ...PERSON, _label: PERSON.id };
    applyDrop(doc, target(doc, bare, "current_owner"), bare, ORIGIN, NOTHING_KNOWN);
    expect(projected(doc).current_owner).toEqual([{ id: PERSON.id, type: "Person" }]);
  });
});
