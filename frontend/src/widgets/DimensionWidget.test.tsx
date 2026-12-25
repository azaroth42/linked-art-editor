import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { DimensionWidget } from "./DimensionWidget.tsx";
import { DIMENSION_STATEMENT, MEASURING, partPath, statementsPath } from "./dimensions.ts";
import {
  AAT,
  BUNDLE,
  draft,
  optionReady,
  ORIGIN,
  projected,
  renderWidget,
  slot,
} from "./testing.tsx";

const HEIGHT = `${AAT}300055644`;
const WIDTH = `${AAT}300055647`;
const CM = `${AAT}300379098`;
const OVERALL = `${AAT}300404389`;
const SHEET = `${AAT}300189648`;
const FRAME = `${AAT}300404391`;
const DESCRIPTION = `${AAT}300435416`;
const LUX_SHEET = "https://lux.test/concept/sheet";
const YCBA = "https://data.test/id/ycba";

function term(uri: string, label: string) {
  return { uri, label: { en: label }, default_label: label, is_default: false, deprecated: false };
}

function vocabulary(id: string, terms: ReturnType<typeof term>[]): BundleVocabulary {
  return {
    id,
    version: 1,
    label: { en: id },
    mode: "enumerated",
    enforcement: "advisory",
    terms,
  };
}

const TYPES = vocabulary("vocab:dimension_types", [term(HEIGHT, "Height"), term(WIDTH, "Width")]);
const UNITS = vocabulary("vocab:measurement_units", [term(CM, "centimeters")]);
const PARTS = vocabulary("vocab:dimension_parts", [
  term(OVERALL, "Overall"),
  term(SHEET, "Sheet"),
  term(FRAME, "Frame"),
]);
const STATEMENTS = vocabulary("vocab:statement_types", [
  term(DESCRIPTION, "Description"),
  term(DIMENSION_STATEMENT, "Dimensions Statement"),
]);
const DIMENSION_BUNDLE: VocabBundle = {
  ...BUNDLE,
  vocabularies: [...BUNDLE.vocabularies, TYPES, UNITS, PARTS, STATEMENTS],
  bindings: [
    ...BUNDLE.bindings,
    ...[
      ["dimension.classified_as", TYPES.id],
      ["dimension.unit", UNITS.id],
      [partPath("dimension"), PARTS.id],
      ["referred_to_by[LinguisticObject].classified_as", STATEMENTS.id],
    ].map(([property_path = "", vocabulary_id = ""]) => ({
      entity_class: "HumanMadeObject",
      property_path,
      vocabulary_id,
      enforcement: null,
      effective_enforcement: "advisory" as const,
    })),
  ],
};

const DIMENSIONS = slot({
  id: "dimensions",
  label: { en: "Dimensions" },
  path: "dimension",
  widget: "dimension",
  value_set: "vocab:dimension_types",
});

function height(value: number, more: Record<string, unknown> = {}) {
  return {
    type: "Dimension",
    value,
    classified_as: [{ id: HEIGHT, type: "Type" }],
    unit: { id: CM, type: "MeasurementUnit" },
    ...more,
  };
}

