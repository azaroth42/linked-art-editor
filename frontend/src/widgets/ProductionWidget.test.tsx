import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import {
  activityClass,
  addContributor,
  CREATOR_DESCRIPTION,
  moveContributor,
  PRODUCTION_STATEMENT,
  readContributors,
  removeContributor,
  rolePath,
} from "./production.ts";
import { ProductionWidget } from "./ProductionWidget.tsx";
import { AAT, BUNDLE, draft, ORIGIN, projected, renderWidget, slot } from "./testing.tsx";

const ARTIST = `${AAT}300025103`;
const PRINTMAKER = `${AAT}300025164`;
const AFTER = `${AAT}300404286`;
const REMBRANDT = "https://data.test/id/rembrandt";
const SASKIA = "https://data.test/id/saskia";
const WORKSHOP = "https://data.test/id/workshop";
const HOMER = "https://data.test/id/homer";
const ROLE_PATH = "produced_by[Production].part[Production].classified_as";

function term(uri: string, label: string) {
  return {
    uri,
    label: { en: label },
    default_label: label,
    is_default: false,
    deprecated: false,
  };
}

const ROLES: BundleVocabulary = {
  id: "vocab:production_roles",
  version: 1,
  label: { en: "Production and creation roles" },
  mode: "enumerated",
  enforcement: "advisory",
  terms: [term(ARTIST, "Artist"), term(PRINTMAKER, "Printmaker"), term(AFTER, "After")],
};
const STATEMENTS: BundleVocabulary = {
  id: "vocab:statement_types",
  version: 2,
  label: { en: "Statement types" },
  mode: "enumerated",
  enforcement: "advisory",
  terms: [
    term(`${AAT}300435416`, "Description"),
    term(PRODUCTION_STATEMENT, "Production Statement"),
    term(CREATOR_DESCRIPTION, "Creator Description"),
  ],
};
const ROLE_BUNDLE: VocabBundle = {
  ...BUNDLE,
  vocabularies: [...BUNDLE.vocabularies, ROLES, STATEMENTS],
  bindings: [
    ...BUNDLE.bindings,
    ...[
      ["HumanMadeObject", ROLE_PATH, ROLES.id],
      ["HumanMadeObject", "referred_to_by[LinguisticObject].classified_as", STATEMENTS.id],
    ].map(([entity_class = "", property_path = "", vocabulary_id = ""]) => ({
      entity_class,
      property_path,
      vocabulary_id,
      enforcement: null,
      effective_enforcement: "advisory" as const,
    })),
  ],
};

const PRODUCTION = slot({
  id: "production",
  label: { en: "Production" },
  path: "produced_by",
  widget: "production",
  multiple: false,
});

