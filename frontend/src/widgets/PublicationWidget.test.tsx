import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";
import { isPublication, publicationSummaries, timespanText } from "./publication.ts";
import { PublicationWidget } from "./PublicationWidget.tsx";
import { AAT, BUNDLE, ORIGIN, projected, RECORD_URI, renderWidget, slot } from "./testing.tsx";

// Issue #204: the publication of a text, `used_for` an Activity classified as Publishing with
// its publisher, date and place (linked.art Document page, "Creation and Publication").

const PUBLISHING = `${AAT}300054686`;
const EDITING = `${AAT}300054700`;
const EDTF = "http://id.loc.gov/datatypes/edtf";
const MEULENHOFF = "https://linked.art/example/group/meulenhoff";
const AMSTERDAM = "https://data.test/id/place-amsterdam";
const LUX_PUBLISHING = "https://lux.collections.yale.edu/data/concept/d405f32c";

const PUBLICATION = slot({
  id: "publication",
  label: { en: "Publication" },
  path: "used_for[Activity]",
  widget: "publication",
  value_set: "vocab:activity_types",
});

function term(uri: string, label: string) {
  return { uri, label: { en: label }, default_label: label, is_default: false, deprecated: false };
}

/** The test bundle plus `vocab:activity_types` (two of its terms), not bound for texts. */
const WITH_ACTIVITIES: VocabBundle = {
  ...BUNDLE,
  vocabularies: [
    ...BUNDLE.vocabularies,
    {
      id: "vocab:activity_types",
      version: 1,
      label: { en: "Activity types" },
      mode: "enumerated",
      enforcement: "extensible",
      terms: [term(PUBLISHING, "Publishing"), term(EDITING, "Editing")],
    },
  ],
};

function text(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "LinguisticObject", ...content });
}

