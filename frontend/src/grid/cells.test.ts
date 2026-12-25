import { describe, expect, it } from "vitest";

import { gridColumnsFor, slotsFor } from "../editor/profileSlots.ts";
import { PROFILE } from "../editor/validation/testing.ts";
import { AAT, slot } from "../widgets/testing.tsx";
import {
  cellReferences,
  cellTexts,
  contributorSummaries,
  dimensionSummaries,
  dominantClass,
  isFillable,
  languageCell,
  provenanceCell,
  publicationCell,
  recordTitle,
} from "./cells.ts";
import { knownFrom, NOTHING_KNOWN } from "../vocab/concepts.ts";
import { gridPathForSearch, gridSelector } from "./gridParams.ts";

const PAINTING = `${AAT}300033618`;
const PERSON = "https://data.test/id/person";

const RECORD = {
  id: "https://data.test/id/1",
  type: "HumanMadeObject",
  _label: "Stored",
  identified_by: [
    { type: "Identifier", content: "INV-1" },
    { type: "Name", content: "The Night Watch" },
  ],
  classified_as: [{ id: PAINTING, type: "Type", _label: "paintings" }],
  produced_by: {
    type: "Production",
    carried_out_by: [{ id: PERSON, type: "Person" }],
    timespan: { type: "TimeSpan", begin_of_the_begin: "1642-01-01", end_of_the_end: "1642-12-31" },
  },
  dimension: [{ type: "Dimension", value: 363, unit: { id: `${AAT}300379098`, _label: "cm" } }],
};

const READER = { order: ["en", "und"], labelLanguage: "en", known: NOTHING_KNOWN };
const LABELS = new Map([[PERSON, "Rembrandt"]]);