/** The old shape: agents directly on the production, as the Creator slot wrote them. */
function oldShape(): Y.Doc {
  return draft({
    produced_by: {
      type: "Production",
      carried_out_by: [
        { id: REMBRANDT, type: "Person", _label: "Rembrandt" },
        { id: WORKSHOP, type: "Group", _label: "Workshop of Rembrandt" },
      ],
      timespan: { type: "TimeSpan", begin_of_the_begin: "1642-01-01T00:00:00Z" },
    },
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
}

function render(doc: Y.Doc, bundle: VocabBundle = ROLE_BUNDLE) {
  return renderWidget(<ProductionWidget slot={PRODUCTION} base={null} />, doc, {
    bundle,
    refLabels: new Map([[REMBRANDT, "Rembrandt"]]),
  });
}

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("production.ts", () => {
  it("takes the activity's class from the slot path", () => {
    expect(activityClass("produced_by")).toBe("Production");
    expect(activityClass("created_by")).toBe("Creation");
    expect(rolePath("produced_by")).toBe(ROLE_PATH);
    expect(rolePath("created_by")).toBe("created_by[Creation].part[Creation].classified_as");
  });

  it("writes a single contributor with no role as a part", () => {
    const doc = draft();
    addContributor(doc, "produced_by", { base: null, origin: ORIGIN });
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      part: [{ type: "Production", id: "<node>" }],
    });
  });

  it("reads the old shape as contributors after the parts, without changing it", () => {
    const doc = oldShape();
    const before = projected(doc);
    const contributors = readContributors(doc, "produced_by", null);
    expect(contributors.map((contributor) => contributor.kind)).toEqual(["agent", "agent"]);
    expect(
      contributors.map((contributor) => contributor.kind === "agent" && contributor.reference.id),
    ).toEqual([REMBRANDT, WORKSHOP]);
    expect(projected(doc)).toEqual(before);
  });

  it("moves the old-shape agents into parts with the first edit, in one undo step", () => {
    const doc = oldShape();
    const before = projected(doc);
    const undo = undoManager(doc);
    removeContributor(doc, "produced_by", 0, { base: null, origin: ORIGIN });
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      timespan: { type: "TimeSpan", id: "<node>", begin_of_the_begin: "1642-01-01T00:00:00Z" },
      part: [
        {
          type: "Production",
          id: "<node>",
          carried_out_by: [{ id: WORKSHOP, type: "Group", _label: "Workshop of Rembrandt" }],
        },
      ],
    });
    expect(undo.undoStack).toHaveLength(1);
    undo.undo();
    expect(projected(doc)).toEqual(before);
  });

  it("moves a contributor up and down, old-shape agents included", () => {
    const doc = oldShape();
    const options = { base: null, origin: ORIGIN };
    moveContributor(doc, "produced_by", 1, -1, options);
    const agents = () =>
      (projected(doc).produced_by as { part: { carried_out_by: { id: string }[] }[] }).part.map(
        (part) => part.carried_out_by[0]?.id,
      );
    expect(agents()).toEqual([WORKSHOP, REMBRANDT]);
    moveContributor(doc, "produced_by", 0, 1, options);
    expect(agents()).toEqual([REMBRANDT, WORKSHOP]);
    moveContributor(doc, "produced_by", 1, 1, options); // already last: nothing moves
    expect(agents()).toEqual([REMBRANDT, WORKSHOP]);
  });

  it("writes Creation parts under created_by", () => {
    const doc = draft({ type: "Type" });
    addContributor(doc, "created_by", { base: null, origin: ORIGIN });
    expect(projected(doc).created_by).toEqual({
      type: "Creation",
      id: "<node>",
      part: [{ type: "Creation", id: "<node>" }],
    });
  });
});

