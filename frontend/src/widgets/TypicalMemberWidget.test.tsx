import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { AAT, BUNDLE, ORIGIN, projected, RECORD_URI, renderWidget, slot } from "./testing.tsx";
import { isEmbedded, makingProperty, memberSlots } from "./typicalMember.ts";
import { TypicalMemberWidget } from "./TypicalMemberWidget.tsx";

const PAINTING = `${AAT}300033618`;
const ARTIST = `${AAT}300025103`;
const MANET = "http://vocab.getty.edu/ulan/500010363";
const DISPLAY_TITLE = "https://lux.collections.yale.edu/data/concept/display-title";

const ROLES: BundleVocabulary = {
  id: "vocab:production_roles",
  version: 1,
  label: { en: "Production and creation roles" },
  mode: "enumerated",
  enforcement: "advisory",
  terms: [
    {
      uri: ARTIST,
      label: { en: "Artist" },
      default_label: "Artist",
      is_default: false,
      deprecated: false,
    },
  ],
};
const SET_BUNDLE: VocabBundle = { ...BUNDLE, vocabularies: [...BUNDLE.vocabularies, ROLES] };

const MEMBERS = slot({
  id: "members_exemplified_by",
  label: { en: "Typical Members" },
  path: "members_exemplified_by",
  widget: "typical_member",
});

/** A `Set` draft with `content` merged in. */
function set(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "Set", ...content });
}

