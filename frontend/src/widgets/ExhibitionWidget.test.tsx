import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { project, recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import {
  conceptFor,
  EXHIBITION,
  EXHIBITION_COLLECTION,
  EXHIBITION_CONCEPT,
  hasExhibitionType,
  isExhibition,
  localRecordId,
  objectSetFor,
  TRAVELLING_EXHIBITION,
  venueFor,
} from "./exhibition.ts";
import { ExhibitionWidget } from "./ExhibitionWidget.tsx";
import {
  AAT,
  ORIGIN,
  PROFILE_CLASSES,
  projected,
  RECORD_URI,
  renderWidget,
  slot,
} from "./testing.tsx";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

// Issue #208: an exhibition as the linked.art Exhibitions page models it: the activity, its
// concept (a PropositionalObject it is influenced by), the set of the objects it shows, and the
// venues of an exhibition at several venues.

const BASE = RECORD_URI.slice(0, RECORD_URI.lastIndexOf("/") + 1);
const RECORD_ID = RECORD_URI.slice(BASE.length);
const CONCEPT_ID = "0192f0c1-7b1e-7c3a-9d2e-00000000c0c0";
const SET_ID = "0192f0c1-7b1e-7c3a-9d2e-00000000a5e7";
const VENUE_ID = "0192f0c1-7b1e-7c3a-9d2e-00000000be00";
const MANET = "http://vocab.getty.edu/ulan/500010363";
const HERE = "/edit/here";
const ELSEWHERE = "https://linked.art/example/concept/exhidea";
const PRIMARY_NAME = { id: `${AAT}300404670`, type: "Type", _label: "Primary Name" };

const EXHIBITION_SLOT = slot({
  id: "exhibition",
  label: { en: "Exhibition" },
  path: "used_specific_object[Set]",
  widget: "exhibition",
});

function activity(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({
    id: RECORD_URI,
    type: "Activity",
    identified_by: [{ type: "Name", content: "Manet and Modern Beauty" }],
    classified_as: [{ id: EXHIBITION, type: "Type" }],
    ...content,
  });
}

/** Where the router is: the editor a button opened. */
function Location() {
  return <p data-testid="location">{useLocation().pathname}</p>;
}

function render(doc: Y.Doc) {
  return renderWidget(
    <MemoryRouter initialEntries={[HERE]}>
      <Routes>
        <Route path="*" element={<ExhibitionWidget slot={EXHIBITION_SLOT} base={null} />} />
      </Routes>
      <Location />
    </MemoryRouter>,
    doc,
    {
      recordClass: "Activity",
      profileClasses: new Set([...PROFILE_CLASSES, "Activity", "Set", "PropositionalObject"]),
    },
  );
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), {
    trackedOrigins: new Set([ORIGIN]),
    captureTimeout: 0,
  });
}

/** Answer `POST /api/records` with a record of id `id`; collect the bodies it was sent. */
function created(id: string, bodies: unknown[]) {
  return async (request: Request) => {
    bodies.push(await request.json());
    return Response.json({ id, uri: `${BASE}${id}`, draft_epoch: 1 }, { status: 201 });
  };
}