function render(doc: Y.Doc) {
  return renderWidget(<PublicationWidget slot={PUBLICATION} base={null} />, doc, {
    recordClass: "LinguisticObject",
    bundle: WITH_ACTIVITIES,
    refLabels: new Map([[MEULENHOFF, "Meulenhoff International"]]),
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
}

function activities(doc: Y.Doc): Record<string, unknown>[] {
  return (projected(doc).used_for ?? []) as Record<string, unknown>[];
}

/** Link `uri` as `cls` in the reference field named `name`. */
async function link(
  user: ReturnType<typeof userEvent.setup>,
  name: string,
  uri: string,
  cls: string,
) {
  await user.type(screen.getByRole("combobox", { name: `Search to add to ${name}` }), uri);
  await user.click(await screen.findByRole("option", { name: `Link to ${uri} as ${cls}` }));
}

beforeEach(() => {
  stubLocaleFetch();
  stubFetch({
    "GET /api/vocab/entity-labels": () => Response.json([]),
    "GET /api/search/autocomplete": () => Response.json([]),
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("PublicationWidget (issue #204)", () => {
  it("adds a publication typed Publishing in one undo step, from the keyboard", async () => {
    const user = userEvent.setup();
    const doc = text();
    const undo = undoManager(doc);
    render(doc);
    (await screen.findByRole("button", { name: "Add publication" })).focus();
    await user.keyboard("{Enter}");
    expect(activities(doc)).toEqual([
      { id: "<node>", type: "Activity", classified_as: [{ id: PUBLISHING, type: "Type" }] },
    ]);
    expect(undo.undoStack).toHaveLength(1);
    const entry = screen.getByTestId("publication-entry");
    // A publication's agents are its publishers; the type is on the activity types card.
    expect(within(entry).getByRole("group", { name: "Publisher (Publication 1)" })).toBeTruthy();
    expect(
      await within(entry).findByRole("button", { name: "Publishing", pressed: true }),
    ).toBeTruthy();
    undo.undo();
    expect(projected(doc).used_for).toBeUndefined();
  });

  it("writes the publisher, date and place as linked.art documents them", async () => {
    const user = userEvent.setup();
    const doc = text();
    const undo = undoManager(doc);
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add publication" }));
    await link(user, "Publisher (Publication 1)", MEULENHOFF, "Group");
    await user.type(screen.getByLabelText("Date (Publication 1)"), "1969");
    await user.tab();
    await link(user, "Place (Publication 1)", AMSTERDAM, "Place");
    expect(activities(doc)).toEqual([
      {
        id: "<node>",
        type: "Activity",
        classified_as: [{ id: PUBLISHING, type: "Type" }],
        carried_out_by: [{ id: MEULENHOFF, type: "Group" }],
        timespan: {
          id: "<node>",
          type: "TimeSpan",
          begin_of_the_begin: "1969-01-01T00:00:00Z",
          end_of_the_end: "1969-12-31T23:59:59Z",
          identified_by: [
            {
              id: "<node>",
              type: "Name",
              content: "1969",
              classified_as: [{ id: EDTF, type: "Type" }],
            },
          ],
        },
        took_place_at: [{ id: AMSTERDAM, type: "Place" }],
      },
    ]);
    // Undo takes back the place, then the date, then the publisher, each in one step.
    undo.undo();
    expect(activities(doc)[0]?.took_place_at).toBeUndefined();
  });

  it("adds another activity untyped, and lists it with the event widget's labels", async () => {
    const user = userEvent.setup();
    const doc = text();
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add other activity" }));
    expect(activities(doc)).toEqual([{ id: "<node>", type: "Activity" }]);
    expect(screen.getByRole("group", { name: "Carried out by (Activity 1)" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Remove Activity 1" }));
    expect(projected(doc).used_for).toBeUndefined();
  });

  it("reads the LUX and YUAG shapes without writing", async () => {
    const doc = text({
      used_for: [
        {
          type: "Activity",
          classified_as: [
            {
              id: LUX_PUBLISHING,
              type: "Type",
              _label: "Publishing",
              equivalent: [{ id: PUBLISHING, type: "Type", _label: "Publishing" }],
            },
          ],
          timespan: {
            type: "TimeSpan",
            begin_of_the_begin: "1921-01-01T00:00:00",
            end_of_the_end: "1921-12-31T23:59:59",
            _seconds_since_epoch_begin_of_the_begin: -1546300800,
          },
        },
        {
          type: "Activity",
          classified_as: [{ id: EDITING, type: "Type", _label: "Editing" }],
          carried_out_by: [
            { id: "https://data.test/id/gorniak", type: "Person", _label: "M. Gorniak" },
          ],
          referred_to_by: [{ type: "LinguisticObject", content: "Editor: M. Gorniak (Soviet)" }],
        },
      ],
    });
    const before = projected(doc);
    let updates = 0;
    doc.on("update", () => {
      updates += 1;
    });
    render(doc);
    const entries = await screen.findAllByTestId("publication-entry");
    expect(entries).toHaveLength(2);
    const [first, second] = entries as [HTMLElement, HTMLElement];
    // LUX's own Publishing concept names aat:300054686 as an equivalent: a publication.
    expect(within(first).getByRole("group", { name: "Publisher (Publication 1)" })).toBeTruthy();
    expect(within(second).getByRole("group", { name: "Carried out by (Activity 2)" })).toBeTruthy();
    expect(within(second).getByText("M. Gorniak")).toBeTruthy();
    expect(updates).toBe(0);
    expect(projected(doc)).toEqual(before);
  });
});

const READER = { order: ["en", "und"], labelLanguage: "en", known: NOTHING_KNOWN };

describe("publication.ts", () => {
  it("knows a publication by its type or the type's equivalent", () => {
    expect(isPublication({ classified_as: [{ id: PUBLISHING }] })).toBe(true);
    expect(
      isPublication({ classified_as: [{ id: LUX_PUBLISHING, equivalent: [{ id: PUBLISHING }] }] }),
    ).toBe(true);
    expect(isPublication({ classified_as: [{ id: EDITING }] })).toBe(false);
    expect(isPublication({})).toBe(false);
  });

  it("summarises activities for a Grid cell", () => {
    const label = (value: unknown) =>
      typeof value === "object" && value !== null && "_label" in value
        ? String((value as { _label: unknown })._label)
        : null;
    expect(
      publicationSummaries(
        [
          {
            classified_as: [{ id: PUBLISHING, _label: "Publishing" }],
            carried_out_by: [{ id: MEULENHOFF, _label: "Meulenhoff International" }],
            took_place_at: [{ id: AMSTERDAM, _label: "Amsterdam" }],
            timespan: {
              begin_of_the_begin: "1969-01-01T00:00:00Z",
              end_of_the_end: "1969-12-31T23:59:59Z",
            },
          },
          { classified_as: [{ id: EDITING, _label: "Editing" }] },
        ],
        label,
        READER,
      ),
    ).toEqual([
      {
        publication: true,
        types: [],
        agents: ["Meulenhoff International"],
        places: ["Amsterdam"],
        date: "1969",
      },
      { publication: false, types: ["Editing"], agents: [], places: [], date: null },
    ]);
  });

  it("writes a time-span as its name, else its years", () => {
    const named = {
      identified_by: [
        { type: "Name", content: "ca. 1994", language: [{ id: `${AAT}300388277` }] },
        { type: "Name", content: "vers 1994", language: [{ id: `${AAT}300388306` }] },
      ],
    };
    expect(timespanText(named, READER)).toBe("ca. 1994");
    expect(timespanText(named, { ...READER, order: ["fr", "und", "en"] })).toBe("vers 1994");
    expect(
      timespanText(
        {
          begin_of_the_begin: "1969-01-01T00:00:00Z",
          end_of_the_end: "1971-12-31T23:59:59Z",
        },
        READER,
      ),
    ).toBe("1969–1971");
    expect(timespanText({ begin_of_the_begin: "-0100-01-01T00:00:00Z" }, READER)).toBe("-100");
    expect(timespanText(undefined, READER)).toBeNull();
  });
});