describe("cells", () => {
  it("reads each column's values as text", () => {
    const text = (path: string, widget: Parameters<typeof slot>[0]["widget"]) =>
      cellTexts(RECORD, slot({ id: "x", path, widget }), null, LABELS, READER);
    expect(text("identified_by[Name]", "langtext")).toEqual(["The Night Watch"]);
    expect(text("identified_by[Identifier]", "identifier")).toEqual(["INV-1"]);
    expect(text("classified_as", "classification")).toEqual(["paintings"]);
    expect(text("produced_by.carried_out_by", "entity_ref")).toEqual(["Rembrandt"]);
    expect(text("produced_by.timespan", "edtf")).toEqual(["1642-01-01 – 1642-12-31"]);
    expect(text("dimension", "dimension")).toEqual(["363 cm"]);
    expect(text("made_of", "classification")).toEqual([]);
  });

  it("fills down only top-level reference columns", () => {
    expect(isFillable(slot({ id: "a", path: "classified_as", widget: "classification" }))).toBe(
      true,
    );
    expect(isFillable(slot({ id: "b", path: "member_of", widget: "entity_ref" }))).toBe(true);
    expect(
      isFillable(slot({ id: "c", path: "produced_by.carried_out_by", widget: "entity_ref" })),
    ).toBe(false);
    expect(isFillable(slot({ id: "d", path: "identified_by[Name]", widget: "langtext" }))).toBe(
      false,
    );
    const types = cellReferences(
      RECORD,
      slot({ id: "a", path: "classified_as", widget: "classification" }),
    );
    expect(types.map((reference) => reference.id)).toEqual([PAINTING]);
  });

  it("lists a production column's contributors: parts first, then old-shape agents", () => {
    // Issue #236: the production widget's column shows who made it, with roles and "after".
    const HOMER = "https://data.test/id/homer";
    const record = {
      ...RECORD,
      produced_by: {
        type: "Production",
        carried_out_by: [{ id: "https://data.test/id/old", type: "Person", _label: "Old shape" }],
        part: [
          {
            type: "Production",
            classified_as: [{ id: `${AAT}300025103`, type: "Type", _label: "Artist" }],
            carried_out_by: [{ id: PERSON, type: "Person" }],
          },
          {
            type: "Production",
            classified_as: [{ id: `${AAT}300404286`, type: "Type", _label: "after" }],
            influenced_by: [{ id: HOMER, type: "Person", _label: "Winslow Homer" }],
          },
          { type: "Production" }, // no one yet: not listed
        ],
        attributed_by: [
          {
            type: "AttributeAssignment",
            classified_as: [{ id: `${AAT}300404272`, type: "Type", _label: "Possibly by" }],
            assigned_property: "part",
            assigned: [
              {
                type: "Production",
                carried_out_by: [{ id: HOMER, type: "Person", _label: "Winslow Homer" }],
              },
            ],
          },
          // Another assertion about the production: not a contributor.
          {
            type: "AttributeAssignment",
            assigned_property: "took_place_at",
            assigned: [{ id: "https://data.test/id/rome", type: "Place", _label: "Rome" }],
          },
        ],
      },
    };
    const production = slot({ id: "production", path: "produced_by", widget: "production" });
    expect(contributorSummaries(record, production, null, LABELS, READER)).toEqual([
      { agents: ["Rembrandt"], after: [], roles: ["Artist"] },
      { agents: [], after: ["Winslow Homer"], roles: ["after"] },
      { agents: ["Old shape"], after: [], roles: [] },
      { agents: ["Winslow Homer"], after: [], roles: ["Possibly by"] },
    ]);
    expect(isFillable(production)).toBe(false);
    expect(contributorSummaries(RECORD, production, null, LABELS, READER)).toEqual([
      { agents: ["Rembrandt"], after: [], roles: [] },
    ]);
  });

  it("summarises each dimension with its type and the part measured (issue #240)", () => {
    const dimensions = slot({ id: "dimensions", path: "dimension", widget: "dimension" });
    const cm = { id: `${AAT}300379098`, _label: "cm" };
    const record = {
      ...RECORD,
      dimension: [
        {
          type: "Dimension",
          value: 33.5,
          unit: cm,
          classified_as: [{ id: `${AAT}300055644`, _label: "Height" }],
          assigned_by: [
            { type: "AttributeAssignment", classified_as: [{ id: "x:sheet", _label: "sheet" }] },
          ],
        },
        {
          type: "Dimension",
          value: 23.2,
          unit: cm,
          classified_as: [{ id: `${AAT}300055647`, _label: "Width" }],
        },
        { type: "Dimension", classified_as: [{ id: `${AAT}300055647`, _label: "Width" }] },
      ],
    };
    expect(dimensionSummaries(record, dimensions, null, LABELS, READER)).toEqual([
      { types: ["Height"], amount: "33.5 cm", parts: ["sheet"] },
      { types: ["Width"], amount: "23.2 cm", parts: [] },
    ]);
    expect(dimensionSummaries(RECORD, dimensions, null, LABELS, READER)).toEqual([
      { types: [], amount: "363 cm", parts: [] },
    ]);
  });

  it("reads an identifier's content, not its assigner (issue #239)", () => {
    const record = {
      ...RECORD,
      identified_by: [
        {
          type: "Identifier",
          content: "1991.77.3",
          assigned_by: [
            {
              type: "AttributeAssignment",
              carried_out_by: [{ id: "https://data.test/id/yuag", type: "Group" }],
            },
          ],
        },
      ],
    };
    const identifiers = slot({ id: "x", path: "identified_by[Identifier]", widget: "identifier" });
    expect(cellTexts(record, identifiers, null, LABELS, READER)).toEqual(["1991.77.3"]);
  });

  it("titles a record by its name and finds the dominant class", () => {
    expect(recordTitle(RECORD, READER)).toBe("The Night Watch");
    expect(recordTitle({ _label: "Only a label" }, READER)).toBe("Only a label");
    const names = [
      { type: "Name", content: "The Night Watch", language: [{ id: `${AAT}300388277` }] },
      { type: "Name", content: "La Ronde de nuit", language: [{ id: `${AAT}300388306` }] },
      { type: "Name", content: "SK-C-5" },
    ];
    const inOrder = (...order: string[]) =>
      recordTitle({ identified_by: names }, { ...READER, order });
    expect(inOrder("fr", "und", "en")).toBe("La Ronde de nuit");
    expect(inOrder("de", "und", "en")).toBe("SK-C-5");
    expect(inOrder("en", "und")).toBe("The Night Watch");
    expect(
      dominantClass([{ type: "Person" }, { type: "HumanMadeObject" }, { type: "HumanMadeObject" }]),
    ).toBe("HumanMadeObject");
    expect(dominantClass([])).toBeNull();
  });
});