function render(doc: Y.Doc, bundle: VocabBundle = DIMENSION_BUNDLE) {
  return renderWidget(<DimensionWidget slot={DIMENSIONS} base={null} />, doc, {
    bundle,
    refLabels: new Map([[LUX_SHEET, "sheet"]]),
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
}

function dimensions(doc: Y.Doc): Record<string, unknown>[] {
  return projected(doc).dimension as Record<string, unknown>[];
}

function partSelect(name = "Dimensions 1") {
  return screen.findByRole<HTMLSelectElement>("combobox", { name: `Part measured (${name})` });
}

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("dimensions.ts", () => {
  it("finds the binding and the statements of the entity that has the dimensions", () => {
    expect(partPath("dimension")).toBe("dimension.assigned_by[AttributeAssignment].classified_as");
    expect(statementsPath("dimension")).toBe("referred_to_by[LinguisticObject]");
    expect(statementsPath("part[HumanMadeObject].dimension")).toBe(
      "part[HumanMadeObject].referred_to_by[LinguisticObject]",
    );
  });
});

describe("DimensionWidget: Part measured (issue #240)", () => {
  it("writes the part as the type of the measuring assignment, one undo step", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = draft({ dimension: [height(33.5)] });
    const undo = undoManager(doc);
    render(doc);
    await user.selectOptions(await partSelect(), "Sheet");
    expect(dimensions(doc)).toEqual([
      {
        ...height(33.5),
        id: "<node>",
        assigned_by: [
          {
            type: "AttributeAssignment",
            id: "<node>",
            classified_as: [{ id: SHEET, type: "Type" }],
          },
        ],
      },
    ]);
    expect(undo.undoStack).toHaveLength(1);
  });

  it("reads the part of existing data, including a concept outside the Value Set", async () => {
    stubFetch({});
    const doc = draft({
      dimension: [
        height(43.3, {
          assigned_by: [
            { type: "AttributeAssignment", classified_as: [{ id: FRAME, type: "Type" }] },
          ],
        }),
        height(33.5, {
          assigned_by: [
            { type: "AttributeAssignment", classified_as: [{ id: LUX_SHEET, type: "Type" }] },
          ],
        }),
      ],
    });
    const before = projected(doc);
    render(doc);
    expect((await partSelect()).value).toBe(FRAME);
    const lux = await partSelect("Dimensions 2");
    expect(lux.value).toBe(LUX_SHEET);
    expect(lux.selectedOptions[0]?.textContent).toBe("sheet");
    expect(projected(doc)).toEqual(before);
  });

  it("replaces a concept outside the Value Set rather than adding beside it", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = draft({
      dimension: [
        height(33.5, {
          assigned_by: [
            { type: "AttributeAssignment", classified_as: [{ id: LUX_SHEET, type: "Type" }] },
          ],
        }),
      ],
    });
    render(doc);
    const select = await partSelect();
    // Usable once the server has said what LUX's concept stands for (nothing, here).
    await waitFor(() =>
      expect(
        within(select).getByRole<HTMLOptionElement>("option", { name: "Sheet" }).disabled,
      ).toBe(false),
    );
    await user.selectOptions(select, "Sheet");
    expect(dimensions(doc)[0]?.assigned_by).toEqual([
      { type: "AttributeAssignment", id: "<node>", classified_as: [{ id: SHEET, type: "Type" }] },
    ]);
  });

  it("removes the assignment when the part is cleared, unless it holds more", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = draft({
      dimension: [
        height(33.5, {
          assigned_by: [
            { type: "AttributeAssignment", classified_as: [{ id: SHEET, type: "Type" }] },
          ],
        }),
        height(43.3, {
          assigned_by: [
            {
              type: "AttributeAssignment",
              classified_as: [{ id: FRAME, type: "Type" }],
              carried_out_by: [{ id: YCBA, type: "Group" }],
            },
          ],
        }),
      ],
    });
    const before = projected(doc);
    const undo = undoManager(doc);
    render(doc);
    await user.selectOptions(await partSelect(), "");
    await user.selectOptions(await partSelect("Dimensions 2"), "");
    const [first, second] = dimensions(doc);
    expect(first).not.toHaveProperty("assigned_by");
    expect(second?.assigned_by).toEqual([
      { type: "AttributeAssignment", id: "<node>", carried_out_by: [{ id: YCBA, type: "Group" }] },
    ]);
    undo.undo();
    expect(projected(doc)).toEqual(before);
  });

  it("is keyboard operable: a native select after the unit in the tab order", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = draft({ dimension: [height(33.5)] });
    render(doc);
    const part = await partSelect();
    screen.getByRole("textbox", { name: "Value of Dimensions 1" }).focus();
    await user.tab();
    expect(document.activeElement).toBe(
      screen.getByRole("combobox", { name: "Unit of Dimensions 1" }),
    );
    await user.tab();
    expect(document.activeElement).toBe(part);
    await user.selectOptions(part, "Overall");
    expect(dimensions(doc)[0]?.assigned_by).toEqual([
      { type: "AttributeAssignment", id: "<node>", classified_as: [{ id: OVERALL, type: "Type" }] },
    ]);
  });

  it("leaves the assignment's own type Measuring alone", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const measuring = { id: MEASURING, type: "Type" };
    const doc = draft({
      dimension: [
        height(33.5, {
          assigned_by: [{ type: "AttributeAssignment", classified_as: [measuring] }],
        }),
      ],
    });
    render(doc);
    const part = await partSelect();
    expect(part.value).toBe("");
    await optionReady(part, "Frame");
    await user.selectOptions(part, "Frame");
    expect(dimensions(doc)[0]?.assigned_by).toEqual([
      {
        type: "AttributeAssignment",
        id: "<node>",
        classified_as: [measuring, { id: FRAME, type: "Type" }],
      },
    ]);
    await user.selectOptions(part, "");
    expect(dimensions(doc)[0]?.assigned_by).toEqual([
      { type: "AttributeAssignment", id: "<node>", classified_as: [measuring] },
    ]);
  });

  it("has no Part measured field without a measured parts Value Set", async () => {
    stubFetch({});
    render(draft({ dimension: [height(33.5)] }), BUNDLE);
    expect(await screen.findByRole("textbox", { name: "Value of Dimensions 1" })).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: /Part measured/ })).toBeNull();
  });
});

describe("DimensionWidget: Dimensions statement (issue #240)", () => {
  it("lists only the Dimensions statements and adds one typed Dimensions statement", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = draft({
      dimension: [height(33.5)],
      referred_to_by: [
        {
          type: "LinguisticObject",
          content: "An oil sketch.",
          classified_as: [{ id: DESCRIPTION, type: "Type" }],
        },
        {
          type: "LinguisticObject",
          content: "33.5 × 23.2 cm",
          classified_as: [
            {
              id: "https://lux.test/concept/dimension-statement",
              type: "Type",
              equivalent: [{ id: DIMENSION_STATEMENT, type: "Type" }],
            },
          ],
        },
      ],
    });
    render(doc);
    const statement = await screen.findByRole("textbox", { name: "Dimensions statement 1" });
    expect((statement as HTMLTextAreaElement).value).toBe("33.5 × 23.2 cm");
    expect(screen.queryByDisplayValue("An oil sketch.")).toBeNull();
    await user.click(screen.getByRole("button", { name: "Add to Dimensions statement" }));
    await user.type(
      await screen.findByRole("textbox", { name: "Dimensions statement 2" }),
      "h. 33.5 cm",
    );
    const statements = projected(doc).referred_to_by as Record<string, unknown>[];
    expect(statements).toHaveLength(3);
    expect(statements[2]).toEqual({
      type: "LinguisticObject",
      id: "<node>",
      content: "h. 33.5 cm",
      classified_as: [{ id: DIMENSION_STATEMENT, type: "Type" }],
    });
  });
});