/** The linked.art example (set/exhset/2): typically paintings by Manet, an agent on the production. */
function docsExample(): Y.Doc {
  return set({
    members_exemplified_by: [
      {
        type: "HumanMadeObject",
        classified_as: [
          {
            id: PAINTING,
            type: "Type",
            _label: "Painting",
            classified_as: [{ id: `${AAT}300435443`, type: "Type", _label: "Type of Work" }],
          },
        ],
        produced_by: {
          type: "Production",
          carried_out_by: [{ id: MANET, type: "Person", _label: "Manet" }],
        },
      },
    ],
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
}

function render(doc: Y.Doc) {
  return renderWidget(<TypicalMemberWidget slot={MEMBERS} base={null} />, doc, {
    recordClass: "Set",
    bundle: SET_BUNDLE,
    refLabels: new Map([[MANET, "Manet"]]),
  });
}

beforeEach(() => {
  stubLocaleFetch();
  stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("typicalMember.ts", () => {
  it("makes an object by production and other works by creation", () => {
    expect(makingProperty("HumanMadeObject")).toBe("produced_by");
    expect(makingProperty("LinguisticObject")).toBe("created_by");
    expect(makingProperty("VisualItem")).toBe("created_by");
    expect(makingProperty("Person")).toBeNull();
    const slots = memberSlots("members", 0, "LinguisticObject", (key) => key);
    expect(slots.type.path).toBe("classified_as");
    expect(slots.type.value_set).toBe("vocab:type_of_work");
    expect(slots.making?.date.path).toBe("created_by.timespan");
    expect(slots.making?.place.path).toBe("created_by.took_place_at");
    expect(slots.making?.activity).toMatchObject({
      path: "created_by",
      widget: "production",
      value_set: "vocab:production_roles",
    });
    expect(memberSlots("members", 0, "Person", (key) => key).making).toBeNull();
  });

  it("tells a description in the set from a reference to a record", () => {
    const node = `${RECORD_URI}/node/0192f0c1-7b1e-7000-8000-000000000001`;
    expect(isEmbedded({ id: node, type: "HumanMadeObject" }, RECORD_URI)).toBe(true);
    expect(isEmbedded({ type: "HumanMadeObject" }, RECORD_URI)).toBe(true);
    expect(
      isEmbedded({ id: "https://example.org/a", type: "HumanMadeObject", _label: "A" }, RECORD_URI),
    ).toBe(false);
    // An embedded description with an id of its own is still a description.
    expect(
      isEmbedded(
        { id: "https://example.org/a", type: "HumanMadeObject", classified_as: [] },
        RECORD_URI,
      ),
    ).toBe(true);
  });
});

describe("TypicalMemberWidget", () => {
  it("adds a typical object and describes it: type, date and maker", async () => {
    const user = userEvent.setup();
    const doc = set();
    const undo = undoManager(doc);
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add typical object" }));
    expect(projected(doc).members_exemplified_by).toEqual([
      { type: "HumanMadeObject", id: "<node>" },
    ]);
    expect(undo.undoStack).toHaveLength(1);

    const member = screen.getByRole("group", { name: "Typical Members 1" });
    expect(within(member).getByText("Kind of member: Human-Made Object")).toBeTruthy();
    const type = within(member).getByRole("group", { name: "Type of Work (Typical Members 1)" });
    await user.click(within(type).getByRole("combobox"));
    await user.click(within(type).getByRole("option", { name: "painting" }));
    const date = within(member).getByLabelText("Date made (Typical Members 1)");
    await user.click(date);
    await user.paste("1925/1989");
    await user.click(
      within(member).getByRole("button", {
        name: "Add to Contributors (Production of Typical Members 1)",
      }),
    );
    const role = within(member).getByRole("group", { name: "Role (Contributor 1)" });
    await user.click(within(role).getByRole("button", { name: "Artist" }));

    expect(projected(doc).members_exemplified_by).toEqual([
      {
        type: "HumanMadeObject",
        id: "<node>",
        classified_as: [{ id: PAINTING, type: "Type" }],
        produced_by: {
          type: "Production",
          id: "<node>",
          timespan: {
            type: "TimeSpan",
            id: "<node>",
            begin_of_the_begin: "1925-01-01T00:00:00Z",
            end_of_the_end: "1989-12-31T23:59:59Z",
            identified_by: [
              {
                type: "Name",
                id: "<node>",
                content: "1925/1989",
                classified_as: [{ id: "http://id.loc.gov/datatypes/edtf", type: "Type" }],
              },
            ],
          },
          part: [
            { type: "Production", id: "<node>", classified_as: [{ id: ARTIST, type: "Type" }] },
          ],
        },
      },
    ]);
  });

  it("opens the docs' example without writing: its type and its maker", async () => {
    const doc = docsExample();
    const before = projected(doc);
    render(doc);
    const member = await screen.findByRole("group", { name: "Typical Members 1" });
    const type = within(member).getByRole("group", { name: "Type of Work (Typical Members 1)" });
    expect(within(type).getByRole("button", { name: /^(Remove )?painting$/i })).toBeTruthy();
    expect(within(member).getAllByTestId("contributor")).toHaveLength(1);
    expect(within(member).getByText("Manet")).toBeTruthy();
    expect(projected(doc)).toEqual(before);
  });

  it("opens LUX's shape without writing: a production date with a display title", async () => {
    const doc = set({
      members_exemplified_by: [
        {
          type: "HumanMadeObject",
          _label: "Faculty Biblio., 1956 - 1959",
          produced_by: {
            type: "Production",
            timespan: {
              type: "TimeSpan",
              identified_by: [
                {
                  type: "Name",
                  content: "1956 - 1959",
                  classified_as: [{ id: DISPLAY_TITLE, type: "Type", _label: "Display Title" }],
                },
              ],
              begin_of_the_begin: "1956-01-01T00:00:00",
              end_of_the_end: "1959-12-31T23:59:59",
            },
          },
        },
      ],
    });
    const before = projected(doc);
    render(doc);
    const member = await screen.findByRole("group", { name: "Typical Members 1" });
    expect(within(member).getByLabelText("Date made (Typical Members 1)")).toBeTruthy();
    expect(projected(doc)).toEqual(before);
  });

  it("shows a reference to a record and a member of another class, and removes them", async () => {
    const user = userEvent.setup();
    const doc = set({
      members_exemplified_by: [
        { id: "https://example.org/object/1", type: "HumanMadeObject", _label: "Spring" },
        {
          type: "Person",
          born: {
            type: "Birth",
            took_place_at: [{ id: "https://example.org/italy", type: "Place" }],
          },
        },
      ],
    });
    const undo = undoManager(doc);
    render(doc);
    const linked = await screen.findByRole("group", { name: "Typical Members 1" });
    expect(within(linked).getByText(/^Refers to the record Spring\./)).toBeTruthy();
    const person = screen.getByRole("group", { name: "Typical Members 2" });
    expect(within(person).getByText("Kind of member: Person")).toBeTruthy();
    expect(within(person).queryByLabelText(/^Date/)).toBeNull();

    await user.click(within(linked).getByRole("button", { name: "Remove Typical Members 1" }));
    const left = projected(doc).members_exemplified_by as { type: string; born: object }[];
    expect(left.map((member) => member.type)).toEqual(["Person"]);
    expect(left[0]?.born).toBeTruthy();
    expect(undo.undoStack).toHaveLength(1);
  });
});