describe("profile slots", () => {
  it("lists the form's slots before Add details, and grid_columns when given", () => {
    expect(slotsFor(PROFILE).map((s) => s.id)).toEqual([
      "title",
      "identifiers",
      "type_of_work",
      "creator",
      "production_date",
      "production_place",
    ]);
    expect(slotsFor(PROFILE, { advanced: true })).toHaveLength(8);
    const columns = gridColumnsFor({
      ...PROFILE,
      grid_columns: [{ slot: "materials", label: { en: "Made of" } }, { slot: "title" }],
    });
    expect(columns.map((column) => [column.slot.id, column.label.en])).toEqual([
      ["materials", "Made of"],
      ["title", "Title"],
    ]);
  });
});

describe("text columns (issue #204)", () => {
  const TEXT = {
    id: "https://data.test/id/2",
    type: "LinguisticObject",
    language: [
      { id: `${AAT}300388277`, type: "Language" },
      { id: "https://data.test/id/latin", type: "Language", _label: "Latin" },
    ],
    used_for: [
      {
        type: "Activity",
        classified_as: [{ id: `${AAT}300054686`, type: "Type", _label: "Publishing" }],
        carried_out_by: [{ id: PERSON, type: "Group" }],
        took_place_at: [{ id: "https://data.test/id/place", type: "Place", _label: "Amsterdam" }],
        timespan: { type: "TimeSpan", identified_by: [{ type: "Name", content: "1969" }] },
      },
      {
        type: "Activity",
        classified_as: [{ id: `${AAT}300054700`, type: "Type", _label: "Editing" }],
      },
    ],
  };

  it("summarises the publications and names the languages", () => {
    const publication = slot({
      id: "publication",
      path: "used_for[Activity]",
      widget: "publication",
    });
    expect(publicationCell(TEXT, publication, null, LABELS, READER)).toEqual([
      { publication: true, types: [], agents: ["Rembrandt"], places: ["Amsterdam"], date: "1969" },
      { publication: false, types: ["Editing"], agents: [], places: [], date: null },
    ]);
    const language = slot({ id: "language", path: "language", widget: "language" });
    expect(languageCell(TEXT, language, null, LABELS, READER, "en")).toEqual(["English", "Latin"]);
    expect(isFillable(language)).toBe(false);
    expect(isFillable(publication)).toBe(false);
  });
});

describe("a language column (contract 1.19c §3, place 17)", () => {
  const language = slot({ id: "language", path: "language", widget: "language" });
  const cell = (value: unknown, reader = READER, uiLanguage = "en") =>
    languageCell({ language: [value] }, language, null, LABELS, reader, uiLanguage);
  const LOCAL = "https://data.test/id/french";

  it("names a language by what its address stands for", () => {
    expect(cell({ id: "https://vocab.getty.edu/aat/300388306", type: "Language" })).toEqual([
      "French",
    ]);
    const stated = {
      id: LOCAL,
      type: "Language",
      _label: "x",
      equivalent: [{ id: `${AAT}300388306` }],
    };
    expect(cell(stated)).toEqual(["French"]);
    const known = knownFrom({ [LOCAL]: [`${AAT}300388306`] });
    expect(cell({ id: LOCAL, type: "Language", _label: "x" }, { ...READER, known })).toEqual([
      "French",
    ]);
    expect(cell({ id: LOCAL, type: "Language", _label: "x" })).toEqual(["x"]);
  });

  it("writes the name in the language of the interface", () => {
    expect(cell({ id: `${AAT}300388306`, type: "Language" }, READER, "fr")).toEqual(["français"]);
  });
});