beforeEach(() => {
  stubLocaleFetch();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("exhibition.ts", () => {
  it("recognises an exhibition at one or several venues", () => {
    expect(hasExhibitionType([{ id: EXHIBITION, type: "Type" }], NOTHING_KNOWN)).toBe(true);
    expect(hasExhibitionType([{ id: TRAVELLING_EXHIBITION, type: "Type" }], NOTHING_KNOWN)).toBe(
      true,
    );
    expect(hasExhibitionType([{ id: `${AAT}300055863`, type: "Type" }], NOTHING_KNOWN)).toBe(false);
    expect(hasExhibitionType(undefined, NOTHING_KNOWN)).toBe(false);
    expect(
      isExhibition({ type: "Activity", classified_as: [{ id: EXHIBITION }] }, NOTHING_KNOWN),
    ).toBe(true);
    expect(isExhibition({ type: "Set", classified_as: [{ id: EXHIBITION }] }, NOTHING_KNOWN)).toBe(
      false,
    );
  });

  it("tells records of this installation from others", () => {
    expect(localRecordId(`${BASE}${SET_ID}`, RECORD_URI)).toBe(SET_ID);
    expect(localRecordId(RECORD_URI, RECORD_URI)).toBe(RECORD_ID);
    expect(localRecordId(`${BASE}${SET_ID}/node/x`, RECORD_URI)).toBeNull();
    expect(localRecordId(ELSEWHERE, RECORD_URI)).toBeNull();
    expect(localRecordId(`${BASE}${SET_ID}`, "https://data.test/id/not-a-record")).toBeNull();
  });

  it("starts a venue as an exhibition that is part of the exhibition, with its concepts", () => {
    expect(
      venueFor({ id: RECORD_URI, label: "Manet" }, "Manet", [{ id: ELSEWHERE, label: null }]),
    ).toEqual({
      identified_by: [{ type: "Name", content: "Manet", classified_as: [PRIMARY_NAME] }],
      classified_as: [{ id: EXHIBITION, type: "Type", _label: "Exhibition" }],
      part_of: { id: RECORD_URI, type: "Activity", _label: "Manet" },
      influenced_by: [{ id: ELSEWHERE, type: "PropositionalObject" }],
    });
    expect(venueFor({ id: RECORD_URI, label: null }, "", [])).not.toHaveProperty("influenced_by");
  });
});

describe("ExhibitionWidget (issue #208)", () => {
  it("offers to make an activity an exhibition, in one write", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = activity({ classified_as: [] });
    const undo = undoManager(doc);
    render(doc);
    expect(screen.queryByRole("group", { name: "Exhibition Concept" })).toBeNull();
    (await screen.findByRole("button", { name: "Make this an exhibition" })).focus();
    await user.keyboard("{Enter}");
    expect(projected(doc).classified_as).toEqual([{ id: EXHIBITION, type: "Type" }]);
    expect(undo.undoStack).toHaveLength(1);
    expect(await screen.findByRole("group", { name: "Exhibition Concept" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Objects Exhibited" })).toBeTruthy();
  });

  it("creates the concept and the set of objects as records and refers to each in one write", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    let next = CONCEPT_ID;
    stubFetch({
      "POST /api/records": async (request) => {
        const answer = await created(next, bodies)(request);
        next = SET_ID;
        return answer;
      },
    });
    const doc = activity();
    const undo = undoManager(doc);
    render(doc);
    (await screen.findByRole("button", { name: "Create exhibition concept" })).focus();
    await user.keyboard("{Enter}");
    await waitFor(() =>
      expect(projected(doc).influenced_by).toEqual([
        {
          id: `${BASE}${CONCEPT_ID}`,
          type: "PropositionalObject",
          _label: "Manet and Modern Beauty",
        },
      ]),
    );
    expect(undo.undoStack).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Create exhibition concept" })).toBeNull();
    expect(
      screen.getByRole("link", { name: "Open Manet and Modern Beauty" }).getAttribute("href"),
    ).toBe(`/edit/${CONCEPT_ID}`);

    await user.click(screen.getByRole("button", { name: "Create set of exhibited objects" }));
    await waitFor(() =>
      expect(projected(doc).used_specific_object).toEqual([
        { id: `${BASE}${SET_ID}`, type: "Set", _label: "Manet and Modern Beauty" },
      ]),
    );
    expect(undo.undoStack).toHaveLength(2);
    const objects = screen.getByTestId("exhibition-objects");
    expect(
      within(objects)
        .getByRole("link", { name: "Objects in Manet and Modern Beauty (Grid)" })
        .getAttribute("href"),
    ).toBe(`/grid?set=${SET_ID}`);

    expect(bodies).toEqual([
      { type: "PropositionalObject", template: conceptFor("Manet and Modern Beauty") },
      { type: "Set", template: objectSetFor("Manet and Modern Beauty") },
    ]);
    expect(conceptFor("x").classified_as).toEqual([
      { id: EXHIBITION_CONCEPT, type: "Type", _label: "Exhibition" },
    ]);
    expect(objectSetFor("x").classified_as).toEqual([
      { id: EXHIBITION_COLLECTION, type: "Type", _label: "Exhibition Collection" },
    ]);
    // Undoing the reference leaves the exhibition as it was.
    undo.undo();
    expect(projected(doc)).not.toHaveProperty("used_specific_object");
  });

  it("links a concept recorded elsewhere, and leaves other influences alone", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/search/autocomplete": () => Response.json([]) });
    const doc = activity({ influenced_by: [{ id: MANET, type: "Person", _label: "Manet" }] });
    render(doc);
    const concept = await screen.findByRole("group", { name: "Exhibition Concept" });
    // The artist is an influence, not a concept: it is not listed here.
    expect(within(concept).queryByRole("button", { name: "Remove Manet" })).toBeNull();
    await user.type(
      within(concept).getByRole("combobox", { name: "Search to add to Exhibition Concept" }),
      ELSEWHERE,
    );
    await user.click(
      await screen.findByRole("option", { name: `Link to ${ELSEWHERE} as Propositional Object` }),
    );
    expect(projected(doc).influenced_by).toEqual([
      { id: MANET, type: "Person", _label: "Manet" },
      { id: ELSEWHERE, type: "PropositionalObject" },
    ]);
    // A record elsewhere has no editor link, only its own address.
    expect(
      within(concept)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual([ELSEWHERE]);
  });

  it("lists the venues of an exhibition at several venues and adds one", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    const requests = stubFetch({
      [`GET /api/records/${RECORD_ID}/backlinks`]: () =>
        Response.json({
          predicates: [
            {
              term: "part_of",
              predicate: "http://www.cidoc-crm.org/cidoc-crm/P9i_forms_part_of",
              count: 1,
              items: [
                {
                  id: VENUE_ID,
                  uri: `${BASE}${VENUE_ID}`,
                  label: "Manet and Modern Beauty (AIC)",
                  type: "Activity",
                },
              ],
            },
          ],
          total: 1,
        }),
      "POST /api/records": created(VENUE_ID, bodies),
    });
    const doc = activity({
      classified_as: [{ id: TRAVELLING_EXHIBITION, type: "Type" }],
      influenced_by: [{ id: ELSEWHERE, type: "PropositionalObject", _label: "Idea" }],
    });
    render(doc);
    const venues = await screen.findByRole("group", { name: "Venues" });
    expect(requests.some((request) => request.url.includes("backlinks"))).toBe(false);
    await user.click(within(venues).getByRole("button", { name: "Show venues" }));
    expect(
      (
        await within(venues).findByRole("link", { name: "Manet and Modern Beauty (AIC)" })
      ).getAttribute("href"),
    ).toBe(`/edit/${VENUE_ID}`);

    const before = JSON.stringify(project(doc));
    within(venues).getByRole("button", { name: "Add venue" }).focus();
    await user.keyboard("{Enter}");
    await waitFor(() =>
      expect(screen.getByTestId("location").textContent).toBe(`/edit/${VENUE_ID}`),
    );
    expect(bodies).toEqual([
      {
        type: "Activity",
        template: venueFor(
          { id: RECORD_URI, label: "Manet and Modern Beauty" },
          "Manet and Modern Beauty",
          [{ id: ELSEWHERE, label: "Idea" }],
        ),
      },
    ]);
    // Nothing is written into the exhibition.
    expect(JSON.stringify(project(doc))).toBe(before);
  });

  it("offers venues once the exhibition is typed for several venues", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = activity();
    render(doc);
    expect(screen.queryByRole("group", { name: "Venues" })).toBeNull();
    await user.click(
      await screen.findByRole("button", { name: "Make this an exhibition at several venues" }),
    );
    expect(projected(doc).classified_as).toEqual([
      { id: EXHIBITION, type: "Type" },
      { id: TRAVELLING_EXHIBITION, type: "Type" },
    ]);
    expect(await screen.findByRole("group", { name: "Venues" })).toBeTruthy();
  });

  it("opens an exhibition of the linked.art examples without writing", async () => {
    stubFetch({});
    const record = {
      id: RECORD_URI,
      type: "Activity",
      _label: "Manet and Modern Beauty (Getty)",
      classified_as: [{ id: EXHIBITION, type: "Type", _label: "Exhibiting" }],
      identified_by: [
        { type: "Name", classified_as: [PRIMARY_NAME], content: "Manet and Modern Beauty" },
      ],
      used_specific_object: [{ id: `${BASE}${SET_ID}`, type: "Set", _label: "Exhibition objects" }],
      influenced_by: [
        { id: ELSEWHERE, type: "PropositionalObject", _label: "Idea for Manet and Modern Beauty" },
      ],
    };
    const doc = hydrate(record);
    const before = JSON.stringify(project(doc));
    render(doc);
    const objects = await screen.findByTestId("exhibition-objects");
    expect(within(objects).getByRole("button", { name: "Remove Exhibition objects" })).toBeTruthy();
    expect(within(objects).getByRole("link", { name: "Open Exhibition objects" })).toBeTruthy();
    expect(
      within(screen.getByTestId("exhibition-concept")).getByRole("button", {
        name: "Remove Idea for Manet and Modern Beauty",
      }),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create exhibition concept" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Create set of exhibited objects" })).toBeNull();
    expect(JSON.stringify(project(doc))).toBe(before);
  });
});
