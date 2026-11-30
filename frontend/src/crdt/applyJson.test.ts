import { describe, expect, it } from "vitest";
import * as Y from "yjs";

import { applyJsonEdit, FixedKeyError } from "./applyJson.ts";
import { hydrate } from "./hydrate.ts";
import { listEntries, setScalar } from "./paths.ts";
import { project } from "./project.ts";
import { type JsonObject, ProjectionError } from "./rules.ts";
import { createScopedUndoManager } from "./useRecordDoc.ts";

const URI = "https://data.test/id/0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const AAT = "http://vocab.getty.edu/aat/";
const ORIGIN = { local: true };

function record(content: JsonObject = {}): Y.Doc {
  return hydrate({
    id: URI,
    type: "HumanMadeObject",
    _label: "Vase",
    identified_by: [{ type: "Name", content: "Vase" }],
    classified_as: [{ id: `${AAT}1`, type: "Type" }],
    ...content,
  });
}

/** `project(doc)` with `edit` applied to a copy. */
function edited(doc: Y.Doc, edit: (json: JsonObject) => void): [JsonObject, JsonObject] {
  const before = project(doc);
  const after = structuredClone(before);
  edit(after);
  return [before, after];
}

describe("applyJsonEdit", () => {
  it("adds and removes array items without touching unchanged entries", () => {
    const doc = record({
      classified_as: [
        { id: `${AAT}1`, type: "Type" },
        { id: `${AAT}2`, type: "Type" },
      ],
    });
    const keys = listEntries(doc, "classified_as").map(([key]) => key);
    const [before, after] = edited(doc, (json) => {
      json.classified_as = [
        { id: `${AAT}1`, type: "Type" },
        { id: "https://example.org/unbound", type: "Type", _label: "Unbound" },
      ];
    });
    applyJsonEdit(doc, before, after, ORIGIN);
    expect(project(doc).classified_as).toEqual(after.classified_as);
    expect(listEntries(doc, "classified_as")[0]?.[0]).toBe(keys[0]);
  });

  it("merges with a concurrent change to an entry the edit did not touch", () => {
    const doc = record();
    const [before, after] = edited(doc, (json) => {
      json.referred_to_by = [{ type: "LinguisticObject", content: "A note" }];
    });
    // Someone else renames the object meanwhile.
    setScalar(doc, "identified_by[Name].content", "Amphora");
    applyJsonEdit(doc, before, after, ORIGIN);
    const result = project(doc);
    expect(result.identified_by).toMatchObject([{ content: "Amphora" }]);
    expect(result.referred_to_by).toMatchObject([{ type: "LinguisticObject", content: "A note" }]);
  });

  it("replaces single values, removes missing properties, and is one undo step", () => {
    const doc = record({ produced_by: { type: "Production" }, dimension_note: "small" });
    const undo = createScopedUndoManager(doc, ORIGIN);
    const original = project(doc);
    const [before, after] = edited(doc, (json) => {
      json.produced_by = { type: "Production", technique: [{ id: `${AAT}5`, type: "Type" }] };
      json.dimension_note = "tall";
      delete json.classified_as;
    });
    applyJsonEdit(doc, before, after, ORIGIN);
    const result = project(doc);
    expect(result.produced_by).toMatchObject({
      type: "Production",
      technique: [{ id: `${AAT}5`, type: "Type" }],
    });
    expect(result.dimension_note).toBe("tall");
    expect(result.classified_as).toBeUndefined();
    undo.undo();
    expect(project(doc)).toEqual(original);
  });

  it("refuses fixed keys and rejected edits without changing anything", () => {
    const doc = record();
    const original = project(doc);
    for (const key of ["id", "type", "_label"]) {
      const [before, after] = edited(doc, (json) => {
        json[key] = "changed";
      });
      expect(() => applyJsonEdit(doc, before, after, ORIGIN)).toThrow(FixedKeyError);
    }
    const [before, after] = edited(doc, (json) => {
      json.referred_to_by = [{ type: "LinguisticObject", content: "ok" }];
      json.classified_as = ["plain", "strings"];
    });
    expect(() => applyJsonEdit(doc, before, after, ORIGIN)).toThrow(ProjectionError);
    expect(project(doc)).toEqual(original);
  });
});
