import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import { stubFetch } from "../api/testing.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { IdentifierWidget } from "./IdentifierWidget.tsx";
import { AAT, draft, ORIGIN, projected, renderWidget, slot } from "./testing.tsx";

const ACCESSION = `${AAT}300312355`;
const YUAG = "https://data.test/id/yuag";
const YCBA = "https://data.test/id/ycba";
const COLLECTION = "https://data.test/id/set-paintings";

const IDENTIFIERS = slot({
  id: "identifiers",
  label: { en: "Identifiers" },
  path: "identified_by[Identifier]",
  widget: "identifier",
});
const CONTACTS = slot({
  id: "contact_points",
  label: { en: "Contact Points" },
  path: "contact_point[Identifier]",
  widget: "identifier",
});

function accession(content: string, more: Record<string, unknown> = {}) {
  return {
    type: "Identifier",
    content,
    classified_as: [{ id: ACCESSION, type: "Type" }],
    ...more,
  };
}

function render(doc: Y.Doc, widgetSlot = IDENTIFIERS) {
  return renderWidget(<IdentifierWidget slot={widgetSlot} base={null} />, doc, {
    refLabels: new Map([
      [YUAG, "Yale University Art Gallery"],
      [YCBA, "Yale Center for British Art"],
    ]),
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
}

function identifiers(doc: Y.Doc): Record<string, unknown>[] {
  return projected(doc).identified_by as Record<string, unknown>[];
}

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("IdentifierWidget: Assigned by (issue #239)", () => {
  it("writes the assigner as assigned_by[AttributeAssignment].carried_out_by", async () => {
    const user = userEvent.setup();
    const searched: (string | null)[] = [];
    stubFetch({
      "GET /api/vocab/entity-labels": () => Response.json([]),
      "GET /api/search/autocomplete": (request) => {
        searched.push(new URL(request.url).searchParams.get("types"));
        return Response.json([
          {
            id: YUAG,
            type: "Group",
            label: "Yale University Art Gallery",
            context: null,
            source: "index",
          },
        ]);
      },
    });
    const doc = draft({ identified_by: [accession("1991.77.3")] });
    const undo = undoManager(doc);
    render(doc);
    await user.type(
      await screen.findByRole("combobox", {
        name: "Search to add to Assigned by (Identifiers 1)",
      }),
      "Yale",
    );
    await user.click(await screen.findByRole("option", { name: /Yale University Art Gallery/ }));
    expect(identifiers(doc)).toEqual([
      {
        ...accession("1991.77.3"),
        id: "<node>",
        classified_as: [{ id: ACCESSION, type: "Type" }],
        assigned_by: [
          {
            type: "AttributeAssignment",
            id: "<node>",
            carried_out_by: [{ id: YUAG, type: "Group", _label: "Yale University Art Gallery" }],
          },
        ],
      },
    ]);
    expect(undo.undoStack).toHaveLength(1);
    expect(new Set(searched)).toEqual(new Set(["Group,Person"]));
  });

  it("reads the assigner of existing data", async () => {
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      identified_by: [
        accession("B2001.2.107", {
          assigned_by: [
            { type: "AttributeAssignment", carried_out_by: [{ id: YCBA, type: "Group" }] },
          ],
        }),
      ],
    });
    const before = projected(doc);
    render(doc);
    const field = await screen.findByRole("group", { name: "Assigned by (Identifiers 1)" });
    expect(within(field).getByText("Yale Center for British Art")).toBeTruthy();
    expect(
      within(field).getByRole("button", { name: "Remove Yale Center for British Art" }),
    ).toBeTruthy();
    expect(projected(doc)).toEqual(before);
  });

  it("removes the assignment with its last agent, in one undo step", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      identified_by: [
        accession("B2001.2.107", {
          assigned_by: [
            { type: "AttributeAssignment", carried_out_by: [{ id: YCBA, type: "Group" }] },
          ],
        }),
      ],
    });
    const before = projected(doc);
    const undo = undoManager(doc);
    render(doc);
    await user.click(
      await screen.findByRole("button", { name: "Remove Yale Center for British Art" }),
    );
    const [identifier] = identifiers(doc);
    expect(identifier).not.toHaveProperty("assigned_by");
    expect(identifier?.content).toBe("B2001.2.107");
    expect(undo.undoStack).toHaveLength(1);
    undo.undo();
    expect(projected(doc)).toEqual(before);
  });

  it("keeps an assignment that holds something else (LUX's collection)", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      identified_by: [
        accession("1991.77.3", {
          assigned_by: [
            {
              type: "AttributeAssignment",
              carried_out_by: [{ id: YUAG, type: "Group" }],
              motivated_by: [{ id: COLLECTION, type: "Set" }],
            },
          ],
        }),
      ],
    });
    render(doc);
    await user.click(
      await screen.findByRole("button", { name: "Remove Yale University Art Gallery" }),
    );
    expect(identifiers(doc)[0]?.assigned_by).toEqual([
      {
        type: "AttributeAssignment",
        id: "<node>",
        motivated_by: [{ id: COLLECTION, type: "Set" }],
      },
    ]);
  });

  it("shows one field per assignment when an identifier has several", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const doc = draft({
      identified_by: [
        accession("2021.25.1", {
          assigned_by: [
            { type: "AttributeAssignment", carried_out_by: [{ id: YUAG, type: "Group" }] },
            { type: "AttributeAssignment", carried_out_by: [{ id: YCBA, type: "Group" }] },
          ],
        }),
      ],
    });
    render(doc);
    const second = await screen.findByRole("group", {
      name: "Assigned by (Identifiers 1, assignment 2)",
    });
    expect(within(second).getByText("Yale Center for British Art")).toBeTruthy();
    await user.click(
      within(second).getByRole("button", { name: "Remove Yale Center for British Art" }),
    );
    expect(identifiers(doc)[0]?.assigned_by).toEqual([
      {
        type: "AttributeAssignment",
        id: "<node>",
        carried_out_by: [{ id: YUAG, type: "Group" }],
      },
    ]);
  });

  it("is keyboard operable: search, arrow to the result, Enter", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/vocab/entity-labels": () => Response.json([]),
      "GET /api/search/autocomplete": () =>
        Response.json([
          { id: YCBA, type: "Group", label: "Yale Center for British Art", context: null },
        ]),
    });
    const doc = draft({ identified_by: [accession("B1977.14.77")] });
    render(doc);
    const field = await screen.findByRole("combobox", {
      name: "Search to add to Assigned by (Identifiers 1)",
    });
    field.focus();
    await user.keyboard("Yale");
    await screen.findByRole("option", { name: /Yale Center for British Art/ });
    await user.keyboard("{ArrowDown}{Enter}");
    const [identifier] = identifiers(doc);
    expect(identifier?.assigned_by).toEqual([
      {
        type: "AttributeAssignment",
        id: "<node>",
        carried_out_by: [{ id: YCBA, type: "Group", _label: "Yale Center for British Art" }],
      },
    ]);
  });

  it("has no assigner on contact points", async () => {
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    render(
      draft({ contact_point: [{ type: "Identifier", content: "info@example.org" }] }),
      CONTACTS,
    );
    expect(await screen.findByRole("textbox", { name: "Contact Points 1" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: /Assigned by/ })).toBeNull();
  });
});