describe("visual item columns (issue #205)", () => {
  const VISUAL = {
    id: "https://data.test/id/3",
    type: "VisualItem",
    represents: [
      { id: PERSON, type: "Person" },
      { id: `${AAT}300025943`, type: "Type", _label: "Woman" },
    ],
    subject_to: [
      {
        type: "Right",
        _label: "Copyright of Visual Work",
        classified_as: [{ id: "https://creativecommons.org/publicdomain/zero/1.0/", type: "Type" }],
        identified_by: [{ type: "Name", content: "No Copyright - United States" }],
      },
      { type: "Right", _label: "Copyright of Image" },
    ],
  };

  it("lists what is depicted and each right by its name, else its label", () => {
    const represents = slot({ id: "represents", path: "represents", widget: "entity_ref" });
    expect(cellTexts(VISUAL, represents, null, LABELS, READER)).toEqual(["Rembrandt", "Woman"]);
    expect(isFillable(represents)).toBe(true);
    const rights = slot({ id: "subject_to", path: "subject_to[Right]", widget: "event" });
    expect(cellTexts(VISUAL, rights, null, LABELS, READER)).toEqual([
      "No Copyright - United States",
      "Copyright of Image",
    ]);
    expect(isFillable(rights)).toBe(false);
  });
});

describe("grid params", () => {
  const SET = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";

  it("reads a Set, a list of ids, or a search", () => {
    expect(gridSelector(new URLSearchParams(`set=${SET}`))).toEqual({ set: SET, uses: false });
    expect(gridSelector(new URLSearchParams("set=nope"))).toBeNull();
    expect(gridSelector(new URLSearchParams(`ids=${SET},${SET}`))).toEqual({
      ids: [SET, SET],
      uses: false,
    });
    expect(gridSelector(new URLSearchParams(""))).toBeNull();
    const search = new URLSearchParams({
      q: "night",
      class: "HumanMadeObject",
      "facet.classified_as": PAINTING,
      "facet.date_from": "1600",
    });
    expect(gridSelector(new URLSearchParams({ search: search.toString() }))).toEqual({
      search: {
        q: "night",
        class: ["HumanMadeObject"],
        "facet.classified_as": [PAINTING],
        "facet.has_iiif": false,
        "facet.date_from": 1600,
      },
      uses: false,
    });
  });

  it("opens a search in the Grid without its page and status", () => {
    const path = gridPathForSearch(
      new URLSearchParams({ q: "night", page: "3", "facet.status": "draft" }),
    );
    const url = new URL(path, "http://localhost");
    expect(url.pathname).toBe("/grid");
    expect(url.searchParams.get("search")).toBe("q=night");
  });
});

describe("provenance columns (issue #209)", () => {
  it("summarises each part of a provenance event", () => {
    const EVENT = {
      id: "https://data.test/id/4",
      type: "Activity",
      part: [
        {
          type: "Acquisition",
          transferred_title_of: [{ id: "https://data.test/id/spring", _label: "Spring" }],
          transferred_title_from: [{ id: PERSON, type: "Person" }],
        },
        {
          type: "Payment",
          paid_amount: {
            type: "MonetaryAmount",
            value: 3000,
            currency: { id: `${AAT}300412016`, type: "Currency", _label: "French Francs" },
          },
          paid_to: [{ id: PERSON, type: "Person" }],
        },
      ],
    };
    const part = slot({ id: "part", path: "part", widget: "provenance" });
    expect(provenanceCell(EVENT, part, null, LABELS, READER)).toEqual([
      { type: "Acquisition", objects: ["Spring"], from: ["Rembrandt"], to: [], amount: null },
      {
        type: "Payment",
        objects: [],
        from: [],
        to: ["Rembrandt"],
        amount: { value: 3000, currency: "French Francs" },
      },
    ]);
    expect(isFillable(part)).toBe(false);
  });
});
