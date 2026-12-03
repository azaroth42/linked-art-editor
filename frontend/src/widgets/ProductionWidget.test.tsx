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