describe("ProductionWidget", () => {
  it("adds two contributors with roles, each a part", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/vocab/entity-labels": () => Response.json([]),
      "GET /api/search/autocomplete": (request) => {
        const query = new URL(request.url).searchParams.get("q") ?? "";
        return Response.json(
          query.startsWith("Rem")
            ? [
                {
                  id: REMBRANDT,
                  type: "Person",
                  label: "Rembrandt",
                  context: null,
                  source: "index",
                },
              ]
            : [{ id: SASKIA, type: "Person", label: "Saskia", context: null, source: "index" }],
        );
      },
    });
    const doc = draft();
    render(doc);
    const add = await screen.findByRole("button", {
      name: "Add to Contributors (Production)",
    });
    await user.click(add);
    await user.click(add);
    const first = screen.getByRole("group", { name: "Role (Contributor 1)" });
    await user.click(within(first).getByRole("button", { name: "Artist" }));
    const second = screen.getByRole("group", { name: "Role (Contributor 2)" });
    await user.click(within(second).getByRole("button", { name: "Printmaker" }));
    await user.type(
      screen.getByRole("combobox", { name: "Search to add to Person or group (Contributor 1)" }),
      "Rem",
    );
    await user.click(await screen.findByRole("option", { name: /Rembrandt/ }));
    await user.type(
      screen.getByRole("combobox", { name: "Search to add to Person or group (Contributor 2)" }),
      "Sas",
    );
    await user.click(await screen.findByRole("option", { name: /Saskia/ }));
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      part: [
        {
          type: "Production",
          id: "<node>",
          classified_as: [{ id: ARTIST, type: "Type" }],
          carried_out_by: [{ id: REMBRANDT, type: "Person", _label: "Rembrandt" }],
        },
        {
          type: "Production",
          id: "<node>",
          classified_as: [{ id: PRINTMAKER, type: "Type" }],
          carried_out_by: [{ id: SASKIA, type: "Person", _label: "Saskia" }],
        },
      ],
    });
  });

  it("shows the old shape as contributors and changes nothing until an edit", async () => {
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = oldShape();
    const before = projected(doc);
    render(doc);
    const agents = await screen.findByRole("group", { name: "Person or group (Contributor 1)" });
    expect(within(agents).getByText("Rembrandt")).toBeTruthy();
    expect(
      within(screen.getByRole("group", { name: "Person or group (Contributor 2)" })).getByText(
        "Workshop of Rembrandt",
      ),
    ).toBeTruthy();
    expect(screen.getAllByTestId("contributor")).toHaveLength(2);
    expect(projected(doc)).toEqual(before);
  });

  it("gives an old-shape contributor a role: every agent becomes a part, one undo step", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = oldShape();
    const before = projected(doc);
    const undo = undoManager(doc);
    render(doc);
    const role = await screen.findByRole("group", { name: "Role (Contributor 1)" });
    await user.click(within(role).getByRole("button", { name: "Artist" }));
    const production = projected(doc).produced_by as Record<string, unknown>;
    expect(production.carried_out_by).toBeUndefined();
    expect(production.part).toEqual([
      {
        type: "Production",
        id: "<node>",
        classified_as: [{ id: ARTIST, type: "Type" }],
        carried_out_by: [{ id: REMBRANDT, type: "Person", _label: "Rembrandt" }],
      },
      {
        type: "Production",
        id: "<node>",
        carried_out_by: [{ id: WORKSHOP, type: "Group", _label: "Workshop of Rembrandt" }],
      },
    ]);
    expect(undo.undoStack).toHaveLength(1);
    // The contributor is now a part, edited in place: its role is shown as chosen.
    expect(
      await within(await screen.findByRole("group", { name: "Role (Contributor 1)" })).findByRole(
        "button",
        { name: "Artist" },
      ),
    ).toHaveProperty("ariaPressed", "true");
    undo.undo();
    expect(projected(doc)).toEqual(before);
  });

  it("records 'after' and an attribution statement on a contributor", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/vocab/entity-labels": () => Response.json([]),
      "GET /api/search/autocomplete": () =>
        Response.json([
          { id: HOMER, type: "Person", label: "Winslow Homer", context: null, source: "index" },
        ]),
    });
    const doc = draft({ produced_by: { type: "Production", part: [{ type: "Production" }] } });
    render(doc);
    await user.type(
      await screen.findByRole("combobox", { name: "Search to add to After (Contributor 1)" }),
      "Hom",
    );
    await user.click(await screen.findByRole("option", { name: /Winslow Homer/ }));
    await user.click(
      screen.getByRole("button", { name: "Add to Attribution statement (Contributor 1)" }),
    );
    await user.type(
      screen.getByRole("textbox", { name: "Attribution statement (Contributor 1) 1" }),
      "after Homer",
    );
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      part: [
        {
          type: "Production",
          id: "<node>",
          influenced_by: [{ id: HOMER, type: "Person", _label: "Winslow Homer" }],
          referred_to_by: [
            {
              type: "LinguisticObject",
              id: "<node>",
              content: "after Homer",
              classified_as: [{ id: CREATOR_DESCRIPTION, type: "Type" }],
            },
          ],
        },
      ],
    });
  });

  it("edits the technique, period and a production statement of the whole activity", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft();
    render(doc);
    expect(
      await screen.findByRole("combobox", { name: "Search to add to Technique (Production)" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("combobox", { name: "Search to add to Period (Production)" }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add to Statement (Production)" }));
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      referred_to_by: [
        {
          type: "LinguisticObject",
          id: "<node>",
          content: "",
          classified_as: [{ id: PRODUCTION_STATEMENT, type: "Type" }],
        },
      ],
    });
  });

  it("is keyboard operable: move and remove buttons per contributor", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = oldShape();
    render(doc);
    expect(await screen.findByRole("button", { name: "Move Contributor 1 up" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(screen.getByRole("button", { name: "Move Contributor 2 down" })).toHaveProperty(
      "disabled",
      true,
    );
    screen.getByRole("button", { name: "Move Contributor 2 up" }).focus();
    await user.keyboard("{Enter}");
    const parts = (projected(doc).produced_by as { part: { carried_out_by: { id: string }[] }[] })
      .part;
    expect(parts.map((part) => part.carried_out_by[0]?.id)).toEqual([WORKSHOP, REMBRANDT]);
    await user.click(screen.getByRole("button", { name: "Remove Contributor 1" }));
    expect(screen.getAllByTestId("contributor")).toHaveLength(1);
  });

  it("falls back to a concept search for the role without a roles Value Set", async () => {
    stubFetch({});
    render(draft({ produced_by: { type: "Production", part: [{ type: "Production" }] } }), BUNDLE);
    expect(
      await screen.findByRole("combobox", { name: "Search to add to Role (Contributor 1)" }),
    ).toBeTruthy();
  });
});

const POSSIBLY = `${AAT}300404272`;
const FORMERLY = `${AAT}300404270`;
const CORRODI = "https://data.test/id/corrodi";
const CURATOR = "https://data.test/id/curator";
const ROME = "https://data.test/id/rome";
const LUX_POSSIBLY = "https://data.test/concept/maker-possibly-by";
const QUALIFIERS: BundleVocabulary = {
  id: "vocab:attribution_qualifiers",
  version: 1,
  label: { en: "Attribution qualifiers" },
  mode: "enumerated",
  enforcement: "advisory",
  terms: [
    term(POSSIBLY, "Possibly by"),
    term(`${AAT}300404271`, "Probably by"),
    term(`${AAT}300404269`, "Attributed to"),
    term(FORMERLY, "Formerly attributed to"),
  ],
};
const ATTRIBUTION_BUNDLE: VocabBundle = {
  ...ROLE_BUNDLE,
  vocabularies: [...ROLE_BUNDLE.vocabularies, QUALIFIERS],
};

type Assignment = Record<string, unknown>;

function attributions(doc: Y.Doc): Assignment[] {
  return (projected(doc).produced_by as { attributed_by: Assignment[] }).attributed_by;
}

async function linkAgent(user: ReturnType<typeof userEvent.setup>, field: string, uri: string) {
  await user.type(screen.getByRole("combobox", { name: `Search to add to ${field}` }), uri);
  await user.click(await screen.findByRole("option", { name: `Link to ${uri} as Person` }));
}

describe("uncertain and former attributions", () => {
  it("adds a 'possibly by' attribution as the linked.art Assertion page writes it", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft();
    const undo = undoManager(doc);
    render(doc, ATTRIBUTION_BUNDLE);
    await user.click(
      await screen.findByRole("button", { name: "Add uncertain or former attribution" }),
    );
    // One write, one undo step: the assignment typed Possibly by, assigning a part.
    expect(undo.undoStack).toHaveLength(1);
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      attributed_by: [
        {
          type: "AttributeAssignment",
          id: "<node>",
          classified_as: [{ id: POSSIBLY, type: "Type" }],
          assigned_property: "part",
        },
      ],
    });
    expect(screen.getByRole("combobox", { name: "Qualifier (Attribution 1)" })).toHaveProperty(
      "value",
      POSSIBLY,
    );
    await linkAgent(user, "Person or group (Attribution 1)", CORRODI);
    await linkAgent(user, "Attributed by (Attribution 1)", CURATOR);
    await user.type(screen.getByLabelText("Date of the attribution (Attribution 1)"), "1950");
    const assignment = attributions(doc)[0] as Assignment;
    expect(assignment.assigned).toEqual([
      { type: "Production", id: "<node>", carried_out_by: [{ id: CORRODI, type: "Person" }] },
    ]);
    expect(assignment.carried_out_by).toEqual([{ id: CURATOR, type: "Person" }]);
    expect((assignment.timespan as Assignment).begin_of_the_begin).toBe("1950-01-01T00:00:00Z");
    // The contributors are untouched: the attribution is not a part of the production.
    expect(screen.queryAllByTestId("contributor")).toHaveLength(0);
  });

  it("changes the qualifier by replacing the assignment's type", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      produced_by: {
        type: "Production",
        attributed_by: [
          {
            type: "AttributeAssignment",
            classified_as: [{ id: POSSIBLY, type: "Type" }],
            assigned_property: "part",
          },
        ],
      },
    });
    render(doc, ATTRIBUTION_BUNDLE);
    const qualifier = await screen.findByRole("combobox", { name: "Qualifier (Attribution 1)" });
    await user.selectOptions(qualifier, FORMERLY);
    expect(attributions(doc)[0]?.classified_as).toEqual([{ id: FORMERLY, type: "Type" }]);
  });

  it("reads LUX's shape and changes nothing until an edit", async () => {
    // LUX: no assigned_property, its own qualifier concept (an equivalent of Possibly by), a
    // Creator Description statement.
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const lux = {
      type: "AttributeAssignment",
      assigned: [
        {
          type: "Production",
          carried_out_by: [{ id: CORRODI, type: "Person", _label: "Salomon Corrodi" }],
        },
      ],
      classified_as: [
        {
          id: LUX_POSSIBLY,
          type: "Type",
          _label: "Maker, possibly by",
          equivalent: [{ id: POSSIBLY, type: "Type", _label: "Maker, possibly by" }],
        },
      ],
      referred_to_by: [
        {
          type: "LinguisticObject",
          content: "Maker, possibly by: Salomon Corrodi",
          classified_as: [{ id: CREATOR_DESCRIPTION, type: "Type" }],
        },
      ],
    };
    const doc = draft({ produced_by: { type: "Production", attributed_by: [lux] } });
    const before = projected(doc);
    render(doc, ATTRIBUTION_BUNDLE);
    const qualifier = await screen.findByRole("combobox", { name: "Qualifier (Attribution 1)" });
    // Contract 1.19c §3, place 25: shown as the term it stands for; the record keeps LUX's.
    expect(qualifier).toHaveProperty("value", POSSIBLY);
    expect(screen.getByRole("button", { name: "Remove Salomon Corrodi" })).toBeTruthy();
    expect(screen.getByDisplayValue("Maker, possibly by: Salomon Corrodi")).toBeTruthy();
    expect(projected(doc)).toEqual(before);
  });

  it("removes a part left empty with its last agent, and keeps one with anything else", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const corrodi = { id: CORRODI, type: "Person", _label: "Salomon Corrodi" };
    const doc = draft({
      produced_by: {
        type: "Production",
        attributed_by: [
          {
            type: "AttributeAssignment",
            assigned_property: "part",
            assigned: [{ type: "Production", carried_out_by: [corrodi] }],
          },
          {
            type: "AttributeAssignment",
            assigned_property: "part",
            assigned: [
              {
                type: "Production",
                carried_out_by: [corrodi],
                took_place_at: [{ id: ROME, type: "Place" }],
              },
            ],
          },
        ],
      },
    });
    const undo = undoManager(doc);
    render(doc, ATTRIBUTION_BUNDLE);
    const entries = await screen.findAllByTestId("attribution");
    for (const entry of entries) {
      await user.click(within(entry).getByRole("button", { name: "Remove Salomon Corrodi" }));
      undo.stopCapturing();
    }
    const [one, two] = attributions(doc);
    expect(one).toEqual({ type: "AttributeAssignment", id: "<node>", assigned_property: "part" });
    expect(two?.assigned).toEqual([
      { type: "Production", id: "<node>", took_place_at: [{ id: ROME, type: "Place" }] },
    ]);
    // Each removal, with the part it emptied, is one undo step.
    expect(undo.undoStack).toHaveLength(2);
    undo.undo();
    expect((attributions(doc)[1]?.assigned as Assignment[])[0]?.carried_out_by).toHaveLength(1);
  });

  it("edits the agents themselves when the assignment assigns carried_out_by", async () => {
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      produced_by: {
        type: "Production",
        attributed_by: [
          {
            type: "AttributeAssignment",
            assigned_property: "carried_out_by",
            assigned: [{ id: CORRODI, type: "Person", _label: "Salomon Corrodi" }],
          },
        ],
      },
    });
    render(doc, ATTRIBUTION_BUNDLE);
    const attribution = await screen.findByTestId("attribution");
    expect(
      within(attribution).getByRole("group", { name: "Person or group (Attribution 1)" }),
    ).toBeTruthy();
    expect(
      within(attribution).getByRole("button", { name: "Remove Salomon Corrodi" }),
    ).toBeTruthy();
  });

  it("is removed with its button, by keyboard", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      produced_by: {
        type: "Production",
        attributed_by: [{ type: "AttributeAssignment", assigned_property: "part" }],
      },
    });
    render(doc, ATTRIBUTION_BUNDLE);
    (await screen.findByRole("button", { name: "Remove Attribution 1" })).focus();
    await user.keyboard("{Enter}");
    // The production held nothing else, so it goes too.
    expect(projected(doc).produced_by).toBeUndefined();
  });

  it("adds and removes an attribution on an object without a production, changing nothing", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft();
    const before = projected(doc);
    const undo = undoManager(doc);
    render(doc, ATTRIBUTION_BUNDLE);
    await user.click(
      await screen.findByRole("button", { name: "Add uncertain or former attribution" }),
    );
    undo.stopCapturing();
    await user.click(screen.getByRole("button", { name: "Remove Attribution 1" }));
    expect(projected(doc)).toEqual(before);
    expect(undo.undoStack).toHaveLength(2);
  });

  it("keeps a production that holds anything else when its last attribution goes", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      produced_by: {
        type: "Production",
        technique: [{ id: `${AAT}300053643`, type: "Type" }],
        attributed_by: [{ type: "AttributeAssignment", assigned_property: "part" }],
      },
    });
    render(doc, ATTRIBUTION_BUNDLE);
    await user.click(await screen.findByRole("button", { name: "Remove Attribution 1" }));
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      technique: [{ id: `${AAT}300053643`, type: "Type" }],
    });
  });
});
